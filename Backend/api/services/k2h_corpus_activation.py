import hashlib
import json
from pathlib import Path

from django.db import transaction
from django.utils import timezone

from api.models import (
    Card,
    DistractorGenerationJob,
    LexiconReading,
    ReadingDistractorAssignment,
    ReadingDistractorSet,
)
from api.services.hiragana_rules import is_valid_hiragana_reading
from api.services.hiragana_rules import HIRAGANA_RE
from api.services.lexicon import (
    active_jmdict_snapshot,
    contains_kanji,
    is_kanji_reading_eligible,
    normalize_reading,
    normalize_written,
    reading_applies_to_written_form,
)
from api.services.reading_distractors import (
    READING_IMPLEMENTED_VERSION,
    normalized_reading_hash,
    reading_fingerprint,
    reading_pool_fingerprint,
    resolve_card_reading_target,
    validate_reading_distractor_diagnostic,
)
from api.services.vnext_execution import (
    KANJI_TO_HIRAGANA,
    clear_persisted_activation_cache,
    resolve_required_version,
)


ACTIVATION_REASON = DistractorGenerationJob.ReasonCode.AUDITED_CORPUS_ACTIVATED
ALLOWED_QUALITY = frozenset({'GOOD', 'ACCEPTABLE'})


class CorpusValidationError(ValueError):
    pass


def _canonical_bytes(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(',', ':'),
        default=str,
    ).encode('utf-8')


def _hash(value):
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def _artifact_rows(path):
    rows = []
    with Path(path).open('r', encoding='utf-8') as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise CorpusValidationError(
                    f'Invalid corpus JSON on line {line_number}.'
                ) from exc
            if not isinstance(row, dict):
                raise CorpusValidationError(
                    f'Corpus line {line_number} is not an object.'
                )
            rows.append(row)
    return rows


def _candidate_source(candidate):
    source_type = str(candidate.get('source_type') or '')
    if source_type == ReadingDistractorAssignment.Source.CODEX_OFFLINE_BOOTSTRAP:
        return ReadingDistractorAssignment.Source.CODEX_OFFLINE_BOOTSTRAP
    if source_type.startswith('same_deck') and candidate.get('source_card_id'):
        return ReadingDistractorAssignment.Source.SAME_DECK
    if source_type == ReadingDistractorAssignment.Source.CODEX_BACKFILL:
        return ReadingDistractorAssignment.Source.CODEX_BACKFILL
    return ReadingDistractorAssignment.Source.JMDICT


