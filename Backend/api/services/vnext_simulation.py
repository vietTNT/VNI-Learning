"""Read-only VNext distractor simulations for production-canary planning."""

from collections import Counter

from api.models import (
    Card,
    HiraganaKanjiDistractorCandidate,
    HiraganaKanjiDistractorSet,
    ReadingDistractorAssignment,
    ReadingDistractorSet,
)
from api.services.hiragana_kanji_distractors import (
    BLOCKED_DISPLAY_USAGE_LABELS,
    IMPLEMENTED_RANKER_VERSION as H2K_RANKER_VERSION,
    IMPLEMENTED_VALIDATION_VERSION as H2K_VALIDATION_VERSION,
    is_display_safe_written_form,
    precompute_card as precompute_h2k,
)
from api.services.lexicon import is_kanji_reading_eligible, normalize_reading
from api.services.reading_distractors import (
    READING_IMPLEMENTED_VERSION,
    precompute_card as precompute_k2h,
    resolve_card_reading_target,
)


LEGACY_K2H_SAFE_ERRORS = frozenset({
    'pronunciation_variant_ambiguous',
    'insufficient_disambiguation_evidence',
    'source_reading_not_in_jmdict',
})


def _eligible_cards(*, card_ids=None, limit=None):
    queryset = Card.objects.select_related('deck').order_by('id')
    if card_ids:
        queryset = queryset.filter(pk__in=sorted(set(card_ids)))
    cards = [card for card in queryset if is_kanji_reading_eligible(card)]
    return cards[:limit] if limit else cards


def simulate_k2h_vnext(*, card_ids=None, limit=None):
    cards = _eligible_cards(card_ids=card_ids, limit=limit)
    legacy = {
        row.card_id: row
        for row in ReadingDistractorSet.objects.filter(
            card_id__in=[card.pk for card in cards],
        ).prefetch_related('assignments')
    }
    report = Counter(
        eligible=len(cards), mcq=0, typing=0, safe_written=0,
        double_correct=0, alternate_valid_collision=0,
        correct_outside_card=0, external_target_promotion=0,
        ai_required=0, ai_successful_candidate_expansion=0,
        ai_still_fallback=0,
    )
    legacy_safe = Counter()
    transitions = Counter()
    card_details = []
    for card in cards:
        previous = legacy.get(card.pk)
        if previous and previous.last_error in LEGACY_K2H_SAFE_ERRORS:
            legacy_safe[previous.last_error] += 1
        resolution = resolve_card_reading_target(
            card,
            validation_version=READING_IMPLEMENTED_VERSION,
        )
        result = None
        values = []
        if previous and previous.validation_version == '8':
            if previous.status == ReadingDistractorSet.Status.COMPLETED:
                mode = 'mcq'
                values = [
                    row.distractor_reading
                    for row in previous.assignments.all()
                    if row.validation_status
                    == ReadingDistractorAssignment.ValidationStatus.ACCEPTED
                ]
            elif previous.last_error == 'insufficient_verified_distractors':
                mode = 'typing'
            elif previous.last_error == 'source_reading_not_in_jmdict':
                mode = 'safe_written'
            else:
                result = precompute_k2h(
                    card, force=True, dry_run=True, allow_ai=False,
                    validation_version=READING_IMPLEMENTED_VERSION,
                )
                mode = (
                    'safe_written' if resolution.error else
                    'mcq' if result.ready else 'typing'
                )
                values = list(result.candidate_values or ())
        else:
            result = precompute_k2h(
                card, force=True, dry_run=True, allow_ai=False,
                validation_version=READING_IMPLEMENTED_VERSION,
            )
            mode = (
                'safe_written' if resolution.error else
                'mcq' if result.ready else 'typing'
            )
            values = list(result.candidate_values or ())
        if mode == 'typing':
            report['ai_required'] += 1
            report['ai_still_fallback'] += 1
        report[mode] += 1
        if previous and previous.last_error in LEGACY_K2H_SAFE_ERRORS:
            transitions[f"{previous.last_error}->{mode}"] += 1

        valid = {normalize_reading(value) for value in resolution.valid_readings}
        final = [normalize_reading(card.front_reading)] + [
            normalize_reading(value) for value in values
        ]
        valid_intersection = set(final) & valid
        if mode == 'mcq' and valid_intersection != {normalize_reading(card.front_reading)}:
            report['double_correct'] += 1
        if set(final[1:]) & (valid - {normalize_reading(card.front_reading)}):
            report['alternate_valid_collision'] += 1
        if normalize_reading(card.front_reading) not in valid and not resolution.error:
            report['correct_outside_card'] += 1
        if card.pk in {917, 918}:
            card_details.append({
                'card_id': card.pk,
                'front': card.front_content,
                'reading': card.front_reading,
                'valid_readings': sorted(valid),
                'predicted_mode': mode,
                'candidate_values': values,
                'error': result.error if result is not None else (
                    previous.last_error if previous is not None else ''
                ),
            })
    return {
        'pipeline': 'kanji_to_hiragana',
        'algorithm_version': READING_IMPLEMENTED_VERSION,
        'ai_simulation': 'disabled_replay_none',
        'report': dict(report),
        'legacy_safe_written_by_reason': dict(legacy_safe),
        'legacy_to_vnext_transitions': dict(transitions),
        'card_details': card_details,
    }


