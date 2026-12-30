"""Read-only audits and explicit queue-based repair for Japanese distractor pools."""

import random
from collections import Counter

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.utils import timezone

from api.models import (
    Card,
    DistractorGenerationJob,
    HiraganaKanjiDistractorCandidate,
    HiraganaKanjiDistractorSet,
    LearnQuestion,
    ReadingDistractorAssignment,
    ReadingDistractorSet,
)
from api.services.hiragana_kanji_distractors import (
    BLOCKED_DISPLAY_USAGE_LABELS,
    INSUFFICIENT_DISTINCT_LEXEMES_ERROR,
    VALIDATION_VERSION as HIRAGANA_KANJI_VALIDATION_VERSION,
    _select_diverse,
    blocked_display_usage_labels,
    distinct_candidate_lexeme_count,
    normalized_written_hash,
    prompt_fingerprint,
)
from api.services.hiragana_rules import is_valid_hiragana_reading
from api.services.learn import normalize_answer
from api.services.lexicon import (
    active_jmdict_snapshot,
    contains_kanji,
    contains_katakana,
    is_kanji_reading_eligible,
    normalize_reading,
    normalize_written,
)
from api.services.reading_distractors import (
    INSUFFICIENT_DISAMBIGUATION_EVIDENCE,
    MAX_PURE_SYNTHETIC_ASSIGNMENTS,
    MEANING_DISAMBIGUATED,
    MIN_EVIDENCE_BACKED_ASSIGNMENTS,
    PRONUNCIATION_VARIANT_AMBIGUOUS,
    SOURCE_INVALID,
    UNSAFE_PURE_SYNTHETIC_RULES,
    normalized_reading_hash,
    reading_pool_fingerprint,
    resolve_card_reading_target,
    validate_reading_distractor_diagnostic,
)
from api.services.vnext_execution import (
    KANJI_TO_HIRAGANA,
    resolve_required_version,
)


TARGET_RELATIVE_COMPONENTS = (
    'mora_edit_distance',
    'reading_edit_distance',
    'reading_length_delta',
    'phonological_similarity',
)


def _triple_reuse_report(canonical_triples, spelling_triples):
    def reused_at_least(counter, threshold):
        return sum(count >= threshold for count in counter.values())

    def top(counter, identity_key):
        return [
            {identity_key: list(identity), 'count': count}
            for identity, count in sorted(
                counter.items(),
                key=lambda item: (-item[1], item[0]),
            )[:20]
        ]

    return {
        'total_selected_triples': sum(canonical_triples.values()),
        'unique_canonical_lexeme_triples': len(canonical_triples),
        'unique_spelling_triples': len(spelling_triples),
        'max_canonical_lexeme_reuse': max(canonical_triples.values(), default=0),
        'max_spelling_reuse': max(spelling_triples.values(), default=0),
        'canonical_reused_at_least_2': reused_at_least(canonical_triples, 2),
        'canonical_reused_at_least_5': reused_at_least(canonical_triples, 5),
        'canonical_reused_at_least_10': reused_at_least(canonical_triples, 10),
        'canonical_reused_at_least_20': reused_at_least(canonical_triples, 20),
        'top_canonical_lexeme_triples': top(canonical_triples, 'lexeme_ids'),
        'top_spelling_triples': top(spelling_triples, 'spellings'),
    }


def _target_relative_component_report(values, selected_candidate_count):
    report = {'selected_candidate_count': selected_candidate_count}
    for component in TARGET_RELATIVE_COMPONENTS:
        observed = values[component]
        report[component] = {
            'count': len(observed),
            'minimum': min(observed, default=None),
            'maximum': max(observed, default=None),
            'average': (
                round(sum(observed) / len(observed), 6)
                if observed
                else None
            ),
        }
    report['same_deck'] = {
        'count': len(values['same_deck']),
        'true_count': sum(bool(value) for value in values['same_deck']),
    }
    return report


# These states are legitimate fallback outcomes for unchanged study material.
# A dictionary/card/rule version change naturally creates a new fingerprint and
# queues them again; an audit must not create an infinite retry loop meanwhile.
PERMANENT_POOL_ERRORS = frozenset({
    'source_reading_not_in_jmdict',
    'unverified_or_multiple_target_lexemes',
    'ambiguous_multiple_valid_readings',
    'ambiguous_unusable',
    PRONUNCIATION_VARIANT_AMBIGUOUS,
    INSUFFICIENT_DISAMBIGUATION_EVIDENCE,
    'skipped_no_kanji',
    'not_eligible',
    'ineligible_target',
    'insufficient_verified_distractors',
    'insufficient_runtime_distractors',
    INSUFFICIENT_DISTINCT_LEXEMES_ERROR,
    'insufficient_structural_pool',
})
RETRYABLE_JOB_REASONS = frozenset({
    DistractorGenerationJob.ReasonCode.RETRY_BACKOFF,
    DistractorGenerationJob.ReasonCode.DEPENDENCY_UNAVAILABLE,
    DistractorGenerationJob.ReasonCode.DICTIONARY_VERSION_MISMATCH,
    DistractorGenerationJob.ReasonCode.UNEXPECTED_ERROR,
})


AUDIT_PIPELINES = frozenset({
    DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
    DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
})


def _eligible_cards(*, card_ids=None, limit=None):
    cards = Card.objects.select_related('deck').order_by('id')
    if card_ids is not None:
        cards = cards.filter(pk__in=card_ids)
    selected = []
    for card in cards.iterator(chunk_size=500):
        if not is_kanji_reading_eligible(card):
            continue
        selected.append(card)
        if limit is not None and len(selected) >= limit:
            break
    return selected


