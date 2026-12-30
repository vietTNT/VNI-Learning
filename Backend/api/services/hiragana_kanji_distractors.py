import hashlib
import random
import re
import unicodedata
import uuid
from dataclasses import dataclass, field, replace
from functools import lru_cache

from django.conf import settings
from django.db import transaction
from django.db.models import F, Prefetch
from django.utils import timezone

from api.models import (
    Card,
    HiraganaKanjiDistractorCandidate,
    HiraganaKanjiDistractorSet,
    LearnQuestion,
    LexiconEntry,
    LexiconReading,
    LexiconSense,
    LexiconWrittenForm,
)
from api.services.lexicon import (
    _levenshtein,
    active_jmdict_snapshot,
    contains_kanji,
    contains_katakana,
    confirmed_readings_for_written_form,
    is_kanji_reading_eligible,
    normalize_reading,
    normalize_written,
    reading_applies_to_written_form,
    split_morae,
)
from api.services.reading_distractors import (
    cleanup_ineligible_reading_precompute,
    is_japanese_deck,
)
from api.services.hiragana_rules import HIRAGANA_RULE_VERSION
from api.services.jlpt_ranking import candidate_jlpt_level, level_rank_adjustment


DEFAULT_PRODUCTION_VALIDATION_VERSION = '5'
DEFAULT_PRODUCTION_RANKER_VERSION = '5'
IMPLEMENTED_VALIDATION_VERSION = '6'
IMPLEMENTED_RANKER_VERSION = '6'
# Backwards-compatible names represent the authorized production default.
VALIDATION_VERSION = DEFAULT_PRODUCTION_VALIDATION_VERSION
RANKER_VERSION = DEFAULT_PRODUCTION_RANKER_VERSION
CARD_AUTHORITATIVE_TARGET_POLICY_VERSION = '1'
ALGORITHM_VERSION = f'{RANKER_VERSION}:{VALIDATION_VERSION}'
VNEXT_ALGORITHM_VERSION = (
    f'{IMPLEMENTED_RANKER_VERSION}:{IMPLEMENTED_VALIDATION_VERSION}'
)
BLOCKED_DISPLAY_USAGE_LABELS = frozenset({'rK', 'sK', 'io', 'iK', 'oK'})
BLOCKED_ORTHOGRAPHY_REASON = 'blocked_orthography_usage_label'
DEFAULT_POOL_TARGET = 10
MINIMUM_POOL_SIZE = 3
INSUFFICIENT_DISTINCT_LEXEMES_ERROR = 'insufficient_distinct_candidate_lexemes'
MAX_LEXICON_SCAN = 5000
MAX_UNSTRUCTURED_SCAN = 500
MAX_STRUCTURE_ONLY_MORA_DISTANCE = 3
SENTENCE_PUNCTUATION = re.compile(r'[。！？!?]')

RANK_WEIGHTS = {
    'phonological_similarity': 120.0,
    'mora_edit_distance': 48.0,
    'reading_length': 18.0,
    'same_deck': 8.0,
    'same_okurigana': 20.0,
    'same_script_pattern': 16.0,
    'same_kanji_count': 12.0,
    'homophone': 20.0,
    'same_pos': 18.0,
    'surface_length': 6.0,
    'priority': 4.0,
}


@dataclass(frozen=True)
class TargetEvidence:
    entry: LexiconEntry
    reading: LexiconReading
    sense: LexiconSense | None
    target_orthography: str
    accepted_orthographies: tuple[str, ...]
    all_reading_orthographies: tuple[str, ...]
    ambiguity_mode: str
    hint: str
    context: str


@dataclass(frozen=True)
class CandidateEvidence:
    written_form: LexiconWrittenForm
    source_type: str
    source_card_id: int | None
    candidate_group: str
    score: float
    features: dict


@dataclass
class PrecomputeResult:
    card_id: int
    ready: bool
    status: str
    ambiguity_mode: str = HiraganaKanjiDistractorSet.AmbiguityMode.UNUSABLE
    candidate_count: int = 0
    source_counts: dict = field(default_factory=dict)
    rejected_reasons: dict = field(default_factory=dict)
    error: str = ''
    sets_created: int = 0
    sets_updated: int = 0
    candidates_created: int = 0
    candidates_updated: int = 0
    candidates_staled: int = 0
    records_skipped: int = 0
    ai_attempt_count: int = 0
    ai_candidate_count: int = 0
    ai_accepted_count: int = 0
    candidate_values: tuple = ()
    candidate_lexeme_ids: tuple = ()
    candidate_quality_passes: tuple = ()


def normalized_written_hash(value):
    return hashlib.sha256(normalize_written(value).encode('utf-8')).hexdigest()


def candidate_lexeme_id(candidate):
    """Return the canonical JMdict entry FK for a candidate, or no identity."""
    written = getattr(candidate, 'lexicon_written_form', None)
    if written is None:
        written = getattr(candidate, 'written_form', None)
    return getattr(written, 'entry_id', None)


def distinct_candidate_lexeme_count(candidates):
    """Count evidence-backed candidate lexemes without spelling heuristics."""
    return len({
        lexeme_id
        for candidate in candidates
        if (lexeme_id := candidate_lexeme_id(candidate)) is not None
    })


def written_form_usage_labels(written_form):
    """Return normalized, case-sensitive JMdict written-form usage labels."""
    if written_form is None:
        return frozenset()
    labels = getattr(written_form, 'usage_labels', ()) or ()
    if isinstance(labels, str):
        labels = (labels,)
    return frozenset(
        normalized
        for label in labels
        if (normalized := str(label).strip())
    )


def blocked_display_usage_labels(written_form):
    """Return blocked learner-display tags attached to one written form."""
    return written_form_usage_labels(written_form) & BLOCKED_DISPLAY_USAGE_LABELS


def is_display_safe_written_form(written_form):
    """Whether a JMdict written form is suitable for learner-facing choices."""
    return bool(
        written_form is not None
        and not blocked_display_usage_labels(written_form)
    )


def prompt_fingerprint(
    card,
    snapshot,
    *,
    validation_version=None,
    ranker_version=None,
):
    validation_version = str(
        validation_version or DEFAULT_PRODUCTION_VALIDATION_VERSION
    )
    ranker_version = str(ranker_version or DEFAULT_PRODUCTION_RANKER_VERSION)
    components = [
        normalize_written(card.front_content),
        normalize_reading(card.front_reading),
        unicodedata.normalize('NFKC', str(card.back_content or '')).strip(),
        unicodedata.normalize('NFKC', str(card.example_sentence or '')).strip(),
        str(card.deck_id),
        str(getattr(card.deck, 'level', '') or ''),
        str(getattr(snapshot, 'source_version', '') or ''),
        validation_version,
        ranker_version,
    ]
    if (
        validation_version == IMPLEMENTED_VALIDATION_VERSION
        and ranker_version == IMPLEMENTED_RANKER_VERSION
    ):
        components.append(CARD_AUTHORITATIVE_TARGET_POLICY_VERSION)
    components.append(HIRAGANA_RULE_VERSION)
    payload = '\0'.join(components)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _is_kanji_character(character):
    codepoint = ord(character)
    return (
        0x3400 <= codepoint <= 0x4DBF
        or 0x4E00 <= codepoint <= 0x9FFF
        or 0xF900 <= codepoint <= 0xFAFF
        or 0x20000 <= codepoint <= 0x323AF
    )


def _script_marker(character):
    if _is_kanji_character(character):
        return 'K'
    codepoint = ord(character)
    if 0x3040 <= codepoint <= 0x309F:
        return 'H'
    if 0x30A0 <= codepoint <= 0x30FF:
        return 'T'
    return 'O'