def _validate_candidate(*, candidate, reading, card, blacklist, seen, snapshot):
    normalized = normalize_reading(reading)
    if normalized in blacklist:
        return None, 'BLACKLIST_COLLISION'
    if normalized in seen:
        return None, 'NORMALIZED_DUPLICATE'
    accepted, reason, _metadata = validate_reading_distractor_diagnostic(
        reading,
        correct_reading=card.front_reading,
        seen=blacklist | seen,
    )
    if accepted is None:
        return None, f'VALIDATOR_{reason.upper()}'
    evidence_payload = candidate.get('jmdict_evidence') or {}
    evidence_id = evidence_payload.get('lexicon_reading_id')
    source_type = str(candidate.get('source_type') or '')
    source_card_id = candidate.get('source_card_id')
    reading_suffix = str(candidate.get('_reading_suffix') or '')
    if source_type.startswith('same_deck') and source_card_id:
        source_card_map = candidate.get('_source_card_map') or {}
        source_card = source_card_map.get(source_card_id)
        if source_card is None:
            source_card = Card.objects.select_related('deck').filter(
                pk=source_card_id
            ).first()
        if (
            source_card is None
            or source_card.pk == card.pk
            or source_card.deck_id != card.deck_id
            or not is_kanji_reading_eligible(source_card)
            or normalize_reading(source_card.front_reading) != normalized
        ):
            return None, 'UNVERIFIED_SAME_DECK_READING'
        seen.add(normalized)
        return {
            'reading': reading,
            'normalized_reading': normalized,
            'source': ReadingDistractorAssignment.Source.SAME_DECK,
            'source_card_id': source_card.pk,
            'evidence_lexicon_reading_id': None,
            'evidence_lexicon_entry_id': None,
            'evidence_written_form': source_card.front_content,
            'source_dictionary': '',
            'source_dictionary_version': '',
            'score': float(candidate.get('production_score') or 0),
            'difficulty_band': str(candidate.get('difficulty_band') or ''),
            'transformation_signature': str(
                candidate.get('transformation_signature') or ''
            ),
        }, ''
    evidence_map = candidate.get('_evidence_map') or {}
    evidence = evidence_map.get(evidence_id)
    if evidence is None:
        evidence = (
            LexiconReading.objects.select_related('entry__snapshot')
            .filter(pk=evidence_id)
            .first()
        )
    if (
        evidence is None
        or evidence.entry.snapshot_id != snapshot.pk
        or not evidence.entry.snapshot.is_active
        or not evidence.is_eligible_distractor
        or f'{normalize_reading(evidence.reading)}{reading_suffix}' != normalized
    ):
        return None, 'UNVERIFIED_LEXICAL_READING'
    evidence_written = str(
        candidate.get('source_written_form')
        or evidence_payload.get('written_form')
        or ''
    )
    if (
        not evidence_written
        or not reading_applies_to_written_form(evidence, evidence_written)
    ):
        return None, 'INVALID_LEXICAL_WRITTEN_EVIDENCE'
    if not is_valid_hiragana_reading(reading):
        return None, 'INVALID_HIRAGANA'
    seen.add(normalized)
    return {
        'reading': reading,
        'normalized_reading': normalized,
        'source': _candidate_source(candidate),
        'source_card_id': candidate.get('source_card_id'),
        'evidence_lexicon_reading_id': evidence.pk,
        'evidence_lexicon_entry_id': evidence.entry.entry_id,
        'evidence_written_form': evidence_written,
        'source_dictionary': snapshot.source_dictionary,
        'source_dictionary_version': snapshot.source_version,
        'score': float(candidate.get('production_score') or 0),
        'difficulty_band': str(candidate.get('difficulty_band') or ''),
        'transformation_signature': str(
            candidate.get('transformation_signature') or ''
        ),
    }, ''