def _reading_assignment_is_evidence_backed(row):
    if row.source == ReadingDistractorAssignment.Source.JMDICT:
        return row.evidence_lexicon_reading_id is not None
    if row.source == ReadingDistractorAssignment.Source.SAME_DECK:
        return row.source_card_id is not None
    return row.evidence_lexicon_reading_id is not None


def _reading_assignment_is_pure_synthetic(row):
    return (
        row.source == ReadingDistractorAssignment.Source.CODEX_BACKFILL
        and row.evidence_lexicon_reading_id is None
    )


def _reading_violations(card, prepared, snapshot, *, resolution=None):
    if prepared is None:
        return ['no_pool']
    violations = []
    rows = getattr(prepared, '_audit_accepted_assignments', None)
    if rows is None:
        rows = list(
            prepared.assignments.filter(
                validation_status=ReadingDistractorAssignment.ValidationStatus.ACCEPTED,
            ).order_by('position', 'id')
        )
    if len(rows) != 3:
        violations.append('insufficient_candidates')
    if [row.position for row in rows] != list(range(len(rows))):
        violations.append('invalid_positions')
    required_version = resolve_required_version(card, KANJI_TO_HIRAGANA)
    resolution = resolution or resolve_card_reading_target(
        card,
        snapshot=snapshot,
        validation_version=required_version,
    )
    resolved = set(resolution.valid_readings)
    accepted = {
        normalize_reading(value) for value in (prepared.valid_readings or [])
    }
    if snapshot is not None:
        if accepted != resolved:
            violations.append('valid_target_readings_mismatch')
        if resolution.card_correct_reading not in resolved:
            violations.append('source_reading_not_in_jmdict')
        if resolution.error:
            violations.append(resolution.error)
    seen = set()
    for row in rows:
        normalized = normalize_reading(row.distractor_reading)
        validated, rejection_reason, _metadata = (
            validate_reading_distractor_diagnostic(
                row.distractor_reading,
                correct_reading=card.front_reading,
                seen=accepted | seen,
            )
        )
        if validated is None:
            violations.append(
                f'invalid_distractor_{rejection_reason}'
            )
        if not row.distractor_reading or not is_valid_hiragana_reading(row.distractor_reading):
            violations.append('invalid_hiragana')
        if normalized != row.normalized_reading or normalized_reading_hash(normalized) != row.normalized_reading_hash:
            violations.append('invalid_normalization')
        if normalized in accepted:
            violations.append('accepted_reading_used')
        if normalized in seen:
            violations.append('duplicate_choice')
        seen.add(normalized)
        if row.source == ReadingDistractorAssignment.Source.JMDICT and (
            row.evidence_lexicon_reading_id is None
            or not row.evidence_written_form
            or not row.source_dictionary
            or not row.source_dictionary_version
        ):
            violations.append('missing_jmdict_evidence')
    if (
        prepared.status == ReadingDistractorSet.Status.COMPLETED
        and len(rows) == 3
        and len(({normalize_reading(card.front_reading)} | seen) & accepted) != 1
    ):
        violations.append('invalid_final_target_reading_choice_count')
    evidence_backed = sum(
        _reading_assignment_is_evidence_backed(row) for row in rows
    )
    pure_synthetic = [
        row for row in rows
        if _reading_assignment_is_pure_synthetic(row)
    ]
    if len(rows) == 3 and evidence_backed < MIN_EVIDENCE_BACKED_ASSIGNMENTS:
        violations.append('insufficient_evidence_backed_candidates')
    if len(pure_synthetic) > MAX_PURE_SYNTHETIC_ASSIGNMENTS:
        violations.append('synthetic_quota_exceeded')
    if any(
        row.transformation_signature in UNSAFE_PURE_SYNTHETIC_RULES
        for row in pure_synthetic
    ):
        violations.append('unsafe_synthetic_transformation')
    if snapshot is not None and (
        prepared.correct_answer_fingerprint
        != reading_pool_fingerprint(
            card,
            snapshot,
            validation_version=required_version,
        )
        or prepared.validation_version != required_version
        or prepared.source_dictionary_version != snapshot.source_version
    ):
        violations.append('version_mismatch')
    return sorted(set(violations))