def orthography_structure(value):
    """Describe Kanji/kana shape while preserving the verified spelling."""
    normalized = normalize_written(value)
    suffix_start = len(normalized)
    while suffix_start > 0 and _script_marker(normalized[suffix_start - 1]) == 'H':
        suffix_start -= 1
    okurigana = (
        normalized[suffix_start:]
        if suffix_start > 0
        and any(_is_kanji_character(character) for character in normalized[:suffix_start])
        else ''
    )
    return {
        'script_pattern': ''.join(
            _script_marker(character) for character in normalized
        ),
        'okurigana': okurigana,
        'kanji_count': sum(
            _is_kanji_character(character) for character in normalized
        ),
        'surface_length': len(normalized),
    }


def is_word_sized_orthography(value):
    normalized = normalize_written(value)
    return bool(
        normalized
        and len(normalized) <= 40
        and '\n' not in normalized
        and '\r' not in normalized
        and not SENTENCE_PUNCTUATION.search(normalized)
    )


def _sense_applies(sense, written, reading):
    written_key = normalize_written(written)
    reading_key = normalize_reading(reading)
    written_restrictions = {
        normalize_written(item) for item in (sense.restricted_written_forms or [])
    }
    reading_restrictions = {
        normalize_reading(item) for item in (sense.restricted_readings or [])
    }
    return (
        (not written_restrictions or written_key in written_restrictions)
        and (not reading_restrictions or reading_key in reading_restrictions)
    )


def _meaning_tokens(value):
    normalized = unicodedata.normalize('NFKC', str(value or '')).casefold()
    stopwords = {'a', 'an', 'and', 'of', 'one', 'or', 'the', 'to'}
    return {
        token
        for token in re.findall(r'\w+', normalized, flags=re.UNICODE)
        if len(token) >= 2 and token not in stopwords
    }


def _target_sense(entry, *, written, reading, hint):
    senses = [
        sense for sense in entry.senses.all()
        if _sense_applies(sense, written, reading)
    ]
    if len(senses) == 1:
        return senses[0]
    hint_tokens = _meaning_tokens(hint)
    if not hint_tokens:
        return None
    ranked = sorted(
        (
            (
                len(hint_tokens & _meaning_tokens(' '.join(sense.glosses or []))),
                sense,
            )
            for sense in senses
        ),
        key=lambda item: (-item[0], item[1].sense_index),
    )
    if ranked and ranked[0][0] > 0 and (
        len(ranked) == 1 or ranked[0][0] > ranked[1][0]
    ):
        return ranked[0][1]
    return None


def _entry_meaning_tokens(entry, *, preferred_sense=None):
    senses = [preferred_sense] if preferred_sense is not None else list(entry.senses.all())
    return {
        token
        for sense in senses
        for token in _meaning_tokens(' '.join(sense.glosses or []))
    }


def _candidate_overlaps_target_meaning(target, candidate_entry):
    target_tokens = _entry_meaning_tokens(
        target.entry,
        preferred_sense=target.sense,
    )
    if not target_tokens:
        return False
    return bool(target_tokens & _entry_meaning_tokens(candidate_entry))


def _orthographies_for_entry_reading(entry, reading):
    result = []
    for written in entry.written_forms.all():
        if (
            contains_kanji(written.written_form)
            and reading_applies_to_written_form(reading, written.written_form)
        ):
            result.append(written.written_form)
    return tuple(dict.fromkeys(result))


def _all_orthographies_for_reading(snapshot, reading_key):
    written_prefetch = Prefetch(
        'entry__written_forms',
        queryset=LexiconWrittenForm.objects.order_by('id'),
    )
    rows = (
        LexiconReading.objects.filter(
            entry__snapshot=snapshot,
            normalized_reading=reading_key,
            no_kanji_reading=False,
        )
        .select_related('entry')
        .prefetch_related(written_prefetch)
        .order_by('entry__entry_id', 'id')
    )
    values = []
    for row in rows:
        values.extend(_orthographies_for_entry_reading(row.entry, row))
    return tuple(dict.fromkeys(values))


def _safe_context(card):
    example = unicodedata.normalize(
        'NFKC',
        str(card.example_sentence or ''),
    ).strip()
    written = str(card.front_content or '').strip()
    if not example or not written or written not in example:
        return ''
    masked = example.replace(written, '（　）')
    return masked if written not in masked else ''


def resolve_target(card, *, snapshot=None):
    snapshot = snapshot or active_jmdict_snapshot()
    if not contains_kanji(card.front_content):
        return None, 'skipped_no_kanji'
    if (
        snapshot is None
        or not is_japanese_deck(card.deck)
        or not is_kanji_reading_eligible(card)
        or not is_word_sized_orthography(card.front_content)
    ):
        return None, 'ineligible_target'

    reading_key = normalize_reading(card.front_reading)
    confirmed = [
        item
        for item in confirmed_readings_for_written_form(
            card.front_content,
            snapshot=snapshot,
        )
        if normalize_reading(item.reading.reading) == reading_key
    ]
    entry_ids = {item.reading.entry_id for item in confirmed}
    if len(entry_ids) != 1:
        return None, 'unverified_or_multiple_target_lexemes'

    chosen = min(
        confirmed,
        key=lambda item: (item.reading.priority_score, item.reading.pk),
    )
    entry = (
        LexiconEntry.objects.prefetch_related('written_forms', 'senses')
        .get(pk=chosen.reading.entry_id)
    )
    accepted = _orthographies_for_entry_reading(entry, chosen.reading)
    if normalize_written(card.front_content) not in {
        normalize_written(item) for item in accepted
    }:
        return None, 'target_orthography_not_accepted'

    all_orthographies = _all_orthographies_for_reading(snapshot, reading_key)
    hint = unicodedata.normalize('NFKC', str(card.back_content or '')).strip()
    context = _safe_context(card)

    return TargetEvidence(
        entry=entry,
        reading=chosen.reading,
        sense=_target_sense(
            entry,
            written=card.front_content,
            reading=card.front_reading,
            hint=hint,
        ),
        target_orthography=card.front_content,
        accepted_orthographies=accepted,
        all_reading_orthographies=all_orthographies,
        # Prefer a fair question that can be solved from the reading alone.
        # precompute_card only upgrades this to meaning_required when fewer
        # than three structure-matched, non-homophone distractors exist.
        ambiguity_mode=HiraganaKanjiDistractorSet.AmbiguityMode.READING_UNIQUE,
        hint=hint,
        context=context,
    ), ''


def _candidate_readings(written):
    return [
        reading
        for reading in written.entry.readings.all()
        if (
            reading.is_eligible_distractor
            and reading_applies_to_written_form(reading, written.written_form)
        )
    ]


def _reading_distance_features(target_reading, candidate_reading):
    target_normalized = normalize_reading(target_reading)
    candidate_normalized = normalize_reading(candidate_reading)
    target_morae = split_morae(target_normalized)
    candidate_morae = split_morae(candidate_normalized)
    mora_edit_distance = _levenshtein(target_morae, candidate_morae)
    reading_edit_distance = _levenshtein(
        tuple(target_normalized),
        tuple(candidate_normalized),
    )
    max_mora_count = max(len(target_morae), len(candidate_morae), 1)
    max_reading_length = max(
        len(target_normalized),
        len(candidate_normalized),
        1,
    )
    mora_similarity = 1.0 - (mora_edit_distance / max_mora_count)
    reading_similarity = 1.0 - (reading_edit_distance / max_reading_length)
    phonological_similarity = (mora_similarity * 0.75) + (
        reading_similarity * 0.25
    )
    return {
        'target_reading': target_normalized,
        'candidate_reading': candidate_normalized,
        'target_mora_count': len(target_morae),
        'candidate_mora_count': len(candidate_morae),
        'mora_delta': abs(len(target_morae) - len(candidate_morae)),
        'reading_length_delta': abs(
            len(target_normalized) - len(candidate_normalized)
        ),
        'mora_edit_distance': mora_edit_distance,
        'reading_edit_distance': reading_edit_distance,
        'mora_similarity': round(mora_similarity, 6),
        'reading_similarity': round(reading_similarity, 6),
        'phonological_similarity': round(phonological_similarity, 6),
    }