def _validate_artifact_row(
    row,
    *,
    card,
    snapshot,
    target_info=None,
    same_deck_alternates=None,
    evidence_map=None,
    source_card_map=None,
):
    reasons = []
    if not row.get('target_verified'):
        reasons.append('TARGET_UNTRUSTED')
    if row.get('proposed_mode') != 'MCQ':
        reasons.append('NOT_MCQ')
    if row.get('triplet_quality_class') not in ALLOWED_QUALITY:
        reasons.append('QUALITY_NOT_AUTHORIZED')
    if int(row.get('deck_id') or 0) != card.deck_id:
        reasons.append('DECK_CHANGED')
    if normalize_written(row.get('written')) != normalize_written(card.front_content):
        reasons.append('WRITTEN_CHANGED')
    if (
        normalize_reading(row.get('current_card_reading'))
        != normalize_reading(card.front_reading)
        or normalize_reading(row.get('correct_answer'))
        != normalize_reading(card.front_reading)
    ):
        reasons.append('CARD_READING_CHANGED')

    correct = normalize_reading(card.front_reading)
    if target_info is None:
        resolution = resolve_card_reading_target(
            card,
            snapshot=snapshot,
            validation_version=READING_IMPLEMENTED_VERSION,
        )
        valid_readings = set(resolution.valid_readings)
        correct_matches = list(resolution.correct_matches)
        target_error = resolution.error
        reading_suffix = resolution.reading_suffix
    else:
        valid_readings = set(target_info['valid_readings'])
        correct_matches = [
            type('BulkCorrectEvidence', (), {
                'reading': evidence,
            })
            for evidence in target_info['correct_evidence']
        ]
        target_error = '' if correct_matches else 'source_reading_not_in_jmdict'
        reading_suffix = target_info.get('reading_suffix', '')
    if target_error or correct not in valid_readings:
        reasons.append('TARGET_REVALIDATION_FAILED')
    artifact_valid_readings = {
        normalize_reading(value) for value in row.get('all_valid_readings', [])
    }
    if artifact_valid_readings != valid_readings:
        reasons.append('VALID_READING_SET_CHANGED')

    if same_deck_alternates is None:
        same_deck_alternates = {
            normalize_reading(value)
            for value in Card.objects.filter(
                deck_id=card.deck_id,
                front_content=card.front_content,
            ).exclude(pk=card.pk).values_list('front_reading', flat=True)
            if normalize_reading(value)
        }
    blacklist = valid_readings | same_deck_alternates
    artifact_blacklist = {
        normalize_reading(value)
        for value in row.get('alternate_valid_blacklist', [])
    }
    if not ((valid_readings - {correct}) | same_deck_alternates) <= artifact_blacklist:
        reasons.append('BLACKLIST_INCOMPLETE')

    selected = list(row.get('selected_distractors') or [])
    if len(selected) != 3:
        reasons.append('DISTRACTOR_COUNT')
    candidate_by_reading = {
        normalize_reading(candidate.get('normalized_reading') or candidate.get('reading')):
        candidate
        for candidate in (row.get('safe_candidate_pool') or [])
        if isinstance(candidate, dict)
    }
    manifest_distractors = []
    seen = set()
    for value in selected:
        normalized = normalize_reading(value)
        candidate = candidate_by_reading.get(normalized)
        if candidate is None:
            reasons.append('MISSING_CANDIDATE_PROVENANCE')
            continue
        candidate_with_evidence = {
            **candidate,
            '_evidence_map': evidence_map or {},
            '_source_card_map': source_card_map or {},
            '_reading_suffix': reading_suffix,
        }
        validated, reason = _validate_candidate(
            candidate=candidate_with_evidence,
            reading=value,
            card=card,
            blacklist=blacklist,
            seen=seen,
            snapshot=snapshot,
        )
        if validated is None:
            reasons.append(reason)
        else:
            manifest_distractors.append(validated)

    choices = {correct, *(item['normalized_reading'] for item in manifest_distractors)}
    if choices & valid_readings != {correct}:
        reasons.append('MULTIPLE_CORRECT')
    if len(choices) != 4:
        reasons.append('NORMALIZED_CHOICE_COUNT')
    correct_evidence = min(
        correct_matches,
        key=lambda item: (item.reading.priority_score, item.reading.pk),
    ) if correct_matches else None
    if correct_evidence is None:
        reasons.append('CORRECT_EVIDENCE_MISSING')

    return sorted(set(reasons)), {
        'card_id': card.pk,
        'deck_id': card.deck_id,
        'written': card.front_content,
        'correct_reading': card.front_reading,
        'all_valid_readings': sorted(valid_readings),
        'alternate_valid_blacklist': sorted(artifact_blacklist),
        'selected_distractors': selected,
        'quality_class': row.get('triplet_quality_class'),
        'artifact_versions': dict(row.get('versions') or {}),
        'requested_version': READING_IMPLEMENTED_VERSION,
        'expected_fingerprint': reading_pool_fingerprint(
            card,
            snapshot,
            validation_version=READING_IMPLEMENTED_VERSION,
        ),
        'correct_lexicon_reading_id': (
            correct_evidence.reading.pk if correct_evidence else None
        ),
        'distractors': manifest_distractors,
    }