def _reading_target_metrics(
    card,
    prepared,
    snapshot,
    rows,
    *,
    resolution=None,
    violations=None,
):
    resolution = resolution or resolve_card_reading_target(
        card,
        snapshot=snapshot,
        validation_version=resolve_required_version(
            card,
            KANJI_TO_HIRAGANA,
        ),
    )
    valid_readings = set(resolution.valid_readings)
    if snapshot is None and not valid_readings and prepared is not None:
        valid_readings = {
            normalize_reading(value) for value in (prepared.valid_readings or [])
        }
    correct = normalize_reading(card.front_reading)
    alternates = valid_readings - {correct}
    distractors = {
        normalize_reading(row.distractor_reading)
        for row in rows
        if normalize_reading(row.distractor_reading)
    }
    collisions = distractors & alternates
    has_final_choices = bool(
        prepared is not None
        and prepared.status == ReadingDistractorSet.Status.COMPLETED
        and len(rows) == 3
    )
    final_valid_count = (
        len(({correct} | distractors) & valid_readings)
        if has_final_choices
        else 0
    )
    support_by_reading = {
        item.normalized_reading: item
        for item in getattr(resolution, 'reading_support', ())
    }
    target_support = support_by_reading.get(correct)
    alternate_support = [
        support_by_reading[reading]
        for reading in sorted(alternates)
        if reading in support_by_reading
    ]
    target_entry_ids = list(getattr(target_support, 'entry_ids', ()))
    target_sense_ids = list(getattr(target_support, 'sense_ids', ()))
    alternate_details = [
        {
            'reading': support.normalized_reading,
            'entry_ids': list(support.entry_ids),
            'sense_ids': list(support.sense_ids),
        }
        for support in alternate_support
    ]
    shared_entries = sorted({
        entry_id
        for support in alternate_support
        for entry_id in set(target_entry_ids) & set(support.entry_ids)
    })
    shared_senses = sorted({
        sense_id
        for support in alternate_support
        for sense_id in set(target_sense_ids) & set(support.sense_ids)
    })
    if len(valid_readings) > 1:
        if (
            has_final_choices
            and not (violations or [])
            and final_valid_count == 1
            and not collisions
        ):
            final_action = 'multi_reading_mcq'
        elif resolution.ambiguity_mode != MEANING_DISAMBIGUATED:
            final_action = 'skip_pronunciation_unusable'
        else:
            final_action = 'safe_typing_with_qualified_context'
    elif resolution.ambiguity_mode == SOURCE_INVALID:
        final_action = 'skip_pronunciation_source_invalid'
    elif has_final_choices:
        final_action = 'reading_mcq'
    else:
        final_action = 'reading_typing'
    return {
        'card_id': card.pk,
        'valid_target_reading_count': len(valid_readings),
        'ambiguity_mode': resolution.ambiguity_mode,
        'hint_required': resolution.hint_required,
        'hint_source': getattr(resolution, 'hint_source', ''),
        'hint_present': bool(getattr(resolution, 'hint_present', False)),
        'hint_qualified': bool(getattr(resolution, 'hint_qualified', False)),
        'qualification_reason': getattr(resolution, 'qualification_reason', ''),
        'target_reading_support_entry_ids': target_entry_ids,
        'target_reading_support_sense_ids': target_sense_ids,
        'alternate_reading_support': alternate_details,
        'shared_support': bool(shared_entries or shared_senses),
        'shared_entry_ids': shared_entries,
        'shared_sense_ids': shared_senses,
        'alternate_valid_reading_count': len(alternates),
        'alternate_valid_reading_collision_count': len(collisions),
        'final_valid_target_reading_choice_count': final_valid_count,
        'final_action': final_action,
    }


def _reverse_violations(card, prepared, snapshot):
    if prepared is None:
        return ['no_pool']
    violations = []
    rows = getattr(prepared, '_audit_accepted_candidates', None)
    if rows is None:
        rows = list(
            prepared.candidates.filter(
                validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
            ).select_related('lexicon_written_form__entry__snapshot')
        )
    if len(rows) < 3:
        violations.append('insufficient_candidates')
    if distinct_candidate_lexeme_count(rows) < 3:
        violations.append(INSUFFICIENT_DISTINCT_LEXEMES_ERROR)
    seen = set()
    target_normalized = normalize_answer(card.front_content)
    for row in rows:
        normalized = normalize_answer(row.normalized_text)
        if not row.display_text or not normalized:
            violations.append('empty_candidate')
        if normalized in seen:
            violations.append('duplicate_choice')
        seen.add(normalized)
        if normalized == target_normalized:
            violations.append('correct_answer_used')
        if (
            not contains_kanji(row.display_text)
            or contains_katakana(row.display_text)
            or row.lexicon_written_form_id is None
        ):
            violations.append('invalid_candidate')
            continue
        if (
            normalize_answer(row.lexicon_written_form.normalized_written_form) != normalized
            or normalized_written_hash(row.normalized_text) != row.normalized_text_hash
        ):
            violations.append('invalid_evidence')
        if snapshot is not None and row.lexicon_written_form.entry.snapshot_id != snapshot.pk:
            violations.append('stale_jmdict_evidence')
        if (
            prepared.target_entry_id is not None
            and row.lexicon_written_form.entry_id == prepared.target_entry_id
        ):
            violations.append('same_lexeme')
        if blocked_display_usage_labels(row.lexicon_written_form):
            violations.append('blocked_orthography_candidate')
    if prepared.ambiguity_mode == HiraganaKanjiDistractorSet.AmbiguityMode.UNUSABLE:
        violations.append('ambiguous_target')
    if (
        prepared.ambiguity_mode == HiraganaKanjiDistractorSet.AmbiguityMode.MEANING_REQUIRED
        and not (prepared.hint_snapshot or prepared.context_snapshot)
    ):
        violations.append('missing_meaning_context')
    if snapshot is not None and (
        prepared.prompt_fingerprint != prompt_fingerprint(card, snapshot)
        or prepared.validation_version != HIRAGANA_KANJI_VALIDATION_VERSION
        or prepared.source_dictionary_version != snapshot.source_version
    ):
        violations.append('version_mismatch')
    return sorted(set(violations))