def _canonical_candidate_reading(target, readings):
    """Choose the best applicable JMdict reading for this specific target."""
    ranked = []
    for reading in readings:
        features = _reading_distance_features(
            target.reading.reading,
            reading.reading,
        )
        entry = getattr(reading, 'entry', None)
        stable_entry_id = getattr(entry, 'entry_id', None)
        if stable_entry_id is None:
            stable_entry_id = getattr(reading, 'entry_id', 0)
        ranked.append((
            features['mora_edit_distance'],
            features['reading_edit_distance'],
            features['reading_length_delta'],
            features['candidate_reading'],
            stable_entry_id,
            getattr(reading, 'priority_score', 999),
            getattr(reading, 'pk', 0),
            reading,
            features,
        ))
    if not ranked:
        return None, _reading_distance_features(target.reading.reading, '')
    best = min(ranked, key=lambda item: item[:-2])
    return best[-2], best[-1]


def _target_relative_quality_decision(features):
    """Return the deterministic absolute-quality eligibility decision."""
    if features['mora_edit_distance'] <= 2:
        return True, 'mora_distance_at_most_2'
    if features['phonological_similarity'] >= 0.25:
        return True, 'phonological_similarity_at_least_0_25'
    if (
        features['same_okurigana']
        and features['same_script_pattern']
        and features['same_kanji_count']
        and features['mora_edit_distance'] <= MAX_STRUCTURE_ONLY_MORA_DISTANCE
    ):
        return True, 'full_structure_and_mora_distance_at_most_3'
    return False, 'insufficient_target_relative_quality'


def _has_target_relative_quality(features):
    """Reject candidates outside the current absolute-quality contract."""
    return _target_relative_quality_decision(features)[0]


def _annotate_target_relative_quality(features):
    passed, reason = _target_relative_quality_decision(features)
    features['quality_floor_pass'] = passed
    features['quality_floor_reason'] = reason
    return passed


def _rank_candidate(
    target,
    written,
    readings,
    *,
    same_deck,
    deck_level='',
    ranker_version=None,
):
    target_pos = set(target.entry.part_of_speech or [])
    candidate_pos = set(written.entry.part_of_speech or [])
    same_pos = bool(target_pos & candidate_pos)
    target_structure = orthography_structure(target.target_orthography)
    candidate_structure = orthography_structure(written.written_form)
    same_okurigana = (
        target_structure['okurigana']
        == candidate_structure['okurigana']
    )
    same_script_pattern = (
        target_structure['script_pattern']
        == candidate_structure['script_pattern']
    )
    same_kanji_count = (
        target_structure['kanji_count']
        == candidate_structure['kanji_count']
    )
    canonical_reading, reading_features = _canonical_candidate_reading(
        target,
        readings,
    )
    mora_delta = reading_features['mora_delta']
    reading_length_delta = reading_features['reading_length_delta']
    surface_delta = abs(
        target_structure['surface_length']
        - candidate_structure['surface_length']
    )
    priority_delta = abs(target.entry.priority_score - written.entry.priority_score)
    homophone = bool(
        canonical_reading
        and reading_features['candidate_reading']
        == reading_features['target_reading']
    )
    score = 0.0
    score += (
        reading_features['phonological_similarity']
        * RANK_WEIGHTS['phonological_similarity']
    )
    score += max(
        0.0,
        RANK_WEIGHTS['mora_edit_distance']
        - (reading_features['mora_edit_distance'] * 16.0),
    )
    score += max(
        0.0,
        RANK_WEIGHTS['reading_length'] - (reading_length_delta * 6.0),
    )
    if same_deck:
        score += RANK_WEIGHTS['same_deck']
    if same_okurigana:
        score += RANK_WEIGHTS['same_okurigana']
    if same_script_pattern:
        score += RANK_WEIGHTS['same_script_pattern']
    if same_kanji_count:
        score += RANK_WEIGHTS['same_kanji_count']
    if (
        homophone
        and target.ambiguity_mode
        == HiraganaKanjiDistractorSet.AmbiguityMode.MEANING_REQUIRED
    ):
        score += RANK_WEIGHTS['homophone']
    if same_pos:
        score += RANK_WEIGHTS['same_pos']
    score += max(0.0, RANK_WEIGHTS['surface_length'] - (surface_delta * 3))
    if priority_delta <= 10:
        score += RANK_WEIGHTS['priority']
    elif written.entry.priority_score < 999:
        score += RANK_WEIGHTS['priority'] / 2
    jlpt_level = candidate_jlpt_level(written.entry)
    jlpt_adjustment = level_rank_adjustment(deck_level, jlpt_level)
    score += jlpt_adjustment
    features = {
        'ranker_version': str(ranker_version or RANKER_VERSION),
        **reading_features,
        'same_deck': same_deck,
        'homophone': homophone,
        'same_okurigana': same_okurigana,
        'same_script_pattern': same_script_pattern,
        'same_kanji_count': same_kanji_count,
        'target_okurigana': target_structure['okurigana'],
        'candidate_okurigana': candidate_structure['okurigana'],
        'target_script_pattern': target_structure['script_pattern'],
        'candidate_script_pattern': candidate_structure['script_pattern'],
        'target_kanji_count': target_structure['kanji_count'],
        'candidate_kanji_count': candidate_structure['kanji_count'],
        'same_pos': same_pos,
        'surface_delta': surface_delta,
        'mora_delta': mora_delta,
        'priority_delta': priority_delta,
        'deck_level': str(deck_level or ''),
        'candidate_jlpt_level': jlpt_level,
        'jlpt_adjustment': jlpt_adjustment,
    }
    if homophone:
        group = 'homophone_wrong_sense'
    elif same_deck:
        group = 'same_deck'
    elif same_pos:
        group = 'same_pos_and_level'
    else:
        group = 'near_reading'
    return score, group, features


def _validate_candidate(target, written, *, seen):
    normalized = written.normalized_written_form
    if not is_display_safe_written_form(written):
        return None, BLOCKED_ORTHOGRAPHY_REASON
    if contains_katakana(written.written_form):
        return None, 'katakana_not_allowed'
    if (
        not normalized
        or normalized in seen
        or written.entry_id == target.entry.pk
        or normalized in {
            normalize_written(item) for item in target.accepted_orthographies
        }
        or not contains_kanji(written.written_form)
        or not is_word_sized_orthography(written.written_form)
        or written.entry.is_name_only
        or written.entry.is_archaic
        or written.entry.is_obsolete
        or written.entry.is_rare
        or written.entry.is_dialect
    ):
        return None, 'unsafe_or_duplicate'
    target_structure = orthography_structure(target.target_orthography)
    candidate_structure = orthography_structure(written.written_form)
    if target_structure['okurigana']:
        if (
            candidate_structure['okurigana']
            != target_structure['okurigana']
        ):
            return None, 'okurigana_mismatch'
        if (
            candidate_structure['kanji_count']
            != target_structure['kanji_count']
            or candidate_structure['script_pattern']
            != target_structure['script_pattern']
        ):
            return None, 'kanji_kana_structure_mismatch'
        target_pos = set(target.entry.part_of_speech or [])
        candidate_pos = set(written.entry.part_of_speech or [])
        if target_pos and candidate_pos and not (target_pos & candidate_pos):
            return None, 'part_of_speech_mismatch'
    readings = _candidate_readings(written)
    if not readings:
        return None, 'unverified_orthography_reading'
    target_key = normalize_reading(target.reading.reading)
    if (
        target.ambiguity_mode
        in {
            HiraganaKanjiDistractorSet.AmbiguityMode.READING_UNIQUE,
            HiraganaKanjiDistractorSet.AmbiguityMode.UNIQUE_READING,
        }
        and any(normalize_reading(row.reading) == target_key for row in readings)
    ):
        return None, 'homophone_excluded_from_reading_unique'
    if (
        target.ambiguity_mode
        == HiraganaKanjiDistractorSet.AmbiguityMode.MEANING_REQUIRED
        and _candidate_overlaps_target_meaning(target, written.entry)
    ):
        return None, 'meaning_overlap'
    return readings, ''