def _common_suffix_candidates(written, reading):
    length = 0
    for written_character, reading_character in zip(
        reversed(written), reversed(reading)
    ):
        if (
            written_character != reading_character
            or not HIRAGANA_RE.fullmatch(written_character)
        ):
            break
        length += 1
    return [
        (written[:-size], reading[-size:])
        for size in range(length, 0, -1)
        if contains_kanji(written[:-size])
    ]


def _bulk_target_info(cards, snapshot):
    lookup_forms = set()
    suffixes = {}
    for card in cards:
        written = normalize_written(card.front_content)
        correct = normalize_reading(card.front_reading)
        candidates = _common_suffix_candidates(written, correct)
        suffixes[card.pk] = candidates
        lookup_forms.add(written)
        lookup_forms.update(lemma for lemma, _suffix in candidates)
    from api.models import LexiconWrittenForm

    written_rows = list(
        LexiconWrittenForm.objects.filter(
            entry__snapshot_id=snapshot.pk,
            normalized_written_form__in=lookup_forms,
        ).values('id', 'entry_id', 'written_form', 'normalized_written_form')
    )
    written_by_form = {}
    entry_ids = set()
    for row in written_rows:
        written_by_form.setdefault(row['normalized_written_form'], []).append(row)
        entry_ids.add(row['entry_id'])
    reading_rows = list(
        LexiconReading.objects.filter(entry_id__in=entry_ids)
        .select_related('entry__snapshot')
    )
    readings_by_entry = {}
    for row in reading_rows:
        readings_by_entry.setdefault(row.entry_id, []).append(row)

    def confirmations(form, suffix=''):
        values = []
        for written_row in written_by_form.get(normalize_written(form), []):
            for reading in readings_by_entry.get(written_row['entry_id'], []):
                if (
                    reading_applies_to_written_form(
                        reading, written_row['written_form']
                    )
                    and is_valid_hiragana_reading(reading.reading)
                ):
                    values.append((
                        reading,
                        f'{normalize_reading(reading.reading)}{suffix}',
                    ))
        return values

    result = {}
    for card in cards:
        written = normalize_written(card.front_content)
        correct = normalize_reading(card.front_reading)
        selected = confirmations(written)
        selected_suffix = ''
        if not any(value == correct for _reading, value in selected):
            for lemma, suffix in suffixes[card.pk]:
                candidate = confirmations(lemma, suffix)
                if any(value == correct for _reading, value in candidate):
                    selected = candidate
                    selected_suffix = suffix
                    break
        result[card.pk] = {
            'valid_readings': sorted({value for _reading, value in selected}),
            'correct_evidence': [
                reading for reading, value in selected if value == correct
            ],
            'reading_suffix': selected_suffix,
        }
    return result