def _snapshot_violations(question):
    choices = question.choices or []
    if not isinstance(choices, list) or len(choices) != 4 or not all(isinstance(row, dict) for row in choices):
        return ['choice_count']
    normalized = [normalize_answer(row.get('text', '')) for row in choices]
    if not all(normalized):
        return ['empty_choice']
    if len(set(normalized)) != 4:
        return ['duplicate_choice']
    if question.question_type == LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE:
        ids = [row.get('card_id') for row in choices]
        correct = [row for row in choices if row.get('card_id') == question.card_id]
        if not all(isinstance(value, int) for value in ids) or len(set(ids)) != 4:
            return ['invalid_choice_ids']
        if len(correct) != 1:
            return ['incorrect_correct_count']
        if (
            not is_valid_hiragana_reading(question.correct_answer_snapshot)
            or normalize_reading(correct[0].get('text', ''))
            != normalize_reading(question.correct_answer_snapshot)
        ):
            return ['invalid_correct_answer']
        if any(not is_valid_hiragana_reading(row.get('text', '')) for row in choices):
            return ['invalid_hiragana']
        valid_target_readings = {
            normalize_reading(value)
            for value in (question.accepted_orthographies or [])
            if normalize_reading(value)
        }
        if not valid_target_readings:
            valid_target_readings = set(
                resolve_card_reading_target(
                    question.card,
                    validation_version=resolve_required_version(
                        question.card,
                        KANJI_TO_HIRAGANA,
                    ),
                ).valid_readings
            )
        valid_choice_count = sum(
            normalize_reading(row.get('text', '')) in valid_target_readings
            for row in choices
        )
        if (
            normalize_reading(question.correct_answer_snapshot)
            not in valid_target_readings
            or valid_choice_count != 1
        ):
            return ['invalid_final_target_reading_choice_count']
        if (
            len(valid_target_readings) > 1
            and resolve_required_version(
                question.card,
                KANJI_TO_HIRAGANA,
            ) != '9'
            and (
                not question.hint_required or not question.hint_snapshot
            )
        ):
            return ['missing_multi_reading_hint']
        if question.status == LearnQuestion.Status.PENDING:
            seen = set(valid_target_readings)
            for row in choices:
                if row.get('card_id') == question.card_id:
                    continue
                validated, reason, _metadata = (
                    validate_reading_distractor_diagnostic(
                        row.get('text', ''),
                        correct_reading=question.correct_answer_snapshot,
                        seen=seen,
                    )
                )
                if validated is None:
                    return [f'invalid_distractor_{reason}']
                seen.add(validated)
        return []
    if question.question_type == LearnQuestion.QuestionType.READING_TO_KANJI:
        ids = [row.get('choice_id') for row in choices]
        correct = [row for row in choices if row.get('choice_id') == question.correct_choice_id]
        if (
            question.choice_schema_version < 2
            or not all(isinstance(value, str) and value for value in ids)
            or len(set(ids)) != 4
        ):
            return ['invalid_choice_ids']
        if list(question.accepted_choice_ids or []) != [question.correct_choice_id] or len(correct) != 1:
            return ['incorrect_correct_count']
        if (
            normalize_answer(correct[0].get('text', '')) != normalize_answer(question.correct_answer_snapshot)
            or not contains_kanji(correct[0].get('text', ''))
            or contains_katakana(correct[0].get('text', ''))
        ):
            return ['invalid_correct_answer']
        if any(
            not contains_kanji(row.get('text', '')) or contains_katakana(row.get('text', ''))
            for row in choices
        ):
            return ['invalid_candidate']
    return []


def _question_types_for_pipeline(pipeline):
    if pipeline == DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA:
        return [LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE]
    if pipeline == DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI:
        return [LearnQuestion.QuestionType.READING_TO_KANJI]
    return [
        LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
        LearnQuestion.QuestionType.READING_TO_KANJI,
    ]


def _empty_reading_report(eligible):
    return Counter({
        'eligible': eligible, 'ready': 0, 'queued': 0, 'running': 0,
        'paused': 0, 'failed': 0, 'stale': 0, 'no_pool': 0,
        'invalid': 0, 'insufficient_candidates': 0,
    })


def _empty_reverse_report(eligible):
    return Counter({
        'eligible': eligible, 'pool_exists': 0, 'ready': 0, 'pending': 0,
        'queued': 0, 'running': 0, 'paused': 0, 'failed': 0,
        'stale': 0, 'no_pool': 0, 'invalid': 0,
        'insufficient_candidates': 0, 'insufficient_distinct_lexemes': 0,
    })


def _summary_reading(card_ids, snapshot):
    report = _empty_reading_report(len(card_ids))
    rows = list(
        ReadingDistractorSet.objects.filter(card_id__in=card_ids)
        .annotate(
            accepted_count=Count(
                'assignments',
                filter=Q(
                    assignments__validation_status=
                    ReadingDistractorAssignment.ValidationStatus.ACCEPTED,
                ),
            ),
        )
        .values(
            'card_id', 'status', 'validation_version', 'source_dictionary_version',
            'last_error', 'accepted_count',
        )
    )
    report['no_pool'] = len(card_ids) - len(rows)
    report['queued'] += report['no_pool']
    reasons = Counter()
    for row in rows:
        current = (
            snapshot is not None
            and row['validation_version'] == resolve_required_version(
                row['card_id'],
                KANJI_TO_HIRAGANA,
            )
            and row['source_dictionary_version'] == snapshot.source_version
            and row['accepted_count'] == 3
        )
        if row['status'] == ReadingDistractorSet.Status.COMPLETED and current:
            report['ready'] += 1
        elif row['status'] == ReadingDistractorSet.Status.COMPLETED:
            report['stale'] += 1
        else:
            report[row['status']] += 1
        if row['accepted_count'] < 3:
            report['insufficient_candidates'] += 1
        if row['last_error']:
            reasons[row['last_error']] += 1
    report['fallback_only'] = max(0, report['eligible'] - report['ready'])
    return report, reasons