def _candidate_pool(
    card,
    target,
    snapshot,
    *,
    pool_target,
    ranker_version=None,
):
    candidates = []
    rejected = {}
    seen = {
        normalize_written(item) for item in target.accepted_orthographies
    }

    for source_card_id, source_reading, written_rows in _deck_evidence(
        snapshot.pk,
        card.deck_id,
    ):
        if source_card_id == card.pk:
            continue
        for written in written_rows:
            readings, reason = _validate_candidate(target, written, seen=seen)
            if readings is None:
                rejected[reason] = rejected.get(reason, 0) + 1
                continue
            if normalize_reading(source_reading) not in {
                normalize_reading(item.reading) for item in readings
            }:
                rejected['source_card_reading_mismatch'] = (
                    rejected.get('source_card_reading_mismatch', 0) + 1
                )
                continue
            score, group, features = _rank_candidate(
                target,
                written,
                readings,
                same_deck=True,
                deck_level=card.deck.level,
                ranker_version=ranker_version,
            )
            if not _annotate_target_relative_quality(features):
                rejected['target_relative_quality_too_low'] = (
                    rejected.get('target_relative_quality_too_low', 0) + 1
                )
                continue
            candidates.append(CandidateEvidence(
                written_form=written,
                source_type=HiraganaKanjiDistractorCandidate.SourceType.SAME_DECK,
                source_card_id=source_card_id,
                candidate_group=group,
                score=score,
                features=features,
            ))
            seen.add(written.normalized_written_form)
            break

    homophone_ids = []
    if (
        target.ambiguity_mode
        == HiraganaKanjiDistractorSet.AmbiguityMode.MEANING_REQUIRED
    ):
        homophone_ids = list(
            LexiconReading.objects.filter(
                entry__snapshot=snapshot,
                normalized_reading=normalize_reading(target.reading.reading),
                is_eligible_distractor=True,
            )
            .exclude(entry=target.entry)
            .values_list('entry_id', flat=True)
        )
    ordered_rows = []
    if homophone_ids:
        ordered_rows.extend(_written_forms_for_entries(tuple(homophone_ids), 100))
    target_structure = orthography_structure(target.target_orthography)
    if target_structure['okurigana']:
        ordered_rows.extend(_cached_structural_written_forms(
            snapshot.pk,
            target_structure['script_pattern'],
            target_structure['okurigana'],
            target_structure['kanji_count'],
        ))
    else:
        ordered_rows.extend(_cached_global_written_forms(
            snapshot.pk,
            MAX_UNSTRUCTURED_SCAN,
        ))

    for written in ordered_rows:
        readings, reason = _validate_candidate(target, written, seen=seen)
        if readings is None:
            rejected[reason] = rejected.get(reason, 0) + 1
            continue
        score, group, features = _rank_candidate(
            target,
            written,
            readings,
            same_deck=False,
            deck_level=card.deck.level,
            ranker_version=ranker_version,
        )
        if not _annotate_target_relative_quality(features):
            rejected['target_relative_quality_too_low'] = (
                rejected.get('target_relative_quality_too_low', 0) + 1
            )
            continue
        candidates.append(CandidateEvidence(
            written_form=written,
            source_type=HiraganaKanjiDistractorCandidate.SourceType.JMDICT,
            source_card_id=None,
            candidate_group=group,
            score=score,
            features=features,
        ))
        seen.add(written.normalized_written_form)

    candidates.sort(
        key=lambda item: (
            -item.score,
            item.written_form.entry.priority_score,
            item.written_form.entry.entry_id,
            item.written_form.pk,
        )
    )
    return candidates[:pool_target], rejected


def _existing_system_lexeme_ids(snapshot):
    """Canonical identities already represented by configured system Cards."""
    normalized_cards = {
        normalize_written(value)
        for value in Card.objects.values_list('front_content', flat=True)
        if normalize_written(value)
    }
    if not normalized_cards:
        return set()
    return set(
        LexiconWrittenForm.objects.filter(
            entry__snapshot=snapshot,
            normalized_written_form__in=normalized_cards,
        ).values_list('entry_id', flat=True)
    )


def expand_hiragana_kanji_candidates(
    card,
    target,
    snapshot,
    *,
    local_candidates,
    provider,
    required_count=MINIMUM_POOL_SIZE,
    execution_context=None,
    ranker_version=None,
):
    """Ask AI for candidate text only, then apply V6 local gates."""
    from api.services.vnext_candidate_expansion import expand_candidate_pool

    existing_system_ids = _existing_system_lexeme_ids(snapshot)
    canonical_entry_ids = {
        candidate.written_form.entry_id for candidate in local_candidates
    }

    def normalize_candidate(value):
        if isinstance(value, CandidateEvidence):
            return normalize_written(value.written_form.normalized_written_form)
        return normalize_written(value)

    def validator(text, seen):
        normalized = normalize_written(text)
        if not normalized:
            return None, 'invalid_written_form'
        rows = (
            LexiconWrittenForm.objects.filter(
                entry__snapshot=snapshot,
                normalized_written_form=normalized,
            )
            .select_related('entry')
            .prefetch_related('entry__readings')
            .order_by('entry__priority_score', 'id')
        )
        if not rows:
            return None, 'not_in_jmdict'
        fallback_reason = 'candidate_not_verified_or_safe'
        for written in rows:
            if written.entry_id in existing_system_ids:
                fallback_reason = 'duplicate_existing_system_word'
                continue
            if written.entry_id in canonical_entry_ids:
                fallback_reason = 'duplicate_canonical_lexeme'
                continue
            readings, reason = _validate_candidate(target, written, seen=seen)
            if readings is None:
                fallback_reason = reason
                continue
            score, group, features = _rank_candidate(
                target,
                written,
                readings,
                same_deck=False,
                deck_level=card.deck.level,
                ranker_version=ranker_version,
            )
            if not _annotate_target_relative_quality(features):
                fallback_reason = 'target_relative_quality_too_low'
                continue
            canonical_entry_ids.add(written.entry_id)
            return CandidateEvidence(
                written_form=written,
                source_type=HiraganaKanjiDistractorCandidate.SourceType.FAILOVER,
                source_card_id=None,
                candidate_group=group,
                score=score,
                features=features,
            ), ''
        return None, fallback_reason

    return expand_candidate_pool(
        local_candidates=local_candidates,
        required_count=required_count,
        provider=provider,
        pipeline='hiragana_to_kanji',
        prompt=card.front_reading,
        correct_answer=card.front_content,
        blacklist=(
            set(target.accepted_orthographies)
            | set(target.all_reading_orthographies)
        ),
        validator=validator,
        normalize=normalize_candidate,
        card_id=card.pk,
        execution_context=execution_context,
    )


def _deck_evidence(snapshot_id, deck_id):
    current_ids = tuple(
        Card.objects.filter(deck_id=deck_id)
        .values_list('id', flat=True)
        .order_by('id')
    )
    cached = _cached_deck_evidence(snapshot_id, deck_id)
    if tuple(item[0] for item in cached) != current_ids:
        _cached_deck_evidence.cache_clear()
        cached = _cached_deck_evidence(snapshot_id, deck_id)
    return cached