def build_import_manifest(path, *, card_ids=None, fail_on_rejection=False):
    artifact_path = Path(path)
    artifact_sha = hashlib.sha256(artifact_path.read_bytes()).hexdigest()
    requested_ids = set(int(value) for value in card_ids) if card_ids else None
    artifact_rows = [
        row for row in _artifact_rows(artifact_path)
        if requested_ids is None or int(row.get('card_id') or 0) in requested_ids
    ]
    scoped_rows = [
        row for row in artifact_rows
        if row.get('target_verified')
        and row.get('proposed_mode') == 'MCQ'
        and row.get('triplet_quality_class') in ALLOWED_QUALITY
    ]
    ids = [int(row.get('card_id') or 0) for row in scoped_rows]
    cards = {
        card.pk: card
        for card in Card.objects.filter(pk__in=ids).select_related('deck')
    }
    snapshot = active_jmdict_snapshot()
    if snapshot is None:
        raise CorpusValidationError('Active JMdict snapshot is unavailable.')
    target_info = _bulk_target_info(list(cards.values()), snapshot)
    evidence_ids = {
        candidate.get('jmdict_evidence', {}).get('lexicon_reading_id')
        for row in scoped_rows
        for candidate in (row.get('safe_candidate_pool') or [])
        if isinstance(candidate, dict) and candidate.get('jmdict_evidence')
    }
    evidence_map = {
        row.pk: row
        for row in LexiconReading.objects.filter(pk__in=evidence_ids)
        .select_related('entry__snapshot')
    }
    source_card_ids = {
        candidate.get('source_card_id')
        for row in scoped_rows
        for candidate in (row.get('safe_candidate_pool') or [])
        if isinstance(candidate, dict) and candidate.get('source_card_id')
    }
    source_card_map = {
        row.pk: row
        for row in Card.objects.filter(pk__in=source_card_ids).select_related('deck')
    }
    deck_ids = {card.deck_id for card in cards.values()}
    same_written_groups = {}
    for related_card in Card.objects.filter(deck_id__in=deck_ids).only(
        'id', 'deck_id', 'front_content', 'front_reading'
    ):
        same_written_groups.setdefault(
            (
                related_card.deck_id,
                normalize_written(related_card.front_content),
            ),
            [],
        ).append(related_card)
    accepted = []
    rejected = []
    for row in scoped_rows:
        card_id = int(row.get('card_id') or 0)
        card = cards.get(card_id)
        if card is None:
            rejected.append({'card_id': card_id, 'reasons': ['CARD_MISSING']})
            continue
        reasons, manifest_row = _validate_artifact_row(
            row,
            card=card,
            snapshot=snapshot,
            target_info=target_info.get(card_id),
            same_deck_alternates={
                normalize_reading(related.front_reading)
                for related in same_written_groups.get(
                    (card.deck_id, normalize_written(card.front_content)),
                    [],
                )
                if related.pk != card.pk and normalize_reading(
                    related.front_reading
                )
            },
            evidence_map=evidence_map,
            source_card_map=source_card_map,
        )
        if reasons:
            rejected.append({'card_id': card_id, 'reasons': reasons})
        else:
            accepted.append(manifest_row)
    accepted.sort(key=lambda row: row['card_id'])
    rejected.sort(key=lambda row: row['card_id'])
    payload = {
        'schema_version': 1,
        'pipeline': KANJI_TO_HIRAGANA,
        'requested_version': READING_IMPLEMENTED_VERSION,
        'artifact_path': str(artifact_path.resolve()),
        'artifact_sha256': artifact_sha,
        'dictionary_version': snapshot.source_version,
        'rows': accepted,
        'rejected': rejected,
        'summary': {
            'artifact_rows': len(artifact_rows),
            'MCQ_candidates': len(scoped_rows),
            'scope_skipped': len(artifact_rows) - len(scoped_rows),
            'accepted': len(accepted),
            'rejected': len(rejected),
            'GOOD': sum(row['quality_class'] == 'GOOD' for row in accepted),
            'ACCEPTABLE': sum(
                row['quality_class'] == 'ACCEPTABLE' for row in accepted
            ),
        },
    }
    payload['sha256'] = _hash({
        key: value for key, value in payload.items() if key != 'sha256'
    })
    if fail_on_rejection and rejected:
        raise CorpusValidationError(
            f'Corpus revalidation rejected {len(rejected)} row(s).'
        )
    return payload


POOL_FIELDS = (
    'id', 'card_id', 'correct_lexicon_reading_id',
    'correct_answer_fingerprint', 'valid_readings',
    'source_dictionary_version', 'validation_version', 'status',
    'last_error', 'completed_at', 'created_at', 'updated_at',
)
ASSIGNMENT_FIELDS = (
    'id', 'distractor_set_id', 'source_flashcard_id', 'position', 'source',
    'cache_id', 'source_card_id', 'evidence_lexicon_reading_id',
    'distractor_reading', 'normalized_reading', 'normalized_reading_hash',
    'evidence_lexicon_entry_id', 'evidence_written_form',
    'source_dictionary', 'source_dictionary_version', 'score',
    'difficulty_band', 'transformation_signature', 'validation_status',
    'validation_rule_version', 'source_fingerprint', 'validation_version',
    'usage_count', 'created_at', 'updated_at',
)
JOB_FIELDS = (
    'id', 'card_id', 'pipeline', 'algorithm_version', 'fingerprint',
    'status', 'attempt_count', 'reason_code', 'error_message',
    'requeue_requested', 'created_at', 'updated_at', 'started_at',
    'completed_at',
)