def _summary_reverse(card_ids, snapshot):
    report = _empty_reverse_report(len(card_ids))
    rows = list(
        HiraganaKanjiDistractorSet.objects.filter(card_id__in=card_ids)
        .select_related('card__deck')
        .annotate(
            accepted_count=Count(
                'candidates',
                filter=Q(
                    candidates__validation_status=
                    HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
                ),
                distinct=True,
            ),
            current_accepted_count=Count(
                'candidates',
                filter=Q(
                    candidates__validation_status=
                    HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
                    candidates__validation_version=
                    HIRAGANA_KANJI_VALIDATION_VERSION,
                    candidates__lexicon_written_form__isnull=False,
                ),
                distinct=True,
            ),
            distinct_lexeme_count=Count(
                'candidates__lexicon_written_form__entry_id',
                filter=Q(
                    candidates__validation_status=
                    HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
                    candidates__validation_version=
                    HIRAGANA_KANJI_VALIDATION_VERSION,
                    candidates__lexicon_written_form__isnull=False,
                ),
                distinct=True,
            ),
        )
    )
    report['pool_exists'] = len(rows)
    report['no_pool'] = len(card_ids) - len(rows)
    for row in rows:
        current = (
            snapshot is not None
            and row.validation_version == HIRAGANA_KANJI_VALIDATION_VERSION
            and row.source_dictionary_version == snapshot.source_version
            and row.prompt_fingerprint == prompt_fingerprint(row.card, snapshot)
            and row.current_accepted_count >= 3
            and row.distinct_lexeme_count >= 3
        )
        if row.status == HiraganaKanjiDistractorSet.Status.COMPLETED and current:
            report['ready'] += 1
        elif row.status == HiraganaKanjiDistractorSet.Status.COMPLETED:
            report['stale'] += 1
        else:
            report[row.status] += 1
        if row.accepted_count < 3:
            report['insufficient_candidates'] += 1
        if row.distinct_lexeme_count < 3:
            report['insufficient_distinct_lexemes'] += 1
    report['fallback_only'] = max(0, report['eligible'] - report['ready'])
    reasons = Counter({
        row['last_error']: row['count']
        for row in (
            HiraganaKanjiDistractorSet.objects.filter(
                card_id__in=card_ids,
            )
            .exclude(last_error='')
            .values('last_error')
            .annotate(count=Count('id'))
        )
    })
    return report, reasons


def _audit_questions(*, pipeline, card_ids, summary_only, invalid):
    question_types = _question_types_for_pipeline(pipeline)
    questions = LearnQuestion.objects.filter(question_type__in=question_types)
    if card_ids:
        questions = questions.filter(card_id__in=card_ids)
    if summary_only:
        return {
            'audited': questions.count(),
            'invalid_snapshots': None,
            'question_types': question_types,
            'deep_validated': False,
        }
    report = Counter(audited=0, invalid_snapshots=0)
    for question in questions.iterator(chunk_size=500):
        report['audited'] += 1
        violations = _snapshot_violations(question)
        if violations:
            report['invalid_snapshots'] += 1
            invalid.append({'question_id': question.pk, 'violations': violations})
    return {
        **dict(report),
        'question_types': question_types,
        'deep_validated': True,
    }