@lru_cache(maxsize=64)
def _cached_deck_evidence(snapshot_id, deck_id):
    cards = tuple(
        Card.objects.filter(deck_id=deck_id)
        .values_list('id', 'front_content', 'front_reading')
        .order_by('id')
    )
    normalized_values = {
        normalize_written(front_content)
        for _, front_content, _ in cards
        if normalize_written(front_content)
    }
    reading_prefetch = Prefetch(
        'entry__readings',
        queryset=LexiconReading.objects.order_by('priority_score', 'id'),
    )
    sense_prefetch = Prefetch(
        'entry__senses',
        queryset=LexiconSense.objects.order_by('sense_index', 'id'),
    )
    rows = (
        LexiconWrittenForm.objects.filter(
            entry__snapshot_id=snapshot_id,
            normalized_written_form__in=normalized_values,
        )
        .select_related('entry')
        .prefetch_related(reading_prefetch, sense_prefetch)
        .order_by('entry__priority_score', 'id')
    )
    rows_by_text = {}
    for row in rows:
        rows_by_text.setdefault(row.normalized_written_form, []).append(row)
    return tuple(
        (
            card_id,
            reading,
            tuple(rows_by_text.get(normalize_written(front_content), ())),
        )
        for card_id, front_content, reading in cards
    )


@lru_cache(maxsize=16)
def _cached_global_written_forms(snapshot_id, limit):
    reading_prefetch = Prefetch(
        'entry__readings',
        queryset=LexiconReading.objects.order_by('priority_score', 'id'),
    )
    sense_prefetch = Prefetch(
        'entry__senses',
        queryset=LexiconSense.objects.order_by('sense_index', 'id'),
    )
    return tuple(
        LexiconWrittenForm.objects.filter(
            entry__snapshot_id=snapshot_id,
            entry__is_name_only=False,
            entry__is_archaic=False,
            entry__is_obsolete=False,
            entry__is_rare=False,
            entry__is_dialect=False,
        )
        .select_related('entry')
        .prefetch_related(reading_prefetch, sense_prefetch)
        .order_by('entry__priority_score', 'id')[:limit]
    )


@lru_cache(maxsize=512)
def _cached_structural_written_forms(
    snapshot_id,
    script_pattern,
    okurigana,
    kanji_count,
):
    return tuple(
        written
        for written in _cached_global_written_forms(
            snapshot_id,
            MAX_LEXICON_SCAN,
        )
        if (
            orthography_structure(written.written_form)['script_pattern']
            == script_pattern
            and orthography_structure(written.written_form)['okurigana']
            == okurigana
            and orthography_structure(written.written_form)['kanji_count']
            == kanji_count
        )
    )


@lru_cache(maxsize=128)
def _written_forms_for_entries(entry_ids, limit):
    reading_prefetch = Prefetch(
        'entry__readings',
        queryset=LexiconReading.objects.order_by('priority_score', 'id'),
    )
    sense_prefetch = Prefetch(
        'entry__senses',
        queryset=LexiconSense.objects.order_by('sense_index', 'id'),
    )
    return tuple(
        LexiconWrittenForm.objects.filter(entry_id__in=entry_ids)
        .select_related('entry')
        .prefetch_related(reading_prefetch, sense_prefetch)
        .order_by('entry__priority_score', 'id')[:limit]
    )