def snapshot_activation_state(card_ids):
    card_ids = sorted(set(int(value) for value in card_ids))
    pools = list(
        ReadingDistractorSet.objects.filter(card_id__in=card_ids)
        .order_by('card_id').values(*POOL_FIELDS)
    )
    pool_ids = [row['id'] for row in pools]
    return {
        'schema_version': 1,
        'pipeline': KANJI_TO_HIRAGANA,
        'card_ids': card_ids,
        'pools': pools,
        'assignments': list(
            ReadingDistractorAssignment.objects.filter(
                distractor_set_id__in=pool_ids,
            ).order_by('distractor_set_id', 'position', 'id').values(
                *ASSIGNMENT_FIELDS
            )
        ),
        'jobs': list(
            DistractorGenerationJob.objects.filter(
                card_id__in=card_ids,
                pipeline=KANJI_TO_HIRAGANA,
            ).order_by('card_id', 'algorithm_version', 'id').values(*JOB_FIELDS)
        ),
    }


def _manifest_hash_is_valid(manifest):
    expected = _hash({
        key: value for key, value in manifest.items() if key != 'sha256'
    })
    return manifest.get('sha256') == expected


def subset_manifest(manifest, card_ids):
    if not _manifest_hash_is_valid(manifest):
        raise CorpusValidationError('Manifest SHA-256 mismatch.')
    selected_ids = set(int(value) for value in card_ids)
    subset = {
        **manifest,
        'rows': [
            row for row in manifest['rows'] if row['card_id'] in selected_ids
        ],
        'rejected': [],
    }
    subset['summary'] = {
        **manifest['summary'],
        'artifact_rows': len(subset['rows']),
        'accepted': len(subset['rows']),
        'rejected': 0,
        'GOOD': sum(row['quality_class'] == 'GOOD' for row in subset['rows']),
        'ACCEPTABLE': sum(
            row['quality_class'] == 'ACCEPTABLE' for row in subset['rows']
        ),
    }
    subset['sha256'] = _hash({
        key: value for key, value in subset.items() if key != 'sha256'
    })
    if {row['card_id'] for row in subset['rows']} != selected_ids:
        missing = sorted(selected_ids - {row['card_id'] for row in subset['rows']})
        raise CorpusValidationError(f'Card is absent from manifest: {missing[0]}')
    return subset


def _activated_row_matches(manifest_row):
    pool = ReadingDistractorSet.objects.filter(
        card_id=manifest_row['card_id'],
        status=ReadingDistractorSet.Status.COMPLETED,
        validation_version=READING_IMPLEMENTED_VERSION,
        correct_answer_fingerprint=manifest_row['expected_fingerprint'],
    ).first()
    if pool is None:
        return False
    rows = list(
        pool.assignments.filter(
            validation_status=ReadingDistractorAssignment.ValidationStatus.ACCEPTED,
        ).order_by('position', 'id')
    )
    if [normalize_reading(row.distractor_reading) for row in rows] != [
        normalize_reading(value)
        for value in manifest_row['selected_distractors']
    ]:
        return False
    return DistractorGenerationJob.objects.filter(
        card_id=manifest_row['card_id'],
        pipeline=KANJI_TO_HIRAGANA,
        algorithm_version=READING_IMPLEMENTED_VERSION,
        status=DistractorGenerationJob.Status.SUCCEEDED,
        reason_code=ACTIVATION_REASON,
        fingerprint=manifest_row['expected_fingerprint'],
    ).exists()