def audit_distractor_pools(
    *,
    pipeline='all',
    card_ids=None,
    limit=None,
    summary_only=False,
):
    """Return a bounded read-only report; never alters pools, jobs, or questions."""
    if pipeline != 'all' and pipeline not in AUDIT_PIPELINES:
        raise ValueError(f'Unsupported audit pipeline: {pipeline}')
    snapshot = active_jmdict_snapshot()
    cards = _eligible_cards(card_ids=card_ids, limit=limit)
    selected_ids = [card.pk for card in cards]
    bounded = card_ids is not None or limit is not None
    report = {
        'source_dictionary_version': getattr(snapshot, 'source_version', None),
        'scope': {
            'pipeline': pipeline,
            'summary_only': bool(summary_only),
            'limit': limit,
            'selected_count': len(selected_ids),
            'selected_card_ids': selected_ids if bounded else [],
        },
    }
    reasons = {'jobs': Counter()}
    invalid = {'learn_questions': []}

    audit_reading = pipeline in {
        'all', DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
    }
    audit_reverse = pipeline in {
        'all', DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
    }
    if audit_reading:
        invalid['kanji_to_hiragana'] = []
        if summary_only:
            reading, reasons['kanji_to_hiragana'] = _summary_reading(
                selected_ids, snapshot,
            )
        else:
            reading = _empty_reading_report(len(cards))
            reading_quality = Counter(
                evidence_backed_distractors=0,
                pure_synthetic_distractors=0,
                multi_reading_targets=0,
                multi_reading_ready=0,
                multi_reading_fallback=0,
                multi_reading_with_hint=0,
                multi_reading_without_usable_hint=0,
                alternate_valid_reading_count=0,
                alternate_valid_reading_collision_count=0,
                hint_required_targets=0,
                multi_reading_semantically_disambiguable=0,
                multi_reading_pronunciation_variant_ambiguous=0,
                multi_reading_insufficient_disambiguation_evidence=0,
                multi_reading_source_invalid=0,
                hint_present_count=0,
                hint_disambiguation_qualified_count=0,
                hint_present_but_not_disambiguating_count=0,
                ambiguous_typing_blocked_count=0,
                multi_reading_MCQs=0,
                multi_reading_skipped=0,
                double_correct_collision_count=0,
            )
            source_distribution = Counter()
            transformation_families = Counter()
            valid_reading_count_distribution = Counter()
            ambiguity_mode_distribution = Counter()
            final_valid_choice_count_distribution = Counter()
            reading_target_metrics = []
            reasons['kanji_to_hiragana'] = Counter()
            accepted_rows = ReadingDistractorAssignment.objects.filter(
                validation_status=ReadingDistractorAssignment.ValidationStatus.ACCEPTED,
            ).order_by('position', 'id')
            reading_sets = {
                item.card_id: item
                for item in ReadingDistractorSet.objects.filter(card_id__in=selected_ids)
                .prefetch_related(Prefetch(
                    'assignments',
                    queryset=accepted_rows,
                    to_attr='_audit_accepted_assignments',
                ))
            }
            for card in cards:
                prepared = reading_sets.get(card.pk)
                rows = (
                    prepared._audit_accepted_assignments
                    if prepared is not None
                    else []
                )
                for row in rows:
                    source_distribution[row.source] += 1
                    if _reading_assignment_is_evidence_backed(row):
                        reading_quality['evidence_backed_distractors'] += 1
                    elif _reading_assignment_is_pure_synthetic(row):
                        reading_quality['pure_synthetic_distractors'] += 1
                    if row.transformation_signature.startswith('rule:'):
                        transformation_families[
                            row.transformation_signature.split(':', 1)[1] or 'other'
                        ] += 1
                target_resolution = resolve_card_reading_target(
                    card,
                    snapshot=snapshot,
                    validation_version=resolve_required_version(
                        card,
                        KANJI_TO_HIRAGANA,
                    ),
                )
                violations = _reading_violations(
                    card,
                    prepared,
                    snapshot,
                    resolution=target_resolution,
                )
                target_metrics = _reading_target_metrics(
                    card,
                    prepared,
                    snapshot,
                    rows,
                    resolution=target_resolution,
                    violations=violations,
                )
                reading_target_metrics.append(target_metrics)
                valid_reading_count_distribution[
                    str(target_metrics['valid_target_reading_count'])
                ] += 1
                ambiguity_mode_distribution[
                    target_metrics['ambiguity_mode'] or 'unresolved'
                ] += 1
                final_valid_choice_count_distribution[
                    str(target_metrics['final_valid_target_reading_choice_count'])
                ] += 1
                reading_quality['alternate_valid_reading_count'] += (
                    target_metrics['alternate_valid_reading_count']
                )
                reading_quality['alternate_valid_reading_collision_count'] += (
                    target_metrics['alternate_valid_reading_collision_count']
                )
                if target_metrics['hint_required']:
                    reading_quality['hint_required_targets'] += 1
                if target_metrics['valid_target_reading_count'] > 1:
                    reading_quality['multi_reading_targets'] += 1
                    if target_metrics['hint_present']:
                        reading_quality['multi_reading_with_hint'] += 1
                    if not target_metrics['hint_qualified']:
                        reading_quality['multi_reading_without_usable_hint'] += 1
                    if target_metrics['hint_present']:
                        reading_quality['hint_present_count'] += 1
                    if target_metrics['hint_qualified']:
                        reading_quality['hint_disambiguation_qualified_count'] += 1
                    elif target_metrics['hint_present']:
                        reading_quality['hint_present_but_not_disambiguating_count'] += 1
                    mode = target_metrics['ambiguity_mode']
                    if mode == MEANING_DISAMBIGUATED:
                        reading_quality['multi_reading_semantically_disambiguable'] += 1
                    elif mode == PRONUNCIATION_VARIANT_AMBIGUOUS:
                        reading_quality['multi_reading_pronunciation_variant_ambiguous'] += 1
                    elif mode == INSUFFICIENT_DISAMBIGUATION_EVIDENCE:
                        reading_quality['multi_reading_insufficient_disambiguation_evidence'] += 1
                    elif mode == SOURCE_INVALID:
                        reading_quality['multi_reading_source_invalid'] += 1
                    if target_metrics['final_action'] == 'multi_reading_mcq':
                        reading_quality['multi_reading_MCQs'] += 1
                    elif target_metrics['final_action'] == 'skip_pronunciation_unusable':
                        reading_quality['multi_reading_skipped'] += 1
                        reading_quality['ambiguous_typing_blocked_count'] += 1
                if (
                    target_metrics['alternate_valid_reading_collision_count'] > 0
                    or target_metrics['final_valid_target_reading_choice_count'] > 1
                ):
                    reading_quality['double_correct_collision_count'] += 1
                if prepared is None:
                    reading['no_pool'] += 1
                    reading['queued'] += 1
                elif prepared.status == ReadingDistractorSet.Status.COMPLETED and not violations:
                    reading['ready'] += 1
                    if target_metrics['valid_target_reading_count'] > 1:
                        reading_quality['multi_reading_ready'] += 1
                elif prepared.status == ReadingDistractorSet.Status.COMPLETED:
                    reading['stale'] += 1
                else:
                    reading[prepared.status] += 1
                if 'insufficient_candidates' in violations:
                    reading['insufficient_candidates'] += 1
                malformed = [value for value in violations if value != 'version_mismatch']
                if malformed:
                    reading['invalid'] += 1
                if prepared is not None and prepared.last_error:
                    reasons['kanji_to_hiragana'][prepared.last_error] += 1
                if violations:
                    invalid['kanji_to_hiragana'].append({
                        'card_id': card.pk,
                        'violations': violations,
                    })
                if (
                    target_metrics['valid_target_reading_count'] > 1
                    and not (
                        prepared is not None
                        and prepared.status == ReadingDistractorSet.Status.COMPLETED
                        and not violations
                    )
                ):
                    reading_quality['multi_reading_fallback'] += 1
            reading['fallback_only'] = max(0, reading['eligible'] - reading['ready'])
        report['kanji_to_hiragana'] = dict(reading)
        if not summary_only:
            report['kanji_to_hiragana_quality'] = {
                **dict(reading_quality),
                'multi_reading_READY': reading_quality['multi_reading_ready'],
                'source_distribution': dict(source_distribution),
                'transformation_families': dict(transformation_families),
                'valid_target_reading_count': {
                    'distribution': dict(valid_reading_count_distribution),
                },
                'ambiguity_mode': dict(ambiguity_mode_distribution),
                'final_valid_target_reading_choice_count': {
                    'distribution': dict(final_valid_choice_count_distribution),
                },
            }
            report['kanji_to_hiragana_target_metrics'] = reading_target_metrics

    if audit_reverse:
        invalid['hiragana_to_kanji'] = []
        if summary_only:
            reverse, reasons['hiragana_to_kanji'] = _summary_reverse(
                selected_ids, snapshot,
            )
        else:
            reverse = _empty_reverse_report(len(cards))
            reverse_quality = Counter(
                candidate_count=0,
                distinct_candidate_lexeme_count=0,
                runtime_selected_count=0,
                runtime_distinct_lexeme_count=0,
                duplicate_lexeme_final_choices=0,
                blocked_orthography_candidate_count=0,
                selected_blocked_orthography_count=0,
                affected_pool_count=0,
            )
            blocked_orthography_breakdown = Counter({
                label: 0 for label in sorted(BLOCKED_DISPLAY_USAGE_LABELS)
            })
            canonical_triples = Counter()
            spelling_triples = Counter()
            target_relative_values = {
                component: []
                for component in (*TARGET_RELATIVE_COMPONENTS, 'same_deck')
            }
            target_relative_selected_count = 0
            quality_floor = Counter(
                selected_candidate_count=0,
                pass_count=0,
                fail_count=0,
                missing_count=0,
            )
            quality_floor_reasons = Counter()
            reasons['hiragana_to_kanji'] = Counter()
            accepted_rows = HiraganaKanjiDistractorCandidate.objects.filter(
                validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
            ).select_related('lexicon_written_form__entry__snapshot')
            reverse_sets = {
                item.card_id: item
                for item in HiraganaKanjiDistractorSet.objects.filter(card_id__in=selected_ids)
                .prefetch_related(Prefetch(
                    'candidates',
                    queryset=accepted_rows,
                    to_attr='_audit_accepted_candidates',
                ))
            }
            for card in cards:
                prepared = reverse_sets.get(card.pk)
                rows = (
                    prepared._audit_accepted_candidates
                    if prepared is not None
                    else []
                )
                blocked_rows = [
                    row
                    for row in rows
                    if blocked_display_usage_labels(row.lexicon_written_form)
                ]
                if blocked_rows:
                    reverse_quality['affected_pool_count'] += 1
                reverse_quality['blocked_orthography_candidate_count'] += len(
                    blocked_rows,
                )
                for row in blocked_rows:
                    blocked_orthography_breakdown.update(
                        blocked_display_usage_labels(row.lexicon_written_form),
                    )
                selected = _select_diverse(
                    rows,
                    rng=random.Random(card.pk),
                )
                selected_distinct_count = distinct_candidate_lexeme_count(selected)
                reverse_quality['candidate_count'] += len(rows)
                reverse_quality['distinct_candidate_lexeme_count'] += (
                    distinct_candidate_lexeme_count(rows)
                )
                reverse_quality['runtime_selected_count'] += len(selected)
                reverse_quality['runtime_distinct_lexeme_count'] += (
                    selected_distinct_count
                )
                reverse_quality['selected_blocked_orthography_count'] += sum(
                    bool(blocked_display_usage_labels(row.lexicon_written_form))
                    for row in selected
                )
                reverse_quality['duplicate_lexeme_final_choices'] += (
                    len(selected) - selected_distinct_count
                )
                violations = _reverse_violations(card, prepared, snapshot)
                ready_for_quality = bool(
                    prepared is not None
                    and prepared.status
                    == HiraganaKanjiDistractorSet.Status.COMPLETED
                    and not violations
                )
                if (
                    ready_for_quality
                    and len(selected) == 3
                    and selected_distinct_count == 3
                ):
                    canonical_triples[tuple(sorted(
                        row.lexicon_written_form.entry.entry_id
                        for row in selected
                    ))] += 1
                    spelling_triples[tuple(sorted(
                        normalize_written(row.display_text)
                        for row in selected
                    ))] += 1
                    target_relative_selected_count += len(selected)
                    for row in selected:
                        features = row.rank_features or {}
                        for component in target_relative_values:
                            value = features.get(component)
                            if isinstance(value, (int, float, bool)):
                                target_relative_values[component].append(value)
                        quality_floor['selected_candidate_count'] += 1
                        floor_pass = features.get('quality_floor_pass')
                        if floor_pass is True:
                            quality_floor['pass_count'] += 1
                        elif floor_pass is False:
                            quality_floor['fail_count'] += 1
                        else:
                            quality_floor['missing_count'] += 1
                        floor_reason = features.get('quality_floor_reason')
                        if isinstance(floor_reason, str) and floor_reason:
                            quality_floor_reasons[floor_reason] += 1
                if prepared is None:
                    reverse['no_pool'] += 1
                else:
                    reverse['pool_exists'] += 1
                    if prepared.status == HiraganaKanjiDistractorSet.Status.COMPLETED and not violations:
                        reverse['ready'] += 1
                    elif prepared.status == HiraganaKanjiDistractorSet.Status.COMPLETED:
                        reverse['stale'] += 1
                    else:
                        reverse[prepared.status] += 1
                if 'insufficient_candidates' in violations:
                    reverse['insufficient_candidates'] += 1
                if INSUFFICIENT_DISTINCT_LEXEMES_ERROR in violations:
                    reverse['insufficient_distinct_lexemes'] += 1
                malformed = [value for value in violations if value != 'version_mismatch']
                if malformed:
                    reverse['invalid'] += 1
                if prepared is not None and prepared.last_error:
                    reasons['hiragana_to_kanji'][prepared.last_error] += 1
                if violations:
                    invalid['hiragana_to_kanji'].append({
                        'card_id': card.pk,
                        'violations': violations,
                    })
            reverse['fallback_only'] = max(0, reverse['eligible'] - reverse['ready'])
        report['hiragana_to_kanji'] = dict(reverse)
        if not summary_only:
            report['hiragana_to_kanji_quality'] = {
                **dict(reverse_quality),
                'blocked_orthography_breakdown': dict(
                    blocked_orthography_breakdown,
                ),
                'exact_triple_reuse': _triple_reuse_report(
                    canonical_triples,
                    spelling_triples,
                ),
                'target_relative_score_components': (
                    _target_relative_component_report(
                        target_relative_values,
                        target_relative_selected_count,
                    )
                ),
                'target_relative_quality_floor': {
                    **dict(quality_floor),
                    'reasons': dict(quality_floor_reasons),
                },
            }

    report['learn_questions'] = _audit_questions(
        pipeline=pipeline,
        card_ids=selected_ids,
        summary_only=summary_only,
        invalid=invalid['learn_questions'],
    )
    job_pipelines = list(AUDIT_PIPELINES) if pipeline == 'all' else [pipeline]
    job_reasons = (
        DistractorGenerationJob.objects.filter(pipeline__in=job_pipelines)
        .exclude(reason_code='')
        .values('pipeline', 'reason_code')
        .annotate(count=Count('id'))
    )
    reasons['jobs'].update({
        f"{row['pipeline']}:{row['reason_code']}": row['count']
        for row in job_reasons
    })
    report['failure_reasons'] = {
        key: dict(value) for key, value in reasons.items()
    }
    report['invalid_records'] = invalid if not summary_only else {
        key: [] for key in invalid
    }
    return report