def _precompute_card_impl(
    card,
    *,
    force=False,
    dry_run=False,
    pool_target=None,
    allow_ai=False,
    provider=None,
    validation_version=None,
    ranker_version=None,
    execution_context=None,
):
    validation_version = str(validation_version or VALIDATION_VERSION)
    ranker_version = str(ranker_version or RANKER_VERSION)
    snapshot = active_jmdict_snapshot()
    pool_target = int(
        pool_target
        or getattr(
            settings,
            'HIRAGANA_KANJI_DISTRACTOR_POOL_TARGET',
            DEFAULT_POOL_TARGET,
        )
    )
    target, error = resolve_target(card, snapshot=snapshot)
    fingerprint = prompt_fingerprint(
        card,
        snapshot,
        validation_version=validation_version,
        ranker_version=ranker_version,
    )
    if not force and not dry_run:
        current = (
            HiraganaKanjiDistractorSet.objects.filter(
                card=card,
                status=HiraganaKanjiDistractorSet.Status.COMPLETED,
                prompt_fingerprint=fingerprint,
                validation_version=validation_version,
                source_dictionary_version=getattr(snapshot, 'source_version', ''),
            )
            .annotate()
            .first()
        )
        if current is not None:
            current_candidates = list(current.candidates.filter(
                validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
                validation_version=validation_version,
                lexicon_written_form__isnull=False,
            ).select_related('lexicon_written_form__entry'))
            count = len(current_candidates)
            distinct_lexeme_count = distinct_candidate_lexeme_count(
                current_candidates,
            )
            if (
                distinct_lexeme_count >= MINIMUM_POOL_SIZE
                and all(
                    is_display_safe_written_form(row.lexicon_written_form)
                    for row in current_candidates
                )
            ):
                return PrecomputeResult(
                    card_id=card.pk,
                    ready=True,
                    status=current.status,
                    ambiguity_mode=current.ambiguity_mode,
                    candidate_count=count,
                    records_skipped=1,
                )

    if target is None:
        if error == 'skipped_no_kanji':
            if not dry_run:
                cleanup_ineligible_reading_precompute([card.pk])
            return PrecomputeResult(
                card_id=card.pk,
                ready=False,
                status=HiraganaKanjiDistractorSet.Status.FAILED,
                error=error,
            )
        set_created = False
        candidates_staled = 0
        if not dry_run:
            prepared, set_created = HiraganaKanjiDistractorSet.objects.get_or_create(card=card)
            candidates_staled = prepared.candidates.filter(
                validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
            ).update(
                validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.STALE,
                updated_at=timezone.now(),
            )
            prepared.prompt_fingerprint = fingerprint
            prepared.ambiguity_mode = HiraganaKanjiDistractorSet.AmbiguityMode.UNUSABLE
            prepared.status = HiraganaKanjiDistractorSet.Status.FAILED
            prepared.last_error = error
            prepared.completed_at = None
            prepared.source_dictionary_version = getattr(
                snapshot,
                'source_version',
                '',
            )
            prepared.validation_version = validation_version
            prepared.save()
        return PrecomputeResult(
            card_id=card.pk,
            ready=False,
            status=HiraganaKanjiDistractorSet.Status.FAILED,
            error=error,
            sets_created=int(set_created),
            sets_updated=int(not dry_run and not set_created),
            candidates_staled=candidates_staled,
        )

    candidates, rejected = _candidate_pool(
        card,
        target,
        snapshot,
        pool_target=pool_target,
        ranker_version=ranker_version,
    )
    if (
        distinct_candidate_lexeme_count(candidates) < MINIMUM_POOL_SIZE
        and (target.hint or target.context)
    ):
        meaning_target = replace(
            target,
            ambiguity_mode=(
                HiraganaKanjiDistractorSet.AmbiguityMode.MEANING_REQUIRED
            ),
        )
        meaning_candidates, meaning_rejected = _candidate_pool(
            card,
            meaning_target,
            snapshot,
            pool_target=pool_target,
            ranker_version=ranker_version,
        )
        for reason, count in meaning_rejected.items():
            rejected[reason] = rejected.get(reason, 0) + count
        if len(meaning_candidates) >= MINIMUM_POOL_SIZE:
            target = meaning_target
            candidates = meaning_candidates

    ai_report = None
    if distinct_candidate_lexeme_count(candidates) < MINIMUM_POOL_SIZE and allow_ai:
        # One representative per lexeme keeps an AI call from treating several
        # spellings of the same answer as a complete local candidate pool.
        by_lexeme = {}
        for candidate in candidates:
            by_lexeme.setdefault(candidate.written_form.entry_id, candidate)
        candidates = list(by_lexeme.values())
        if provider is None:
            from api.ai.exceptions import AIProviderError
            from api.ai.service import get_provider

            try:
                provider = get_provider(task='distractor')
            except AIProviderError:
                provider = None
        ai_report = expand_hiragana_kanji_candidates(
            card,
            target,
            snapshot,
            local_candidates=candidates,
            provider=provider,
            execution_context=execution_context,
            ranker_version=ranker_version,
        )
        candidates = list(ai_report.accepted)
        for reason, count in ai_report.rejection_reasons.items():
            rejected[reason] = rejected.get(reason, 0) + count
    source_counts = {}
    for candidate in candidates:
        source_counts[candidate.source_type] = source_counts.get(candidate.source_type, 0) + 1
    distinct_lexeme_count = distinct_candidate_lexeme_count(candidates)
    ready = distinct_lexeme_count >= MINIMUM_POOL_SIZE
    fallback_error = (
        INSUFFICIENT_DISTINCT_LEXEMES_ERROR
        if len(candidates) >= MINIMUM_POOL_SIZE
        else 'insufficient_structural_pool'
    )
    status = (
        HiraganaKanjiDistractorSet.Status.COMPLETED
        if ready
        else HiraganaKanjiDistractorSet.Status.FAILED
    )
    if dry_run:
        return PrecomputeResult(
            card_id=card.pk,
            ready=ready,
            status=status,
            ambiguity_mode=target.ambiguity_mode,
            candidate_count=len(candidates),
            source_counts=source_counts,
            rejected_reasons=rejected,
            error='' if ready else fallback_error,
            ai_attempt_count=(ai_report.ai_attempt_count if ai_report else 0),
            ai_candidate_count=(ai_report.candidate_count if ai_report else 0),
            ai_accepted_count=(ai_report.accepted_ai_count if ai_report else 0),
            candidate_values=tuple(
                candidate.written_form.written_form for candidate in candidates
            ),
            candidate_lexeme_ids=tuple(
                candidate.written_form.entry_id for candidate in candidates
            ),
            candidate_quality_passes=tuple(
                bool(candidate.features.get('quality_floor_pass'))
                for candidate in candidates
            ),
        )

    with transaction.atomic():
        prepared, set_created = (
            HiraganaKanjiDistractorSet.objects.select_for_update().get_or_create(
            card=card,
        )
        )
        prepared.status = HiraganaKanjiDistractorSet.Status.RUNNING
        prepared.save(update_fields=['status', 'updated_at'])
        candidates_staled = prepared.candidates.filter(
            validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
        ).update(
            validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.STALE,
            updated_at=timezone.now(),
        )
        candidates_created = 0
        candidates_updated = 0
        for candidate in candidates:
            normalized = candidate.written_form.normalized_written_form
            _, candidate_created = (
                HiraganaKanjiDistractorCandidate.objects.update_or_create(
                distractor_set=prepared,
                normalized_text_hash=normalized_written_hash(normalized),
                defaults={
                    'source_type': candidate.source_type,
                    'source_card_id': candidate.source_card_id,
                    'lexicon_written_form': candidate.written_form,
                    'display_text': candidate.written_form.written_form,
                    'normalized_text': normalized,
                    'candidate_group': candidate.candidate_group,
                    'rank_score': candidate.score,
                    'rank_features': candidate.features,
                    'validation_status': (
                        HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED
                    ),
                    'validation_version': validation_version,
                },
            )
            )
            if candidate_created:
                candidates_created += 1
            else:
                candidates_updated += 1
        prepared.target_entry = target.entry
        prepared.target_reading = target.reading
        prepared.target_sense = target.sense
        prepared.prompt_fingerprint = fingerprint
        prepared.ambiguity_mode = target.ambiguity_mode
        prepared.accepted_orthographies = list(target.accepted_orthographies)
        prepared.hint_snapshot = target.hint
        prepared.context_snapshot = target.context
        prepared.source_dictionary_version = snapshot.source_version
        prepared.validation_version = validation_version
        prepared.status = status
        prepared.last_error = '' if ready else fallback_error
        prepared.completed_at = timezone.now() if ready else None
        prepared.save()

    return PrecomputeResult(
        card_id=card.pk,
        ready=ready,
        status=status,
        ambiguity_mode=target.ambiguity_mode,
        candidate_count=len(candidates),
        source_counts=source_counts,
        rejected_reasons=rejected,
        error='' if ready else fallback_error,
        sets_created=int(set_created),
        sets_updated=int(not set_created),
        candidates_created=candidates_created,
        candidates_updated=candidates_updated,
        candidates_staled=candidates_staled,
        ai_attempt_count=(ai_report.ai_attempt_count if ai_report else 0),
        ai_candidate_count=(ai_report.candidate_count if ai_report else 0),
        ai_accepted_count=(ai_report.accepted_ai_count if ai_report else 0),
    )


def precompute_card(
    card,
    *,
    force=False,
    dry_run=False,
    pool_target=None,
    allow_ai=False,
    provider=None,
    validation_version=None,
    ranker_version=None,
    execution_context=None,
):
    """Precompute one reverse pool and reconcile its exact queued current job."""
    from api.services.kanji_review import preserve_approved

    result = preserve_approved('hiragana_to_kanji')(_precompute_card_impl)(
        card,
        force=force,
        dry_run=dry_run,
        pool_target=pool_target,
        allow_ai=allow_ai,
        provider=provider,
        validation_version=validation_version,
        ranker_version=ranker_version,
        execution_context=execution_context,
    )
    if not dry_run:
        from api.services.distractor_generation import reconcile_current_job_result

        reconcile_current_job_result(
            card,
            pipeline='hiragana_to_kanji',
            result=result,
            algorithm_version=(
                f'{ranker_version or RANKER_VERSION}:'
                f'{validation_version or VALIDATION_VERSION}'
            ),
            execution_context=execution_context,
        )
    return result


def mark_deck_stale(deck_id):
    _cached_deck_evidence.cache_clear()
    set_ids = list(
        HiraganaKanjiDistractorSet.objects.filter(card__deck_id=deck_id)
        .values_list('id', flat=True)
    )
    if not set_ids:
        return
    HiraganaKanjiDistractorCandidate.objects.filter(
        distractor_set_id__in=set_ids,
        validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
    ).update(
        validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.STALE,
        updated_at=timezone.now(),
    )
    HiraganaKanjiDistractorSet.objects.filter(pk__in=set_ids).update(
        status=HiraganaKanjiDistractorSet.Status.STALE,
        last_error='stale_after_card_or_deck_change',
        completed_at=None,
        updated_at=timezone.now(),
    )


def clear_precompute_caches():
    _cached_deck_evidence.cache_clear()
    _cached_global_written_forms.cache_clear()
    _cached_structural_written_forms.cache_clear()
    _written_forms_for_entries.cache_clear()