def simulate_h2k_vnext(*, card_ids=None, limit=None):
    cards = _eligible_cards(card_ids=card_ids, limit=limit)
    legacy = {
        row.card_id: row
        for row in HiraganaKanjiDistractorSet.objects.filter(
            card_id__in=[card.pk for card in cards],
        ).prefetch_related('candidates__lexicon_written_form')
    }
    report = Counter(
        eligible=len(cards), ready=0, typing_fallback=0,
        ai_required=0, ai_rescued=0, ai_still_fallback=0,
        distinct_lexeme_violations=0, orthography_violations=0,
        quality_floor_violations=0, correct_outside_card=0,
        legacy_ready_reused=0, legacy_fallback_reused=0,
    )
    card_details = []
    for card in cards:
        previous = legacy.get(card.pk)
        result = None
        values = []
        lexemes = []
        quality_passes = []
        orthography_safe = []
        if previous and previous.validation_version == '5':
            rows = [
                row for row in previous.candidates.all()
                if row.validation_status
                == HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED
                and row.validation_version == '5'
                and row.lexicon_written_form_id is not None
            ]
            lexemes = [row.lexicon_written_form.entry_id for row in rows]
            values = [row.display_text for row in rows]
            quality_passes = [
                bool((row.rank_features or {}).get('quality_floor_pass'))
                for row in rows
            ]
            orthography_safe = [
                is_display_safe_written_form(row.lexicon_written_form)
                for row in rows
            ]
            mode = (
                'ready'
                if previous.status == HiraganaKanjiDistractorSet.Status.COMPLETED
                and len(set(lexemes)) >= 3
                else 'typing_fallback'
            )
            report[
                'legacy_ready_reused'
                if mode == 'ready'
                else 'legacy_fallback_reused'
            ] += 1
        else:
            result = precompute_h2k(
                card, force=True, dry_run=True, allow_ai=False,
                validation_version=H2K_VALIDATION_VERSION,
                ranker_version=H2K_RANKER_VERSION,
            )
            mode = 'ready' if result.ready else 'typing_fallback'
            values = list(result.candidate_values or ())
            lexemes = list(result.candidate_lexeme_ids or ())
            quality_passes = list(result.candidate_quality_passes or ())
        report[mode] += 1
        if mode != 'ready':
            report['ai_required'] += 1
            report['ai_still_fallback'] += 1
        if mode == 'ready':
            if len(set(lexemes)) < 3:
                report['distinct_lexeme_violations'] += 1
            if orthography_safe:
                report['orthography_violations'] += sum(
                    not safe for safe in orthography_safe
                )
            else:
                report['orthography_violations'] += sum(not value for value in values)
            report['quality_floor_violations'] += sum(
                not passed for passed in quality_passes
            )
        if card.pk in {917, 918}:
            card_details.append({
                'card_id': card.pk,
                'prompt': card.front_reading,
                'correct_written': card.front_content,
                'predicted_mode': mode,
                'candidate_values': values,
                'candidate_lexeme_ids': lexemes,
                'error': result.error if result is not None else (
                    previous.last_error if previous is not None else ''
                ),
            })
    return {
        'pipeline': 'hiragana_to_kanji',
        'algorithm_version': f'{H2K_RANKER_VERSION}:{H2K_VALIDATION_VERSION}',
        'ai_simulation': 'disabled_replay_none',
        'report': dict(report),
        'blocked_orthography_labels': sorted(BLOCKED_DISPLAY_USAGE_LABELS),
        'card_details': card_details,
    }