def _pool_error_is_retryable(value):
    return str(value or '') not in PERMANENT_POOL_ERRORS


def repair_distractor_pools():
    """Mark only stale/invalid/retryable pools, then enqueue existing workers."""
    from api.services.distractor_generation import (
        enqueue_card_distractor_generation,
        enqueue_deck_distractor_rebuild,
    )

    snapshot = active_jmdict_snapshot()
    repaired = Counter()
    deck_ids = set()
    for card in _eligible_cards():
        reading = ReadingDistractorSet.objects.filter(card=card).prefetch_related('assignments').first()
        reverse = HiraganaKanjiDistractorSet.objects.filter(card=card).prefetch_related('candidates').first()
        reading_violations = _reading_violations(card, reading, snapshot)
        reverse_violations = _reverse_violations(card, reverse, snapshot)
        queue_card = False
        with transaction.atomic():
            if reading is None:
                queue_card = True
                repaired['kanji_to_hiragana_no_pool'] += 1
            elif reading.status == ReadingDistractorSet.Status.COMPLETED and reading_violations:
                reading.status = ReadingDistractorSet.Status.QUEUED
                reading.last_error = f'audit:{reading_violations[0]}'[:500]
                reading.completed_at = None
                reading.save(update_fields=['status', 'last_error', 'completed_at', 'updated_at'])
                queue_card = True
                repaired['kanji_to_hiragana_invalid'] += 1
            elif reading.status == ReadingDistractorSet.Status.QUEUED:
                queue_card = True
                repaired['kanji_to_hiragana_queued'] += 1
            elif reading.status == ReadingDistractorSet.Status.PAUSED and _pool_error_is_retryable(reading.last_error):
                reading.status = ReadingDistractorSet.Status.QUEUED
                reading.completed_at = None
                reading.save(update_fields=['status', 'completed_at', 'updated_at'])
                queue_card = True
                repaired['kanji_to_hiragana_resumed'] += 1
            elif reading.status == ReadingDistractorSet.Status.FAILED and _pool_error_is_retryable(reading.last_error):
                reading.status = ReadingDistractorSet.Status.QUEUED
                reading.completed_at = None
                reading.save(update_fields=['status', 'completed_at', 'updated_at'])
                queue_card = True
                repaired['kanji_to_hiragana_retried'] += 1

            if reverse is None:
                queue_card = True
                repaired['hiragana_to_kanji_no_pool'] += 1
            elif reverse.status == HiraganaKanjiDistractorSet.Status.COMPLETED and reverse_violations:
                reverse.status = HiraganaKanjiDistractorSet.Status.STALE
                reverse.last_error = f'audit:{reverse_violations[0]}'[:500]
                reverse.completed_at = None
                reverse.save(update_fields=['status', 'last_error', 'completed_at', 'updated_at'])
                queue_card = True
                repaired['hiragana_to_kanji_invalid'] += 1
            elif reverse.status in {HiraganaKanjiDistractorSet.Status.PENDING, HiraganaKanjiDistractorSet.Status.STALE}:
                queue_card = True
                repaired['hiragana_to_kanji_queued'] += 1
            elif reverse.status == HiraganaKanjiDistractorSet.Status.FAILED and _pool_error_is_retryable(reverse.last_error):
                reverse.status = HiraganaKanjiDistractorSet.Status.STALE
                reverse.completed_at = None
                reverse.save(update_fields=['status', 'completed_at', 'updated_at'])
                queue_card = True
                repaired['hiragana_to_kanji_retried'] += 1
        if queue_card:
            enqueue_card_distractor_generation(card)
            deck_ids.add(card.deck_id)

    retryable_jobs = DistractorGenerationJob.objects.filter(
        status__in=[DistractorGenerationJob.Status.FAILED, DistractorGenerationJob.Status.PAUSED],
        reason_code__in=RETRYABLE_JOB_REASONS,
        attempt_count__lt=max(1, int(getattr(settings, 'DISTRACTOR_JOB_MAX_ATTEMPTS', 3))),
    )
    now = timezone.now()
    repaired['jobs_retried'] = retryable_jobs.update(
        status=DistractorGenerationJob.Status.QUEUED,
        reason_code=DistractorGenerationJob.ReasonCode.RETRY_BACKOFF,
        started_at=None,
        completed_at=None,
        updated_at=now,
    )
    for deck_id in sorted(deck_ids):
        enqueue_deck_distractor_rebuild(deck_id)
    repaired['deck_rebuilds_enqueued'] = len(deck_ids)
    return dict(repaired)