def import_validated_candidate(card, candidate_text, *, source_type=None):
    """Accept a batch proposal only when the active local JMdict proves it."""
    snapshot = active_jmdict_snapshot()
    target, error = resolve_target(card, snapshot=snapshot)
    if target is None:
        return False, error
    prepared = HiraganaKanjiDistractorSet.objects.filter(card=card).first()
    if prepared is None:
        precompute_card(card, force=True)
        prepared = HiraganaKanjiDistractorSet.objects.filter(card=card).first()
    if prepared is None:
        return False, 'missing_distractor_set'

    normalized = normalize_written(candidate_text)
    written_rows = (
        LexiconWrittenForm.objects.filter(
            entry__snapshot=snapshot,
            normalized_written_form=normalized,
        )
        .select_related('entry')
        .prefetch_related('entry__readings')
        .order_by('entry__priority_score', 'id')
    )
    existing = prepared.candidates.filter(
        normalized_text_hash=normalized_written_hash(normalized),
    ).first()
    seen = {
        normalize_written(item) for item in target.accepted_orthographies
    }
    seen.update(
        prepared.candidates.exclude(pk=getattr(existing, 'pk', None))
        .filter(
            validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
        )
        .values_list('normalized_text', flat=True)
    )
    quality_floor_rejected = False
    for written in written_rows:
        readings, reason = _validate_candidate(target, written, seen=seen)
        if readings is None:
            continue
        score, group, features = _rank_candidate(
            target,
            written,
            readings,
            same_deck=False,
            deck_level=card.deck.level,
        )
        if not _annotate_target_relative_quality(features):
            quality_floor_rejected = True
            continue
        HiraganaKanjiDistractorCandidate.objects.update_or_create(
            distractor_set=prepared,
            normalized_text_hash=normalized_written_hash(normalized),
            defaults={
                'source_type': (
                    source_type
                    or HiraganaKanjiDistractorCandidate.SourceType.CODEX_BACKFILL
                ),
                'source_card': None,
                'lexicon_written_form': written,
                'display_text': written.written_form,
                'normalized_text': written.normalized_written_form,
                'candidate_group': group,
                'rank_score': score,
                'rank_features': features,
                'validation_status': (
                    HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED
                ),
                'validation_version': VALIDATION_VERSION,
            },
        )
        accepted_candidates = prepared.candidates.filter(
            validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
            validation_version=VALIDATION_VERSION,
            lexicon_written_form__isnull=False,
        )
        accepted_count = accepted_candidates.count()
        distinct_lexeme_count = accepted_candidates.values(
            'lexicon_written_form__entry_id',
        ).distinct().count()
        if distinct_lexeme_count >= MINIMUM_POOL_SIZE:
            prepared.status = HiraganaKanjiDistractorSet.Status.COMPLETED
            prepared.last_error = ''
            prepared.completed_at = timezone.now()
            prepared.save(update_fields=['status', 'last_error', 'completed_at', 'updated_at'])
        elif accepted_count >= MINIMUM_POOL_SIZE:
            prepared.status = HiraganaKanjiDistractorSet.Status.FAILED
            prepared.last_error = INSUFFICIENT_DISTINCT_LEXEMES_ERROR
            prepared.completed_at = None
            prepared.save(update_fields=['status', 'last_error', 'completed_at', 'updated_at'])
        return True, ''
    if quality_floor_rejected:
        return False, 'target_relative_quality_too_low'
    return False, 'candidate_not_verified_or_safe'


def _select_diverse(
    rows,
    *,
    rng,
    session_card_ids=frozenset(),
    previous_candidate_ids=frozenset(),
):
    del rng

    rows = [
        row
        for row in rows
        if is_display_safe_written_form(
            getattr(row, 'lexicon_written_form', None)
        )
    ]

    def stable_identity(row):
        written = getattr(row, 'lexicon_written_form', None)
        entry = getattr(written, 'entry', None)
        return (
            getattr(entry, 'entry_id', candidate_lexeme_id(row) or 0),
            normalize_written(getattr(row, 'display_text', '')),
            row.pk,
        )

    ranked = sorted(rows, key=lambda row: (
        -row.rank_score,
        stable_identity(row),
    ))
    by_lexeme = {}
    for row in ranked:
        lexeme_id = candidate_lexeme_id(row)
        if lexeme_id is not None:
            by_lexeme.setdefault(lexeme_id, []).append(row)

    ranked_by_lexeme = []
    for row in ranked:
        lexeme_id = candidate_lexeme_id(row)
        if lexeme_id is None or lexeme_id not in by_lexeme:
            continue
        representatives = by_lexeme.pop(lexeme_id)
        representatives.sort(key=lambda candidate: (
            1 if candidate.pk in previous_candidate_ids else 0,
            0 if candidate.source_card_id in session_card_ids else 1,
            -candidate.rank_score,
            stable_identity(candidate),
        ))
        ranked_by_lexeme.append(representatives[0])

    selected = []
    group_counts = {}
    for row in ranked_by_lexeme:
        if group_counts.get(row.candidate_group, 0) >= 2:
            continue
        selected.append(row)
        group_counts[row.candidate_group] = group_counts.get(row.candidate_group, 0) + 1
        if len(selected) == MINIMUM_POOL_SIZE:
            return selected
    for row in ranked_by_lexeme:
        if row not in selected:
            selected.append(row)
        if len(selected) == MINIMUM_POOL_SIZE:
            break
    return selected


def _stored_candidate_is_current(candidate, snapshot, prepared):
    """Defend the read path against stale or manually-corrupted pool rows.

    The persisted ``lexicon_written_form`` is the evidence: it must still be a
    safe JMdict spelling, and it must not resolve to the target lexeme or any
    accepted spelling of that target.
    """
    written = candidate.lexicon_written_form
    if written is None or snapshot is None:
        return False
    normalized = normalize_written(written.written_form)
    accepted = {
        normalize_written(value)
        for value in (prepared.accepted_orthographies or [])
    }
    return bool(
        written.entry.snapshot_id == snapshot.pk
        and written.entry_id != prepared.target_entry_id
        and candidate.display_text == written.written_form
        and candidate.normalized_text == normalized
        and candidate.normalized_text_hash == normalized_written_hash(normalized)
        and normalized not in accepted
        and contains_kanji(written.written_form)
        and not contains_katakana(written.written_form)
        and is_word_sized_orthography(written.written_form)
        and not written.entry.is_name_only
        and not written.entry.is_archaic
        and not written.entry.is_obsolete
        and not written.entry.is_rare
        and not written.entry.is_dialect
        and is_display_safe_written_form(written)
    )