def apply_manifest(manifest):
    if not _manifest_hash_is_valid(manifest):
        raise CorpusValidationError('Manifest SHA-256 mismatch.')
    report = {'created_or_updated': 0, 'unchanged': 0, 'card_ids': []}
    for manifest_row in manifest['rows']:
        card_id = manifest_row['card_id']
        report['card_ids'].append(card_id)
        if _activated_row_matches(manifest_row):
            report['unchanged'] += 1
            continue
        with transaction.atomic():
            card = Card.objects.select_for_update().select_related('deck').get(
                pk=card_id
            )
            snapshot = active_jmdict_snapshot()
            reasons, refreshed = _validate_artifact_row(
                {
                    'deck_id': manifest_row['deck_id'],
                    'written': manifest_row['written'],
                    'current_card_reading': manifest_row['correct_reading'],
                    'correct_answer': manifest_row['correct_reading'],
                    'target_verified': True,
                    'proposed_mode': 'MCQ',
                    'triplet_quality_class': manifest_row['quality_class'],
                    'all_valid_readings': manifest_row['all_valid_readings'],
                    'alternate_valid_blacklist': (
                        manifest_row['alternate_valid_blacklist']
                    ),
                    'selected_distractors': (
                        manifest_row['selected_distractors']
                    ),
                    'safe_candidate_pool': [
                        {
                            'reading': row['reading'],
                            'normalized_reading': row['normalized_reading'],
                            'source_type': row['source'],
                            'source_card_id': row['source_card_id'],
                            'source_written_form': row['evidence_written_form'],
                            'jmdict_evidence': {
                                'lexicon_reading_id': (
                                    row['evidence_lexicon_reading_id']
                                ),
                            },
                            'production_score': row['score'],
                            'difficulty_band': row['difficulty_band'],
                            'transformation_signature': (
                                row['transformation_signature']
                            ),
                        }
                        for row in manifest_row['distractors']
                    ],
                },
                card=card,
                snapshot=snapshot,
            )
            if reasons:
                raise CorpusValidationError(
                    f'Card {card_id} failed locked-manifest revalidation: {reasons}'
                )
            pool, _created = ReadingDistractorSet.objects.select_for_update().get_or_create(
                card=card
            )
            pool.correct_lexicon_reading_id = refreshed['correct_lexicon_reading_id']
            pool.correct_answer_fingerprint = refreshed['expected_fingerprint']
            pool.valid_readings = refreshed['all_valid_readings']
            pool.source_dictionary_version = snapshot.source_version
            pool.validation_version = READING_IMPLEMENTED_VERSION
            pool.status = ReadingDistractorSet.Status.COMPLETED
            pool.last_error = ''
            pool.completed_at = timezone.now()
            pool.save()
            pool.assignments.all().delete()
            ReadingDistractorAssignment.objects.bulk_create([
                ReadingDistractorAssignment(
                    distractor_set=pool,
                    source_flashcard=card,
                    position=position,
                    source=row['source'],
                    source_card_id=row['source_card_id'],
                    evidence_lexicon_reading_id=row['evidence_lexicon_reading_id'],
                    distractor_reading=row['reading'],
                    normalized_reading=row['normalized_reading'],
                    normalized_reading_hash=normalized_reading_hash(
                        row['normalized_reading']
                    ),
                    evidence_lexicon_entry_id=row['evidence_lexicon_entry_id'],
                    evidence_written_form=row['evidence_written_form'],
                    source_dictionary=row['source_dictionary'],
                    source_dictionary_version=row['source_dictionary_version'],
                    score=row['score'],
                    difficulty_band=row['difficulty_band'],
                    transformation_signature=row['transformation_signature'],
                    validation_status=(
                        ReadingDistractorAssignment.ValidationStatus.ACCEPTED
                    ),
                    validation_rule_version=READING_IMPLEMENTED_VERSION,
                    source_fingerprint=reading_fingerprint(row['reading']),
                    validation_version=READING_IMPLEMENTED_VERSION,
                )
                for position, row in enumerate(refreshed['distractors'])
            ])
            job, _job_created = DistractorGenerationJob.objects.select_for_update().get_or_create(
                card=card,
                pipeline=KANJI_TO_HIRAGANA,
                algorithm_version=READING_IMPLEMENTED_VERSION,
                defaults={'fingerprint': refreshed['expected_fingerprint']},
            )
            job.fingerprint = refreshed['expected_fingerprint']
            job.status = DistractorGenerationJob.Status.SUCCEEDED
            job.reason_code = ACTIVATION_REASON
            job.error_message = ''
            job.requeue_requested = False
            job.completed_at = timezone.now()
            job.save()
        report['created_or_updated'] += 1
    clear_persisted_activation_cache(report['card_ids'])
    return report