def get_prepared_choices(
    session,
    card,
    *,
    rng=None,
    increment_usage=True,
    validation_version=None,
    ranker_version=None,
):
    """Read only the local validated pool and return a four-choice snapshot."""
    validation_version = str(validation_version or VALIDATION_VERSION)
    ranker_version = str(ranker_version or RANKER_VERSION)
    rng = rng or random.SystemRandom()
    from api.services.kanji_review import approved_manual_values
    from api.services.vnext_execution import resolve_required_version
    approved = approved_manual_values(card, 'hiragana_to_kanji')
    if approved and f'{ranker_version}:{validation_version}' == resolve_required_version(card, 'hiragana_to_kanji'):
        choices = [{'choice_id': uuid.uuid4().hex, 'text': value, 'source_type': 'admin_approved'} for value in approved]
        correct_id = uuid.uuid4().hex
        choices.append({'choice_id': correct_id, 'text': card.front_content, 'source_type': 'flashcard'})
        rng.shuffle(choices)
        return dict(choices=choices, choice_schema_version=2, correct_choice_id=correct_id,
                    accepted_choice_ids=[correct_id], accepted_orthographies=[card.front_content],
                    ambiguity_mode='reading_unique', target_lexeme_id=None, target_sense_id=None,
                    validation_version=validation_version, hint_snapshot='', context_snapshot='',
                    hint_available=False, hint_required=False)
    snapshot = active_jmdict_snapshot()
    if snapshot is None or not is_kanji_reading_eligible(card):
        return None
    prepared = (
        HiraganaKanjiDistractorSet.objects.filter(
            card=card,
            status=HiraganaKanjiDistractorSet.Status.COMPLETED,
            validation_version=validation_version,
            source_dictionary_version=getattr(snapshot, 'source_version', ''),
            prompt_fingerprint=prompt_fingerprint(
                card,
                snapshot,
                validation_version=validation_version,
                ranker_version=ranker_version,
            ),
        )
        .select_related('target_entry', 'target_reading', 'target_sense')
        .first()
    )
    if prepared is None or not prepared.target_entry_id or not prepared.target_reading_id:
        return None
    rows = list(
        prepared.candidates.filter(
            validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
            validation_version=validation_version,
            lexicon_written_form__isnull=False,
        )
        .select_related('lexicon_written_form__entry')
        .order_by(
            '-rank_score',
            'lexicon_written_form__entry__entry_id',
            'normalized_text',
            'id',
        )
    )
    rows = [
        row
        for row in rows
        if is_display_safe_written_form(row.lexicon_written_form)
    ]
    if len(rows) < MINIMUM_POOL_SIZE:
        return None
    if not all(
        _stored_candidate_is_current(row, snapshot, prepared)
        for row in rows
    ):
        return None
    normalized_rows = [normalize_written(row.display_text) for row in rows]
    if len(set(normalized_rows)) != len(normalized_rows):
        return None
    if distinct_candidate_lexeme_count(rows) < MINIMUM_POOL_SIZE:
        return None
    source_card_ids = {row.source_card_id for row in rows if row.source_card_id}
    session_card_ids = set(
        session.session_cards.filter(card_id__in=source_card_ids)
        .values_list('card_id', flat=True)
    )
    previous_choices = (
        LearnQuestion.objects.filter(
            session=session,
            card=card,
            question_type=LearnQuestion.QuestionType.READING_TO_KANJI,
            status=LearnQuestion.Status.ANSWERED,
        )
        .order_by('-answered_at', '-id')
        .values_list('choices', flat=True)
        .first()
    ) or []
    previous_candidate_ids = {
        item.get('_candidate_id')
        for item in previous_choices
        if item.get('_candidate_id')
    }
    selected = _select_diverse(
        rows,
        rng=rng,
        session_card_ids=session_card_ids,
        previous_candidate_ids=previous_candidate_ids,
    )
    if len(selected) != MINIMUM_POOL_SIZE:
        return None

    now = timezone.now()
    candidate_ids = [row.pk for row in selected]
    if increment_usage:
        HiraganaKanjiDistractorCandidate.objects.filter(pk__in=candidate_ids).update(
            usage_count=F('usage_count') + 1,
            shown_count=F('shown_count') + 1,
            last_used_at=now,
        )
    choices = [
        {
            'choice_id': uuid.uuid4().hex,
            'text': row.display_text,
            'source_type': 'flashcard' if row.source_card_id else 'lexicon',
            '_candidate_id': row.pk,
        }
        for row in selected
    ]
    correct_choice_id = uuid.uuid4().hex
    choices.append({
        'choice_id': correct_choice_id,
        'text': card.front_content,
        'source_type': 'flashcard',
    })
    rng.shuffle(choices)
    return {
        'choices': choices,
        'choice_schema_version': 2,
        'correct_choice_id': correct_choice_id,
        'accepted_choice_ids': [correct_choice_id],
        'accepted_orthographies': prepared.accepted_orthographies,
        'ambiguity_mode': prepared.ambiguity_mode,
        'target_lexeme_id': prepared.target_entry.entry_id,
        'target_sense_id': prepared.target_sense_id,
        'validation_version': prepared.validation_version,
        'hint_snapshot': prepared.hint_snapshot,
        'context_snapshot': prepared.context_snapshot,
        'hint_available': bool(
            prepared.hint_snapshot or prepared.context_snapshot
        ),
        'hint_required': (
            prepared.ambiguity_mode
            == HiraganaKanjiDistractorSet.AmbiguityMode.MEANING_REQUIRED
        ),
    }


def validate_prepared_choice_snapshot(
    card,
    snapshot_payload,
    *,
    validation_version=None,
    ranker_version=None,
):
    """Validate the selected H→K rows against the active evidence-backed pool."""
    validation_version = str(validation_version or VALIDATION_VERSION)
    ranker_version = str(ranker_version or RANKER_VERSION)
    snapshot = active_jmdict_snapshot()
    if not isinstance(snapshot_payload, dict):
        return False
    choices = snapshot_payload.get('choices')
    if not isinstance(choices, list):
        return False
    from api.services.kanji_review import approved_manual_values
    from api.services.vnext_execution import resolve_required_version
    approved = approved_manual_values(card, 'hiragana_to_kanji')
    if approved and f'{ranker_version}:{validation_version}' == resolve_required_version(card, 'hiragana_to_kanji'):
        if len(choices) != 4 or not all(isinstance(choice, dict) for choice in choices):
            return False
        correct_id = snapshot_payload.get('correct_choice_id')
        return (len({choice.get('choice_id') for choice in choices}) == 4
                and all(choice.get('choice_id') for choice in choices)
                and sorted(choice.get('text', '') for choice in choices) == sorted([card.front_content, *approved])
                and any(choice.get('choice_id') == correct_id and choice.get('text') == card.front_content for choice in choices)
                and snapshot_payload.get('accepted_choice_ids') == [correct_id])
    if snapshot is None:
        return False
    candidate_ids = [
        choice.get('_candidate_id')
        for choice in choices
        if isinstance(choice, dict) and choice.get('_candidate_id')
    ]
    if len(candidate_ids) != MINIMUM_POOL_SIZE or len(set(candidate_ids)) != MINIMUM_POOL_SIZE:
        return False
    prepared = (
        HiraganaKanjiDistractorSet.objects.filter(
            card=card,
            status=HiraganaKanjiDistractorSet.Status.COMPLETED,
            validation_version=validation_version,
            source_dictionary_version=snapshot.source_version,
            prompt_fingerprint=prompt_fingerprint(
                card,
                snapshot,
                validation_version=validation_version,
                ranker_version=ranker_version,
            ),
        )
        .select_related('target_entry', 'target_reading', 'target_sense')
        .first()
    )
    if prepared is None:
        return False
    if prepared.ambiguity_mode not in {
        HiraganaKanjiDistractorSet.AmbiguityMode.READING_UNIQUE,
        HiraganaKanjiDistractorSet.AmbiguityMode.MEANING_REQUIRED,
    }:
        return False
    rows = list(
        prepared.candidates.filter(
            pk__in=candidate_ids,
            validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
            validation_version=validation_version,
            lexicon_written_form__isnull=False,
        )
        .select_related('lexicon_written_form__entry')
        .prefetch_related('lexicon_written_form__entry__readings')
    )
    if len(rows) != MINIMUM_POOL_SIZE:
        return False
    if distinct_candidate_lexeme_count(rows) != MINIMUM_POOL_SIZE:
        return False
    rows_by_id = {row.pk: row for row in rows}
    for choice in choices:
        if not isinstance(choice, dict) or not choice.get('_candidate_id'):
            continue
        row = rows_by_id.get(choice['_candidate_id'])
        if (
            row is None
            or choice.get('text') != row.display_text
            or not _stored_candidate_is_current(row, snapshot, prepared)
        ):
            return False
    return True


def record_choice_selection(question, selected_choice_id, *, is_correct):
    choice = next(
        (
            item for item in (question.choices or [])
            if item.get('choice_id') == selected_choice_id
        ),
        None,
    )
    candidate_id = choice.get('_candidate_id') if choice else None
    if not candidate_id:
        return
    updates = {
        'selected_count': F('selected_count') + 1,
        'last_selected_at': timezone.now(),
    }
    if is_correct:
        updates['selected_by_correct_attempt'] = F('selected_by_correct_attempt') + 1
    else:
        updates['selected_by_incorrect_attempt'] = F('selected_by_incorrect_attempt') + 1
    HiraganaKanjiDistractorCandidate.objects.filter(pk=candidate_id).update(**updates)