def audit_activated_manifest(manifest):
    violations = []
    for row in manifest['rows']:
        card = Card.objects.select_related('deck').get(pk=row['card_id'])
        pool = ReadingDistractorSet.objects.filter(card=card).first()
        assignments = list(
            pool.assignments.filter(
                validation_status=ReadingDistractorAssignment.ValidationStatus.ACCEPTED,
            ).order_by('position', 'id')
        ) if pool else []
        choices = {
            normalize_reading(card.front_reading),
            *(normalize_reading(item.distractor_reading) for item in assignments),
        }
        valid = {normalize_reading(value) for value in row['all_valid_readings']}
        card_violations = []
        if resolve_required_version(card, KANJI_TO_HIRAGANA) != READING_IMPLEMENTED_VERSION:
            card_violations.append('ROUTING')
        if pool is None or len(assignments) != 3:
            card_violations.append('ASSIGNMENTS')
        if choices & valid != {normalize_reading(card.front_reading)}:
            card_violations.append('MULTIPLE_CORRECT')
        if pool and pool.correct_answer_fingerprint != row['expected_fingerprint']:
            card_violations.append('FINGERPRINT')
        if card_violations:
            violations.append({
                'card_id': card.pk,
                'violations': card_violations,
            })
    return {
        'audited': len(manifest['rows']),
        'hard_violations': len(violations),
        'violations': violations,
    }


def rollback_activation(snapshot):
    card_ids = list(snapshot['card_ids'])
    pool_by_card = {row['card_id']: row for row in snapshot['pools']}
    assignments_by_pool = {}
    for row in snapshot['assignments']:
        assignments_by_pool.setdefault(row['distractor_set_id'], []).append(row)
    jobs_by_card = {}
    for row in snapshot['jobs']:
        jobs_by_card.setdefault(row['card_id'], []).append(row)
    for card_id in card_ids:
        with transaction.atomic():
            current = ReadingDistractorSet.objects.filter(card_id=card_id).first()
            original = pool_by_card.get(card_id)
            if original is None:
                if current is not None:
                    current.delete()
            else:
                values = {
                    key: value for key, value in original.items()
                    if key not in {'id', 'card_id'}
                }
                pool, _created = ReadingDistractorSet.objects.update_or_create(
                    id=original['id'],
                    defaults={'card_id': card_id, **values},
                )
                pool.assignments.all().delete()
                ReadingDistractorAssignment.objects.bulk_create([
                    ReadingDistractorAssignment(**row)
                    for row in assignments_by_pool.get(original['id'], [])
                ])
            DistractorGenerationJob.objects.filter(
                card_id=card_id,
                pipeline=KANJI_TO_HIRAGANA,
            ).delete()
            DistractorGenerationJob.objects.bulk_create([
                DistractorGenerationJob(**row)
                for row in jobs_by_card.get(card_id, [])
            ])
    clear_persisted_activation_cache(card_ids)
    return {'rolled_back': len(card_ids), 'card_ids': card_ids}
