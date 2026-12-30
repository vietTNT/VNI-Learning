import hashlib
import logging
import re
import unicodedata
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from api.models import (
    Card,
    LexiconReading,
    ReadingDistractorAssignment,
    ReadingDistractorSet,
)
from api.services.lexicon import (
    JAPANESE_LANGUAGE_KEYS,
    active_jmdict_snapshot,
    contains_kanji,
    confirmed_readings_for_written_form,
    evidence_written_form_for_reading,
    is_kanji_reading_eligible,
    normalize_reading,
    normalize_written,
    ranked_distractor_candidates,
    reading_evidence_for_written_form,
    reading_applies_to_written_form,
    sense_applies_to_reading,
)
from api.services.hiragana_rules import (
    HIRAGANA_RULE_VERSION,
    HIRAGANA_RE,
    SMALL_SOKUON,
    YOON_BASES,
    dakuten_family,
    is_valid_hiragana_reading,
    is_yoon_mora,
    parse_mora,
    vowel_group,
)


DEFAULT_PRODUCTION_READING_VERSION = '8'
READING_IMPLEMENTED_VERSION = '9'
# Backwards-compatible name now represents the authorized production default.
READING_VALIDATION_VERSION = DEFAULT_PRODUCTION_READING_VERSION
CARD_AUTHORITATIVE_TARGET_POLICY_VERSION = '1'
READING_DISTRACTOR_COUNT = 3
MIN_EVIDENCE_BACKED_ASSIGNMENTS = 0
MAX_PURE_SYNTHETIC_ASSIGNMENTS = READING_DISTRACTOR_COUNT
UNSAFE_PURE_SYNTHETIC_RULES = frozenset({
    'rule:sokuon_omission',
    'rule:yoon_confusion',
})
MODERN_MORAE_BY_VOWEL = {
    'a': tuple('あかがさざただなはばぱまやらわ'),
    'i': tuple('いきぎしじちぢにひびぴみり'),
    'u': tuple('うくぐすずつづぬふぶぷむゆるゔ'),
    'e': tuple('えけげせぜてでねへべぺめれ'),
    'o': tuple('おこごそぞとどのほぼぽもよろ'),
}
logger = logging.getLogger(__name__)
_defer_depth = ContextVar('reading_distractor_defer_depth', default=0)
_deferred_deck_ids = ContextVar('reading_distractor_deferred_deck_ids', default=None)
_SNAPSHOT_UNSET = object()

READING_UNIQUE = 'reading_unique'
MEANING_DISAMBIGUATED = 'meaning_disambiguated'
PRONUNCIATION_VARIANT_AMBIGUOUS = 'pronunciation_variant_ambiguous'
INSUFFICIENT_DISAMBIGUATION_EVIDENCE = 'insufficient_disambiguation_evidence'
SOURCE_INVALID = 'source_invalid'
# Kept as an import-compatible alias for historical tests/callers. V9
# resolutions always use one of the explicit modes above.
AMBIGUOUS_UNUSABLE = INSUFFICIENT_DISAMBIGUATION_EVIDENCE


@dataclass(frozen=True)
class PrecomputeResult:
    card_id: int
    ready: bool
    status: str
    source_counts: dict = field(default_factory=dict)
    error: str = ''
    valid_readings: tuple = ()
    ai_attempt_count: int = 0
    ai_candidate_count: int = 0
    ai_accepted_count: int = 0
    rejected_reasons: dict = field(default_factory=dict)
    candidate_values: tuple = ()


@dataclass(frozen=True)
class ValidReadingResolution:
    written_form: str
    valid_readings: tuple
    dictionary_version: str
    confirmations: tuple = field(default=(), repr=False)


@dataclass(frozen=True)
class ApplicableSenseSupport:
    sense_id: int
    entry_id: int
    sense_index: int
    glosses: tuple = ()
    part_of_speech: tuple = ()
    usage_labels: tuple = ()
    restricted_written_forms: tuple = ()
    restricted_readings: tuple = ()


@dataclass(frozen=True)
class ReadingSupport:
    normalized_reading: str
    entry_ids: tuple = ()
    written_form_ids: tuple = ()
    reading_ids: tuple = ()
    sense_ids: tuple = ()
    part_of_speech: tuple = ()
    reading_restrictions: tuple = ()
    usage_labels: tuple = ()
    applicable_written_forms: tuple = ()
    senses: tuple = field(default=(), repr=False)


@dataclass(frozen=True)
class CardReadingResolution:
    written_form: str
    card_correct_reading: str
    valid_readings: tuple
    dictionary_version: str
    confirmations: tuple = field(default=(), repr=False)
    correct_matches: tuple = field(default=(), repr=False)
    reading_suffix: str = ''
    ambiguity_mode: str = ''
    hint: str = ''
    hint_required: bool = False
    hint_source: str = ''
    hint_present: bool = False
    hint_qualified: bool = False
    qualification_reason: str = ''
    reading_support: tuple = field(default=(), repr=False)
    error: str = ''

    @property
    def is_multi_reading(self):
        return len(self.valid_readings) > 1


def normalize_reading_key(value):
    return normalize_reading(value)


def reading_fingerprint(value):
    key = normalize_reading_key(value)
    return hashlib.sha256(key.encode('utf-8')).hexdigest()


def reading_pool_fingerprint(card, snapshot=None, *, validation_version=None):
    """Fingerprint every input that can change a K→H pool's safe ordering."""
    snapshot = snapshot or active_jmdict_snapshot()
    validation_version = str(
        validation_version or DEFAULT_PRODUCTION_READING_VERSION
    )
    components = [
        normalize_written(card.front_content),
        normalize_reading_key(card.front_reading),
        normalize_written(getattr(card, 'back_content', '')),
        normalize_written(getattr(card, 'example_translation', '')),
        normalize_written(getattr(card, 'example_sentence', '')),
        str(getattr(card.deck, 'level', '') or ''),
        str(getattr(snapshot, 'source_dictionary', '') or ''),
        str(getattr(snapshot, 'source_version', '') or ''),
        validation_version,
    ]
    if validation_version == READING_IMPLEMENTED_VERSION:
        components.append(CARD_AUTHORITATIVE_TARGET_POLICY_VERSION)
    components.append(HIRAGANA_RULE_VERSION)
    payload = '\0'.join(components)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def normalized_reading_hash(value):
    return hashlib.sha256(normalize_reading(value).encode('utf-8')).hexdigest()


def is_japanese_deck(deck):
    language = unicodedata.normalize('NFKC', str(deck.front_lang or '')).strip().casefold()
    return language in JAPANESE_LANGUAGE_KEYS


def reading_shape(value):
    normalized = normalize_reading_key(value)
    morae = parse_mora(normalized)
    return {
        'normalized': normalized,
        'morae': morae,
        'mora_count': len(morae),
        'final_mora': morae[-1] if morae else '',
        'vowel_groups': [vowel_group(mora) for mora in morae],
    }


def required_reading_suffix_morae(value):
    """Protect two final morae while leaving at least one mora mutable."""
    morae = parse_mora(value)
    protected_count = min(2, max(0, len(morae) - 1))
    return tuple(morae[-protected_count:]) if protected_count else ()


def _only_sokuon_difference(correct_morae, candidate_morae):
    """Permit omitting one existing sokuon; never invent a new one."""
    if len(correct_morae) != len(candidate_morae) + 1:
        return False
    return (
        sum(mora == SMALL_SOKUON for mora in correct_morae)
        == sum(mora == SMALL_SOKUON for mora in candidate_morae) + 1
        and tuple(mora for mora in correct_morae if mora != SMALL_SOKUON)
        == tuple(mora for mora in candidate_morae if mora != SMALL_SOKUON)
    )


def _confirmed_readings_with_suffix(card, snapshot):
    """Resolve full JMdict form first, then a shared trailing-kana suffix."""
    written = normalize_written(card.front_content)
    correct_key = normalize_reading(card.front_reading)
    confirmations = reading_evidence_for_written_form(written, snapshot=snapshot)
    if any(
        normalize_reading(item.reading.reading) == correct_key
        for item in confirmations
    ):
        return confirmations, ''

    alternate_written_forms = [
        item.strip() for item in re.split(r'[・]', written) if item.strip()
    ]
    if len(alternate_written_forms) > 1 and all(
        contains_kanji(item) for item in alternate_written_forms
    ):
        alternate_confirmations = [
            reading_evidence_for_written_form(item, snapshot=snapshot)
            for item in alternate_written_forms
        ]
        if all(
            any(
                normalize_reading(item.reading.reading) == correct_key
                for item in group
            )
            for group in alternate_confirmations
        ):
            return [
                item
                for group in alternate_confirmations
                for item in group
            ], ''

    placeholder_lexeme = written.strip('〜')
    if placeholder_lexeme != written and contains_kanji(placeholder_lexeme):
        placeholder_confirmations = reading_evidence_for_written_form(
            placeholder_lexeme,
            snapshot=snapshot,
        )
        if any(
            normalize_reading(item.reading.reading) == correct_key
            for item in placeholder_confirmations
        ):
            return placeholder_confirmations, ''

    common_suffix_length = 0
    for written_character, reading_character in zip(
        reversed(written),
        reversed(correct_key),
    ):
        if (
            written_character != reading_character
            or not HIRAGANA_RE.fullmatch(written_character)
        ):
            break
        common_suffix_length += 1

    for suffix_length in range(common_suffix_length, 0, -1):
        suffix = correct_key[-suffix_length:]
        lemma_written = written[:-suffix_length]
        if not contains_kanji(lemma_written):
            continue
        lemma_confirmations = reading_evidence_for_written_form(
            lemma_written,
            snapshot=snapshot,
        )
        if any(
            f'{normalize_reading(item.reading.reading)}{suffix}' == correct_key
            for item in lemma_confirmations
        ):
            return lemma_confirmations, suffix

    evidence_cache = {}

    def evidence_for(value):
        if value not in evidence_cache:
            evidence_cache[value] = reading_evidence_for_written_form(
                value,
                snapshot=snapshot,
            )
        return evidence_cache[value]

    segment_cache = {}

    def can_segment(remaining_written, remaining_reading):
        cache_key = (remaining_written, remaining_reading)
        if cache_key in segment_cache:
            return segment_cache[cache_key]
        if not remaining_written:
            result = not remaining_reading
            segment_cache[cache_key] = result
            return result
        result = False
        for split_at in range(1, len(remaining_written) + 1):
            segment = remaining_written[:split_at]
            for item in evidence_for(segment):
                segment_reading = normalize_reading(item.reading.reading)
                if (
                    segment_reading
                    and remaining_reading.startswith(segment_reading)
                    and can_segment(
                        remaining_written[split_at:],
                        remaining_reading[len(segment_reading):],
                    )
                ):
                    result = True
                    break
            if result:
                break
        segment_cache[cache_key] = result
        return result

    for split_at in range(1, len(written)):
        prefix_written = written[:split_at]
        if not contains_kanji(prefix_written):
            continue
        prefix_confirmations = evidence_for(prefix_written)
        for item in prefix_confirmations:
            prefix_reading = normalize_reading(item.reading.reading)
            if not correct_key.startswith(prefix_reading):
                continue
            reading_suffix = correct_key[len(prefix_reading):]
            if reading_suffix and can_segment(
                written[split_at:],
                reading_suffix,
            ):
                return prefix_confirmations, reading_suffix
    return confirmations, ''


def resolve_valid_readings_for_written_form(
    written_form,
    *,
    snapshot=_SNAPSHOT_UNSET,
):
    """Enumerate exact-form active-JMdict readings with written restrictions."""
    if snapshot is _SNAPSHOT_UNSET:
        snapshot = active_jmdict_snapshot()
    written = normalize_written(written_form)
    confirmations = (
        confirmed_readings_for_written_form(written, snapshot=snapshot)
        if written and snapshot is not None
        else []
    )
    return ValidReadingResolution(
        written_form=written,
        valid_readings=tuple(sorted({
            normalize_reading(item.reading.reading)
            for item in confirmations
        })),
        dictionary_version=(
            str(getattr(snapshot, 'source_version', '') or '')
            if snapshot is not None
            else ''
        ),
        confirmations=tuple(confirmations),
    )


def _card_reading_contexts(card):
    """Return learner-visible Card context separately and in product priority."""
    correct_key = normalize_reading(card.front_reading)
    contexts = []
    for source, value in (
        ('back_content', card.back_content),
        ('example_translation', card.example_translation),
        ('example_sentence', card.example_sentence),
    ):
        hint = unicodedata.normalize('NFKC', str(value or '')).strip()
        if not hint:
            continue
        if correct_key and correct_key in normalize_reading(hint):
            continue
        contexts.append((source, hint))
    return tuple(contexts)


def _semantic_text_key(value):
    normalized = unicodedata.normalize('NFKC', str(value or '')).strip().casefold()
    return ' '.join(normalized.split())


def _build_reading_support(confirmations, reading_suffix):
    grouped = {}
    for confirmation in confirmations:
        reading = confirmation.reading
        normalized = f'{normalize_reading(reading.reading)}{reading_suffix}'
        bucket = grouped.setdefault(normalized, {
            'entry_ids': set(),
            'written_form_ids': set(),
            'reading_ids': set(),
            'sense_ids': set(),
            'part_of_speech': set(),
            'reading_restrictions': set(),
            'usage_labels': set(),
            'applicable_written_forms': set(),
            'senses': {},
        })
        entry = reading.entry
        bucket['entry_ids'].add(entry.entry_id)
        bucket['reading_ids'].add(reading.pk)
        if confirmation.evidence_written_form_id is not None:
            bucket['written_form_ids'].add(confirmation.evidence_written_form_id)
        bucket['part_of_speech'].update(str(value) for value in (entry.part_of_speech or []))
        bucket['reading_restrictions'].update(
            normalize_written(value) for value in (reading.reading_restrictions or [])
        )
        bucket['usage_labels'].update(str(value) for value in (entry.usage_labels or []))
        bucket['usage_labels'].update(str(value) for value in (reading.usage_labels or []))

        for written in entry.written_forms.all():
            if reading_applies_to_written_form(reading, written.written_form):
                bucket['applicable_written_forms'].add(written.written_form)
                bucket['written_form_ids'].add(written.pk)
                bucket['usage_labels'].update(
                    str(value) for value in (written.usage_labels or [])
                )

        for sense in entry.senses.all():
            if not sense_applies_to_reading(
                sense,
                written_form=confirmation.evidence_written_form,
                reading=reading.reading,
            ):
                continue
            support = ApplicableSenseSupport(
                sense_id=sense.pk,
                entry_id=entry.entry_id,
                sense_index=sense.sense_index,
                glosses=tuple(sorted(str(value) for value in (sense.glosses or []))),
                part_of_speech=tuple(sorted(str(value) for value in (sense.part_of_speech or []))),
                usage_labels=tuple(sorted(str(value) for value in (sense.usage_labels or []))),
                restricted_written_forms=tuple(sorted(
                    normalize_written(value)
                    for value in (sense.restricted_written_forms or [])
                )),
                restricted_readings=tuple(sorted(
                    normalize_reading(value)
                    for value in (sense.restricted_readings or [])
                )),
            )
            bucket['senses'][sense.pk] = support
            bucket['sense_ids'].add(sense.pk)
            bucket['part_of_speech'].update(support.part_of_speech)
            bucket['usage_labels'].update(support.usage_labels)

    return tuple(
        ReadingSupport(
            normalized_reading=normalized,
            entry_ids=tuple(sorted(bucket['entry_ids'])),
            written_form_ids=tuple(sorted(bucket['written_form_ids'])),
            reading_ids=tuple(sorted(bucket['reading_ids'])),
            sense_ids=tuple(sorted(bucket['sense_ids'])),
            part_of_speech=tuple(sorted(bucket['part_of_speech'])),
            reading_restrictions=tuple(sorted(bucket['reading_restrictions'])),
            usage_labels=tuple(sorted(bucket['usage_labels'])),
            applicable_written_forms=tuple(sorted(bucket['applicable_written_forms'])),
            senses=tuple(
                bucket['senses'][sense_id]
                for sense_id in sorted(bucket['senses'])
            ),
        )
        for normalized, bucket in sorted(grouped.items())
    )


def _support_by_reading(reading_support):
    return {item.normalized_reading: item for item in reading_support}


def _shares_pronunciation_support(target, alternate):
    shared_entries = set(target.entry_ids) & set(alternate.entry_ids)
    if not shared_entries:
        return False
    target_senses = {
        sense.entry_id: set()
        for sense in target.senses
        if sense.entry_id in shared_entries
    }
    alternate_senses = {
        sense.entry_id: set()
        for sense in alternate.senses
        if sense.entry_id in shared_entries
    }
    for sense in target.senses:
        if sense.entry_id in shared_entries:
            target_senses.setdefault(sense.entry_id, set()).add(sense.sense_id)
    for sense in alternate.senses:
        if sense.entry_id in shared_entries:
            alternate_senses.setdefault(sense.entry_id, set()).add(sense.sense_id)
    return any(
        target_senses.get(entry_id, set()) == alternate_senses.get(entry_id, set())
        or bool(
            target_senses.get(entry_id, set())
            & alternate_senses.get(entry_id, set())
        )
        for entry_id in shared_entries
    )


def _qualify_card_context(contexts, target, alternates):
    """Qualify only an exact local gloss link unique to the target support."""
    for source, hint in contexts:
        # A raw Japanese example is not linked to a JMdict sense in this model.
        if source == 'example_sentence':
            continue
        hint_key = _semantic_text_key(hint)
        target_matches = {
            sense.sense_id
            for sense in target.senses
            if any(_semantic_text_key(gloss) == hint_key for gloss in sense.glosses)
        }
        alternate_matches = {
            sense.sense_id
            for alternate in alternates
            for sense in alternate.senses
            if any(_semantic_text_key(gloss) == hint_key for gloss in sense.glosses)
        }
        if target_matches and not alternate_matches:
            return (
                hint,
                source,
                True,
                f'exact_{source}_gloss_target_only',
            )
    if not contexts:
        return '', '', False, 'context_absent'
    hint_source, hint = contexts[0]
    if any(_shares_pronunciation_support(target, alternate) for alternate in alternates):
        reason = 'shared_applicable_lexical_sense_support'
    else:
        reason = 'context_not_linked_to_target_only_sense'
    return hint, hint_source, False, reason


def resolve_card_reading_target(
    card,
    *,
    snapshot=_SNAPSHOT_UNSET,
    validation_version=None,
):
    """Resolve the Card-authoritative correct reading and its full blacklist."""
    if snapshot is _SNAPSHOT_UNSET:
        snapshot = active_jmdict_snapshot()
    written = normalize_written(card.front_content)
    correct_key = normalize_reading(card.front_reading)
    eligible = (
        is_japanese_deck(card.deck)
        and bool(written)
        and is_kanji_reading_eligible(card)
    )
    confirmations, reading_suffix = (
        _confirmed_readings_with_suffix(card, snapshot)
        if eligible and snapshot is not None
        else ([], '')
    )
    valid_readings = tuple(sorted({
        f'{normalize_reading(item.reading.reading)}{reading_suffix}'
        for item in confirmations
    }))
    correct_matches = tuple(
        item for item in confirmations
        if f'{normalize_reading(item.reading.reading)}{reading_suffix}' == correct_key
    )
    reading_support = _build_reading_support(confirmations, reading_suffix)
    supports = _support_by_reading(reading_support)
    target_support = supports.get(correct_key)
    alternate_support = tuple(
        supports[reading]
        for reading in valid_readings
        if reading != correct_key and reading in supports
    )
    contexts = _card_reading_contexts(card) if len(valid_readings) > 1 else ()
    if target_support is not None and alternate_support:
        hint, hint_source, hint_qualified, qualification_reason = (
            _qualify_card_context(contexts, target_support, alternate_support)
        )
    else:
        hint = contexts[0][1] if contexts else ''
        hint_source = contexts[0][0] if contexts else ''
        hint_qualified = False
        qualification_reason = 'not_multi_reading_target'
    if not eligible:
        error = 'not_eligible'
    elif snapshot is None:
        error = 'lexicon_snapshot_unavailable'
    elif not correct_matches:
        error = 'source_reading_not_in_jmdict'
    elif (
        str(validation_version or READING_VALIDATION_VERSION)
        == DEFAULT_PRODUCTION_READING_VERSION
        and len(valid_readings) > 1
        and not hint_qualified
    ):
        error = (
            PRONUNCIATION_VARIANT_AMBIGUOUS
            if target_support is not None and any(
                _shares_pronunciation_support(target_support, alternate)
                for alternate in alternate_support
            )
            else INSUFFICIENT_DISAMBIGUATION_EVIDENCE
        )
    else:
        error = ''
    if error in {
        'not_eligible',
        'lexicon_snapshot_unavailable',
        'source_reading_not_in_jmdict',
    }:
        ambiguity_mode = SOURCE_INVALID
    elif len(valid_readings) == 1:
        ambiguity_mode = READING_UNIQUE
    elif len(valid_readings) > 1 and hint_qualified:
        ambiguity_mode = MEANING_DISAMBIGUATED
    elif len(valid_readings) > 1:
        ambiguity_mode = (
            PRONUNCIATION_VARIANT_AMBIGUOUS
            if target_support is not None and any(
                _shares_pronunciation_support(target_support, alternate)
                for alternate in alternate_support
            )
            else INSUFFICIENT_DISAMBIGUATION_EVIDENCE
        )
    else:
        ambiguity_mode = SOURCE_INVALID
    return CardReadingResolution(
        written_form=written,
        card_correct_reading=correct_key,
        valid_readings=valid_readings,
        dictionary_version=(
            str(getattr(snapshot, 'source_version', '') or '')
            if snapshot is not None
            else ''
        ),
        confirmations=tuple(confirmations),
        correct_matches=correct_matches,
        reading_suffix=reading_suffix,
        ambiguity_mode=ambiguity_mode,
        hint=hint,
        hint_required=len(valid_readings) > 1 and hint_qualified,
        hint_source=hint_source,
        hint_present=bool(contexts),
        hint_qualified=hint_qualified,
        qualification_reason=qualification_reason,
        reading_support=reading_support,
        error=error,
    )


def validate_reading_distractor_diagnostic(value, *, correct_reading, seen=None):
    raw = unicodedata.normalize('NFKC', str(value or '')).strip()
    if not HIRAGANA_RE.fullmatch(raw) or not is_valid_hiragana_reading(raw):
        return None, 'invalid_hiragana', {}
    correct_key = normalize_reading_key(correct_reading)
    candidate_key = normalize_reading_key(raw)
    seen_keys = {normalize_reading_key(item) for item in (seen or set())}
    if not correct_key or not candidate_key:
        return None, 'empty_normalized', {}
    if candidate_key == correct_key:
        return None, 'correct_answer', {}
    if candidate_key in seen_keys:
        return None, 'duplicate', {}

    correct_shape = reading_shape(correct_key)
    candidate_shape = reading_shape(candidate_key)
    metadata = {
        'mora_count': candidate_shape['mora_count'],
        'final_mora_matches': (
            candidate_shape['final_mora'] == correct_shape['final_mora']
        ),
    }
    same_shape = candidate_shape['mora_count'] == correct_shape['mora_count']
    sokuon_variant = _only_sokuon_difference(
        correct_shape['morae'],
        candidate_shape['morae'],
    )
    if not same_shape and not sokuon_variant:
        return None, 'mora_count', metadata
    required_suffix = required_reading_suffix_morae(correct_key)
    suffix_matches = (
        not required_suffix
        or tuple(candidate_shape['morae'][-len(required_suffix):])
        == required_suffix
    )
    metadata['required_suffix'] = ''.join(required_suffix)
    metadata['required_suffix_matches'] = suffix_matches
    if not correct_shape['morae'] or not suffix_matches:
        return None, 'suffix_mismatch', metadata
    if (
        len(correct_shape['morae']) == 1
        and vowel_group(candidate_shape['morae'][0])
        != vowel_group(correct_shape['morae'][0])
    ):
        return None, 'vowel_group', metadata
    candidate_vowels = [
        vowel_group(mora)
        for mora in candidate_shape['morae']
        if mora != SMALL_SOKUON
    ]
    correct_vowels = [
        vowel_group(mora)
        for mora in correct_shape['morae']
        if mora != SMALL_SOKUON
    ]
    if any(
        candidate != correct
        for candidate, correct in zip(candidate_vowels[:-1], correct_vowels[:-1])
    ):
        return None, 'vowel_group', metadata
    return candidate_key, 'accepted', metadata


def _rule_based_reading_candidates(correct_reading):
    """Generate deterministic, phonologically close Hiragana reading mistakes."""
    morae = parse_mora(correct_reading)
    if not morae:
        return []
    generated = []

    def add(mora_sequence, signature):
        candidate = ''.join(mora_sequence)
        if candidate != correct_reading:
            generated.append((candidate, signature))

    protected_count = len(required_reading_suffix_morae(correct_reading))
    mutable_indexes = range(len(morae) - protected_count)
    for index in mutable_indexes:
        mora = morae[index]
        if mora == SMALL_SOKUON:
            add(morae[:index] + morae[index + 1:], 'rule:sokuon_omission')
            continue

        if is_yoon_mora(mora):
            yoon_bases = sorted(dakuten_family(mora[0]) & YOON_BASES)
            for replacement in yoon_bases:
                if replacement != mora[0]:
                    add(
                        morae[:index] + (replacement + mora[1],) + morae[index + 1:],
                        'rule:yoon_confusion',
                    )

        for replacement in sorted(dakuten_family(mora[0])):
            if replacement != mora[0]:
                add(
                    morae[:index] + (replacement + mora[1:],) + morae[index + 1:],
                    'rule:voicing_confusion',
                )

    for index in mutable_indexes:
        mora = morae[index]
        if mora in {SMALL_SOKUON, 'ー', 'ん'}:
            continue
        if is_yoon_mora(mora):
            replacements = tuple(
                f'{base}{mora[1]}' for base in sorted(YOON_BASES)
            )
        else:
            replacements = MODERN_MORAE_BY_VOWEL.get(vowel_group(mora), ())
        for replacement in replacements:
            if replacement == mora:
                continue
            add(
                morae[:index] + (replacement,) + morae[index + 1:],
                (
                    'rule:single_mora_vowel_confusion'
                    if len(morae) == 1
                    else 'rule:vowel_onset_confusion'
                ),
            )

    return generated


def safe_rule_based_reading_candidates(
    correct_reading,
    *,
    accepted_readings=(),
    seen=None,
    limit=READING_DISTRACTOR_COUNT,
):
    """Return only rule-based readings that pass the normal hard validator."""
    seen_keys = {
        normalize_reading_key(value)
        for value in (*accepted_readings, *(seen or set()))
    }
    candidates = []
    for candidate, _signature in _rule_based_reading_candidates(correct_reading):
        key = validate_reading_distractor(
            candidate,
            correct_reading=correct_reading,
            seen=seen_keys,
        )
        if key is None:
            continue
        candidates.append(candidate)
        seen_keys.add(key)
        if len(candidates) == limit:
            break
    return candidates


def _lexical_rule_evidence(candidate_keys):
    """Bulk-resolve deterministic active-JMdict evidence for rule proposals."""
    snapshot = active_jmdict_snapshot()
    if snapshot is None or not candidate_keys:
        return {}
    evidence = {}
    readings = (
        LexiconReading.objects.filter(
            entry__snapshot=snapshot,
            normalized_reading__in=candidate_keys,
            is_eligible_distractor=True,
        )
        .select_related('entry__snapshot')
        .prefetch_related('entry__written_forms')
        .order_by('normalized_reading', 'priority_score', 'entry__priority_score', 'id')
    )
    for reading in readings:
        key = normalize_reading_key(reading.reading)
        if key in evidence:
            continue
        written_form = evidence_written_form_for_reading(reading)
        if written_form:
            evidence[key] = (reading, written_form)
    return evidence


def _spec_is_evidence_backed(spec):
    source = spec.get('source')
    if source == ReadingDistractorAssignment.Source.JMDICT:
        return spec.get('evidence') is not None
    if source == ReadingDistractorAssignment.Source.SAME_DECK:
        return spec.get('source_card') is not None
    return spec.get('evidence') is not None


def _spec_is_pure_synthetic(spec):
    return (
        spec.get('source') == ReadingDistractorAssignment.Source.CODEX_BACKFILL
        and spec.get('evidence') is None
    )


def _quality_contract_satisfied(specs):
    if len(specs) != READING_DISTRACTOR_COUNT:
        return False
    evidence_backed = sum(_spec_is_evidence_backed(spec) for spec in specs)
    pure_synthetic = [spec for spec in specs if _spec_is_pure_synthetic(spec)]
    return (
        evidence_backed >= MIN_EVIDENCE_BACKED_ASSIGNMENTS
        and len(pure_synthetic) <= MAX_PURE_SYNTHETIC_ASSIGNMENTS
        and not any(
            spec.get('transformation_signature') in UNSAFE_PURE_SYNTHETIC_RULES
            for spec in pure_synthetic
        )
    )


def _safe_rule_based_reading_specs(card, *, accepted_readings=(), seen=None, limit=READING_DISTRACTOR_COUNT):
    seen_keys = {
        normalize_reading_key(value)
        for value in (*accepted_readings, *(seen or set()))
    }
    if hasattr(card, 'front_content') and hasattr(card, 'deck'):
        resolution = resolve_card_reading_target(card)
        seen_keys.update(resolution.valid_readings)
    proposals = []
    for candidate, signature in _rule_based_reading_candidates(card.front_reading):
        key = validate_reading_distractor(
            candidate,
            correct_reading=card.front_reading,
            seen=seen_keys,
        )
        if key is None:
            continue
        proposals.append({
            'text': candidate,
            'normalized': key,
            'source': ReadingDistractorAssignment.Source.CODEX_BACKFILL,
            'difficulty_band': ReadingDistractorAssignment.DifficultyBand.NEAR,
            'transformation_signature': signature,
        })
        seen_keys.add(key)
    lexical_evidence = _lexical_rule_evidence({
        proposal['normalized'] for proposal in proposals
    })
    backed = []
    synthetic = []
    for proposal in proposals:
        key = proposal.pop('normalized')
        evidence = lexical_evidence.get(key)
        if evidence is not None:
            reading, written_form = evidence
            backed.append({
                **proposal,
                'evidence': reading,
                'evidence_entry_id': reading.entry.entry_id,
                'evidence_written_form': written_form,
                'source_dictionary': reading.entry.snapshot.source_dictionary,
                'source_dictionary_version': reading.entry.snapshot.source_version,
            })
        elif proposal['transformation_signature'] not in UNSAFE_PURE_SYNTHETIC_RULES:
            synthetic.append(proposal)
    specs = backed + synthetic[:MAX_PURE_SYNTHETIC_ASSIGNMENTS]
    return specs[:limit]


def cleanup_ineligible_reading_precompute(card_ids):
    """Delete card-owned reading pools while preserving shared distractor cache."""
    from api.models import HiraganaKanjiDistractorSet

    ids = tuple({int(card_id) for card_id in card_ids if card_id})
    if not ids:
        return {'reading_sets': 0, 'hiragana_kanji_sets': 0}
    reading_queryset = ReadingDistractorSet.objects.filter(card_id__in=ids)
    reverse_queryset = HiraganaKanjiDistractorSet.objects.filter(card_id__in=ids)
    reading_sets = reading_queryset.count()
    reverse_sets = reverse_queryset.count()
    reading_queryset.delete()
    reverse_queryset.delete()
    return {
        'reading_sets': reading_sets,
        'hiragana_kanji_sets': reverse_sets,
    }


def validate_reading_distractor(value, *, correct_reading, seen=None):
    """Validate display-level invariants; dictionary evidence is checked separately."""
    key, _reason, _metadata = validate_reading_distractor_diagnostic(
        value,
        correct_reading=correct_reading,
        seen=seen,
    )
    return key


def _prepared_rows(card, *, validation_version=None):
    validation_version = str(validation_version or READING_VALIDATION_VERSION)
    fingerprint = reading_pool_fingerprint(
        card,
        validation_version=validation_version,
    )
    prepared = (
        ReadingDistractorSet.objects.filter(
            card_id=card.pk,
            status=ReadingDistractorSet.Status.COMPLETED,
            correct_answer_fingerprint=fingerprint,
            validation_version=validation_version,
        )
        .select_related('correct_lexicon_reading__entry__snapshot')
        .first()
    )
    if prepared is None:
        return None, []
    rows = list(
        ReadingDistractorAssignment.objects.filter(
            distractor_set=prepared,
            validation_status=ReadingDistractorAssignment.ValidationStatus.ACCEPTED,
        )
        .select_related(
            'source_flashcard',
            'source_card',
            'evidence_lexicon_reading__entry__snapshot',
        )
        .order_by('position', 'id')
    )
    return prepared, rows


def _assignment_has_current_evidence(
    row,
    *,
    card,
    prepared,
    seen,
    validation_version,
):
    evidence = row.evidence_lexicon_reading
    if (
        row.source_flashcard_id != card.pk
        or row.validation_rule_version != validation_version
        or row.validation_version != validation_version
        or normalize_reading(row.distractor_reading) != row.normalized_reading
        or normalized_reading_hash(row.normalized_reading) != row.normalized_reading_hash
        or normalize_reading(row.distractor_reading) in {
            normalize_reading(value) for value in (prepared.valid_readings or [])
        }
    ):
        return False
    if row.source == ReadingDistractorAssignment.Source.JMDICT:
        correct_evidence_key = normalize_reading(
            prepared.correct_lexicon_reading.reading
            if prepared.correct_lexicon_reading_id
            else ''
        )
        correct_display_key = normalize_reading(card.front_reading)
        suffix = (
            correct_display_key[len(correct_evidence_key):]
            if correct_evidence_key
            and correct_display_key.startswith(correct_evidence_key)
            else ''
        )
        if (
            evidence is None
            or evidence.entry.entry_id != row.evidence_lexicon_entry_id
            or evidence.entry.snapshot.source_dictionary != row.source_dictionary
            or evidence.entry.snapshot.source_version != row.source_dictionary_version
            or not evidence.entry.snapshot.is_active
            or not evidence.is_eligible_distractor
            or f'{normalize_reading(evidence.reading)}{suffix}'
            != row.normalized_reading
            or not reading_applies_to_written_form(evidence, row.evidence_written_form)
        ):
            return False
    elif row.source == ReadingDistractorAssignment.Source.SAME_DECK:
        source_card = row.source_card
        if (
            source_card is None
            or source_card.pk == card.pk
            or source_card.deck_id != card.deck_id
            or not is_kanji_reading_eligible(source_card)
            or normalize_reading(source_card.front_reading) != row.normalized_reading
            or reading_fingerprint(source_card.front_reading) != row.source_fingerprint
        ):
            return False
    else:
        if evidence is not None:
            if (
                evidence.entry.entry_id != row.evidence_lexicon_entry_id
                or evidence.entry.snapshot.source_dictionary != row.source_dictionary
                or evidence.entry.snapshot.source_version != row.source_dictionary_version
                or not evidence.entry.snapshot.is_active
                or not evidence.is_eligible_distractor
                or normalize_reading(evidence.reading) != row.normalized_reading
                or not reading_applies_to_written_form(evidence, row.evidence_written_form)
            ):
                return False
        elif row.transformation_signature in UNSAFE_PURE_SYNTHETIC_RULES:
            return False
        if reading_fingerprint(row.distractor_reading) != row.source_fingerprint:
            return False
    key = validate_reading_distractor(
        row.distractor_reading,
        correct_reading=card.front_reading,
        seen=seen,
    )
    if key is None:
        return False
    seen.add(key)
    return True


def get_prepared_reading_choices(
    card,
    *,
    increment_usage=True,
    validation_version=None,
):
    """Return the current admin approval or three validated pool rows."""
    from api.services.vnext_execution import resolve_required_version
    from api.services.kanji_review import approved_manual_values
    approved = approved_manual_values(card, 'kanji_to_hiragana')
    if approved and str(validation_version or READING_VALIDATION_VERSION) == resolve_required_version(card, 'kanji_to_hiragana'):
        return [{'card_id': -(card.pk * 3 + index + 1), 'text': value, 'source': 'admin_approved'}
                for index, value in enumerate(approved)]
    if not is_kanji_reading_eligible(card):
        return []
    validation_version = str(validation_version or READING_VALIDATION_VERSION)
    prepared, rows = _prepared_rows(
        card,
        validation_version=validation_version,
    )
    if (
        prepared is None
        or len(rows) != READING_DISTRACTOR_COUNT
        or [row.position for row in rows] != [0, 1, 2]
    ):
        return []
    if (
        prepared.correct_lexicon_reading_id
        and prepared.source_dictionary_version
        != prepared.correct_lexicon_reading.entry.snapshot.source_version
    ):
        return []

    resolution = resolve_card_reading_target(
        card,
        validation_version=validation_version,
    )
    if (
        resolution.error
        or set(prepared.valid_readings or []) != set(resolution.valid_readings)
        or resolution.card_correct_reading not in set(resolution.valid_readings)
    ):
        return []

    seen = set(resolution.valid_readings)
    choices = []
    for row in rows:
        if not _assignment_has_current_evidence(
            row,
            card=card,
            prepared=prepared,
            seen=seen,
            validation_version=validation_version,
        ):
            return []
        choices.append({
            'card_id': -row.pk,
            'text': row.distractor_reading,
        })
    row_specs = [{
        'source': row.source,
        'source_card': row.source_card,
        'evidence': row.evidence_lexicon_reading,
        'transformation_signature': row.transformation_signature,
    } for row in rows]
    if not _quality_contract_satisfied(row_specs):
        return []
    if increment_usage:
        ReadingDistractorAssignment.objects.filter(
            pk__in=[row.pk for row in rows]
        ).update(usage_count=F('usage_count') + 1)
    return choices


def record_reading_choice_usage(choices):
    assignment_ids = {
        -int(choice.get('card_id'))
        for choice in (choices or [])
        if isinstance(choice, dict)
        and choice.get('source') != 'admin_approved'
        and isinstance(choice.get('card_id'), int)
        and choice['card_id'] < 0
    }
    if assignment_ids:
        ReadingDistractorAssignment.objects.filter(pk__in=assignment_ids).update(
            usage_count=F('usage_count') + 1,
        )


def _runtime_rows(card, *, validation_version=None):
    validation_version = str(validation_version or READING_VALIDATION_VERSION)
    prepared = (
        ReadingDistractorSet.objects.filter(
            card_id=card.pk,
            correct_answer_fingerprint=reading_pool_fingerprint(
                card,
                validation_version=validation_version,
            ),
            validation_version=validation_version,
        )
        .select_related('correct_lexicon_reading__entry__snapshot')
        .first()
    )
    if prepared is None:
        return None, []
    rows = list(
        prepared.assignments.filter(
            validation_status=ReadingDistractorAssignment.ValidationStatus.ACCEPTED,
        )
        .select_related(
            'source_card',
            'evidence_lexicon_reading__entry__snapshot',
        )
        .order_by('position', 'id')
    )
    resolution = resolve_card_reading_target(
        card,
        validation_version=validation_version,
    )
    if (
        resolution.error
        or set(prepared.valid_readings or []) != set(resolution.valid_readings)
    ):
        return prepared, []
    seen = set(resolution.valid_readings)
    valid = [
        row for row in rows
        if _assignment_has_current_evidence(
            row,
            card=card,
            prepared=prepared,
            seen=seen,
            validation_version=validation_version,
        )
    ]
    return prepared, valid[:READING_DISTRACTOR_COUNT]


def find_same_deck_reading_candidates(card, *, seen=None, limit=READING_DISTRACTOR_COUNT):
    seen_keys = {normalize_reading_key(value) for value in (seen or set())}
    resolution = resolve_card_reading_target(card)
    seen_keys.update(resolution.valid_readings)
    candidates = []
    queryset = (
        Card.objects.filter(deck_id=card.deck_id)
        .exclude(pk=card.pk)
        .select_related('deck')
        .order_by('id')
    )
    for candidate in queryset:
        if not is_kanji_reading_eligible(candidate):
            continue
        key = validate_reading_distractor(
            candidate.front_reading,
            correct_reading=card.front_reading,
            seen=seen_keys,
        )
        if key is None:
            continue
        candidates.append({
            'text': candidate.front_reading,
            'source': ReadingDistractorAssignment.Source.SAME_DECK,
            'source_card': candidate,
        })
        seen_keys.add(key)
        if len(candidates) == limit:
            break
    return candidates


def find_verified_shape_reading_candidates(
    card,
    *,
    snapshot,
    valid_readings=(),
    source_entry_ids=(),
    reading_suffix='',
    seen=None,
    limit=READING_DISTRACTOR_COUNT,
):
    """Find rare JMdict rows that the priority-capped ranked pool can miss."""
    if snapshot is None or limit <= 0:
        return []
    correct_morae = parse_mora(card.front_reading)
    if not correct_morae:
        return []
    lemma_mora_count = max(1, len(correct_morae) - len(parse_mora(reading_suffix)))
    queryset = LexiconReading.objects.filter(
        entry__snapshot=snapshot,
        is_eligible_distractor=True,
        mora_count__gte=max(1, lemma_mora_count - 1),
        mora_count__lte=lemma_mora_count + 1,
    ).exclude(entry_id__in=set(source_entry_ids))
    if not reading_suffix:
        queryset = queryset.filter(
            normalized_reading__endswith=correct_morae[-1],
        )
    queryset = (
        queryset.select_related('entry__snapshot')
        .prefetch_related('entry__written_forms')
        .order_by('priority_score', 'entry__priority_score', 'id')
    )
    seen_keys = {
        normalize_reading_key(value)
        for value in (*valid_readings, *(seen or set()))
    }
    candidates = []
    for reading in queryset.iterator(chunk_size=500):
        display_reading = f'{reading.reading}{reading_suffix}'
        key = validate_reading_distractor(
            display_reading,
            correct_reading=card.front_reading,
            seen=seen_keys,
        )
        if key is None:
            continue
        evidence_written = evidence_written_form_for_reading(reading)
        if not evidence_written:
            continue
        candidates.append({
            'text': display_reading,
            'source': ReadingDistractorAssignment.Source.JMDICT,
            'evidence': reading,
            'evidence_entry_id': reading.entry.entry_id,
            'evidence_written_form': evidence_written,
            'source_dictionary': snapshot.source_dictionary,
            'source_dictionary_version': snapshot.source_version,
            'score': 0.0,
            'difficulty_band': ReadingDistractorAssignment.DifficultyBand.NEAR,
            'transformation_signature': 'verified_shape_fallback:v1',
        })
        seen_keys.add(key)
        if len(candidates) == limit:
            break
    return candidates


def persist_runtime_reading_candidates(
    card,
    candidate_specs,
    *,
    validation_version=None,
):
    """Validate and idempotently persist partial or complete runtime candidates."""
    validation_version = str(validation_version or READING_VALIDATION_VERSION)
    with transaction.atomic():
        from api.models import KanjiDistractorReview
        from api.services.kanji_review import content_version

        card = Card.objects.select_for_update().select_related('deck').get(pk=card.pk)
        approved = KanjiDistractorReview.objects.filter(card=card, pipeline='kanji_to_hiragana').first()
        if approved and approved.approved_candidates and approved.approved_version == content_version(card, 'kanji_to_hiragana'):
            return get_prepared_reading_choices(card, increment_usage=False, validation_version=validation_version)
        prepared, _ = ReadingDistractorSet.objects.select_for_update().get_or_create(card=card)
        snapshot = active_jmdict_snapshot()
        resolution = resolve_card_reading_target(
            card,
            snapshot=snapshot,
            validation_version=validation_version,
        )
        if resolution.error:
            _save_unavailable(
                prepared,
                card=card,
                snapshot=snapshot,
                error=resolution.error,
                valid_readings=resolution.valid_readings,
                validation_version=validation_version,
            )
            return []
        fingerprint = reading_pool_fingerprint(
            card,
            validation_version=validation_version,
        )
        if (
            prepared.correct_answer_fingerprint != fingerprint
            or prepared.validation_version != validation_version
        ):
            prepared.assignments.all().delete()
            prepared.correct_lexicon_reading = None
            prepared.source_dictionary_version = ''
        prepared.correct_answer_fingerprint = fingerprint
        prepared.validation_version = validation_version
        prepared.valid_readings = list(resolution.valid_readings)
        prepared.correct_lexicon_reading = min(
            resolution.correct_matches,
            key=lambda item: (item.reading.priority_score, item.reading.id),
        ).reading
        prepared.source_dictionary_version = resolution.dictionary_version

        _, existing_rows = _runtime_rows(
            card,
            validation_version=validation_version,
        )
        combined = []
        seen = set(resolution.valid_readings)
        for row in existing_rows:
            key = validate_reading_distractor(
                row.distractor_reading,
                correct_reading=card.front_reading,
                seen=seen,
            )
            if key is None:
                continue
            combined.append({
                'text': row.distractor_reading,
                'source': row.source,
                'source_card': row.source_card,
                'evidence': row.evidence_lexicon_reading,
                'evidence_entry_id': row.evidence_lexicon_entry_id,
                'evidence_written_form': row.evidence_written_form,
                'source_dictionary': row.source_dictionary,
                'source_dictionary_version': row.source_dictionary_version,
                'score': row.score,
                'difficulty_band': row.difficulty_band,
                'transformation_signature': row.transformation_signature,
                'usage_count': row.usage_count,
            })
            seen.add(key)
        validation_events = []
        rejection_counts = Counter()
        accepted_from_specs = 0
        for candidate_index, spec in enumerate(candidate_specs):
            key, reason, metadata = validate_reading_distractor_diagnostic(
                spec.get('text', ''),
                correct_reading=card.front_reading,
                seen=seen,
            )
            validation_events.append({
                'candidate_index': candidate_index,
                'status': 'accepted' if key is not None else 'rejected',
                'reason': reason,
                **metadata,
            })
            if key is None:
                rejection_counts[reason] += 1
                continue
            cleaned = unicodedata.normalize('NFKC', str(spec['text'])).strip()
            combined.append({**spec, 'text': cleaned})
            seen.add(key)
            accepted_from_specs += 1
            if len(combined) == READING_DISTRACTOR_COUNT:
                break

        prepared.assignments.all().delete()
        ReadingDistractorAssignment.objects.bulk_create([
            ReadingDistractorAssignment(
                distractor_set=prepared,
                source_flashcard=card,
                position=position,
                source=spec['source'],
                source_card=spec.get('source_card'),
                evidence_lexicon_reading=spec.get('evidence'),
                distractor_reading=spec['text'],
                normalized_reading=normalize_reading(spec['text']),
                normalized_reading_hash=normalized_reading_hash(spec['text']),
                evidence_lexicon_entry_id=spec.get('evidence_entry_id'),
                evidence_written_form=spec.get('evidence_written_form', ''),
                source_dictionary=spec.get('source_dictionary', ''),
                source_dictionary_version=spec.get('source_dictionary_version', ''),
                score=spec.get('score', 0),
                difficulty_band=spec.get('difficulty_band', ''),
                transformation_signature=spec.get('transformation_signature', ''),
                validation_status=ReadingDistractorAssignment.ValidationStatus.ACCEPTED,
                validation_rule_version=validation_version,
                source_fingerprint=(
                    reading_fingerprint(spec['source_card'].front_reading)
                    if spec.get('source_card') is not None
                    else reading_fingerprint(spec['text'])
                ),
                validation_version=validation_version,
                usage_count=spec.get('usage_count', 0),
            )
            for position, spec in enumerate(combined[:READING_DISTRACTOR_COUNT])
        ])
        ready = _quality_contract_satisfied(
            combined[:READING_DISTRACTOR_COUNT]
        )
        prepared.status = (
            ReadingDistractorSet.Status.COMPLETED
            if ready
            else ReadingDistractorSet.Status.QUEUED
        )
        prepared.last_error = '' if ready else 'insufficient_runtime_distractors'
        prepared.completed_at = timezone.now() if ready else None
        prepared.save()
        logger.info(
            'reading_candidate_validation_finished',
            extra={'event_data': {
                'card_id': card.pk,
                'candidate_count': len(candidate_specs),
                'accepted_count': accepted_from_specs,
                'persisted_total': min(
                    len(combined),
                    READING_DISTRACTOR_COUNT,
                ),
                'rejection_counts': dict(rejection_counts),
                'candidates': validation_events,
                'ready': ready,
            }},
        )
    return get_prepared_reading_choices(
        card,
        increment_usage=False,
        validation_version=validation_version,
    )


def _save_unavailable(
    prepared,
    *,
    card,
    snapshot,
    error,
    valid_readings=(),
    ai_attempt_count=0,
    ai_candidate_count=0,
    ai_accepted_count=0,
    rejected_reasons=None,
    validation_version=None,
):
    validation_version = str(validation_version or READING_VALIDATION_VERSION)
    prepared.assignments.all().update(
        validation_status=ReadingDistractorAssignment.ValidationStatus.STALE,
        updated_at=timezone.now(),
    )
    prepared.status = (
        ReadingDistractorSet.Status.PAUSED
        if error in {
            'not_eligible',
            'lexicon_snapshot_unavailable',
            'source_reading_not_in_jmdict',
            AMBIGUOUS_UNUSABLE,
        }
        else ReadingDistractorSet.Status.QUEUED
    )
    prepared.correct_lexicon_reading = None
    prepared.correct_answer_fingerprint = reading_pool_fingerprint(
        card,
        snapshot,
        validation_version=validation_version,
    )
    prepared.valid_readings = list(valid_readings)
    prepared.source_dictionary_version = snapshot.source_version if snapshot else ''
    prepared.validation_version = validation_version
    prepared.last_error = error
    prepared.completed_at = None
    prepared.save()
    return PrecomputeResult(
        card_id=card.pk,
        ready=False,
        status=prepared.status,
        error=error,
        valid_readings=tuple(valid_readings),
        ai_attempt_count=ai_attempt_count,
        ai_candidate_count=ai_candidate_count,
        ai_accepted_count=ai_accepted_count,
        rejected_reasons=dict(rejected_reasons or {}),
    )


def _current_result(card, *, validation_version=None):
    validation_version = str(validation_version or READING_VALIDATION_VERSION)
    prepared, rows = _prepared_rows(
        card,
        validation_version=validation_version,
    )
    if prepared is None or len(rows) != READING_DISTRACTOR_COUNT:
        return None
    if len(get_prepared_reading_choices(
        card,
        increment_usage=False,
        validation_version=validation_version,
    )) != 3:
        return None
    return PrecomputeResult(
        card_id=card.pk,
        ready=True,
        status=prepared.status,
        source_counts=dict(Counter(row.source for row in rows)),
        valid_readings=tuple(prepared.valid_readings or []),
    )


def _existing_system_reading_keys(card):
    """Return configured Card readings that AI must not reuse as candidates."""
    return {
        normalize_reading_key(value)
        for value in Card.objects.exclude(pk=card.pk).values_list(
            'front_reading', flat=True,
        )
        if normalize_reading_key(value)
    }


def _expand_with_ai_candidates(
    card,
    *,
    snapshot,
    valid_readings,
    candidates,
    provider,
    execution_context,
):
    """Expand an underfilled K→H pool without giving AI target authority."""
    from api.services.vnext_candidate_expansion import expand_candidate_pool

    existing_system = _existing_system_reading_keys(card)
    canonical_entry_ids = {
        value for spec in candidates
        if (value := spec.get('evidence_entry_id')) is not None
    }

    def normalize_spec(value):
        if isinstance(value, dict):
            return normalize_reading_key(value.get('text', ''))
        return normalize_reading_key(value)

    def validator(text, seen):
        key, reason, _metadata = validate_reading_distractor_diagnostic(
            text,
            correct_reading=card.front_reading,
            seen=seen,
        )
        if key is None:
            return None, reason or 'invalid_reading'
        if key in existing_system:
            return None, 'duplicate_existing_system_word'
        evidence = _lexical_rule_evidence({key}).get(key)
        if evidence is None:
            return None, 'not_in_jmdict'
        reading, written_form = evidence
        if reading.entry_id in canonical_entry_ids:
            return None, 'duplicate_canonical_lexeme'
        canonical_entry_ids.add(reading.entry_id)
        return {
            'text': unicodedata.normalize('NFKC', text).strip(),
            'source': ReadingDistractorAssignment.Source.FAILOVER,
            'evidence': reading,
            'evidence_entry_id': reading.entry.entry_id,
            'evidence_written_form': written_form,
            'source_dictionary': snapshot.source_dictionary,
            'source_dictionary_version': snapshot.source_version,
            'score': 0,
            'difficulty_band': ReadingDistractorAssignment.DifficultyBand.MEDIUM,
            'transformation_signature': 'ai:v1',
        }, ''

    return expand_candidate_pool(
        local_candidates=candidates,
        required_count=READING_DISTRACTOR_COUNT,
        provider=provider,
        pipeline='kanji_to_hiragana',
        prompt=card.front_content,
        correct_answer=card.front_reading,
        blacklist=set(valid_readings),
        validator=validator,
        normalize=normalize_spec,
        card_id=card.pk,
        execution_context=execution_context,
    )


def _precompute_card_impl(
    card_or_id,
    *,
    imported_candidates=None,
    dry_run=False,
    force=False,
    allow_ai=False,
    provider=None,
    validation_version=None,
    execution_context=None,
):
    """Prepare a validated K→H pool anchored to the Card's JMdict reading."""
    validation_version = str(validation_version or READING_VALIDATION_VERSION)
    card = (
        card_or_id
        if isinstance(card_or_id, Card)
        else Card.objects.select_related('deck').get(pk=card_or_id)
    )
    if not hasattr(card, 'deck'):
        card = Card.objects.select_related('deck').get(pk=card.pk)

    if not contains_kanji(card.front_content):
        if not dry_run:
            cleanup_ineligible_reading_precompute([card.pk])
        return PrecomputeResult(
            card_id=card.pk,
            ready=False,
            status=ReadingDistractorSet.Status.PAUSED,
            error='skipped_no_kanji',
        )

    if not force and not dry_run:
        current = _current_result(card, validation_version=validation_version)
        if current is not None:
            return current

    snapshot = active_jmdict_snapshot()
    resolution = resolve_card_reading_target(
        card,
        snapshot=snapshot,
        validation_version=validation_version,
    )
    confirmations = resolution.confirmations
    reading_suffix = resolution.reading_suffix
    valid_readings = resolution.valid_readings
    correct_matches = resolution.correct_matches
    error = resolution.error

    if error:
        if dry_run:
            return PrecomputeResult(
                card_id=card.pk,
                ready=False,
                status=ReadingDistractorSet.Status.PAUSED,
                error=error,
                valid_readings=valid_readings,
            )
        with transaction.atomic():
            prepared, _ = ReadingDistractorSet.objects.select_for_update().get_or_create(card=card)
            return _save_unavailable(
                prepared,
                card=card,
                snapshot=snapshot,
                error=error,
                valid_readings=valid_readings,
            )

    correct = min(
        correct_matches,
        key=lambda item: (item.reading.priority_score, item.reading.id),
    )
    ranked_candidates = ranked_distractor_candidates(
        correct,
        valid_reading_keys=set(valid_readings),
        source_entry_ids={item.reading.entry_id for item in confirmations},
        snapshot=snapshot,
        deck_level=card.deck.level,
    )
    candidates = []
    seen_candidate_keys = set(valid_readings)
    for candidate in ranked_candidates:
        display_reading = f'{candidate.reading.reading}{reading_suffix}'
        key = validate_reading_distractor(
            display_reading,
            correct_reading=card.front_reading,
            seen=seen_candidate_keys,
        )
        if key is None:
            continue
        candidates.append({
            'text': display_reading,
            'source': ReadingDistractorAssignment.Source.JMDICT,
            'evidence': candidate.reading,
            'evidence_entry_id': candidate.reading.entry.entry_id,
            'evidence_written_form': candidate.evidence_written_form,
            'source_dictionary': snapshot.source_dictionary,
            'source_dictionary_version': snapshot.source_version,
            'score': candidate.score,
            'difficulty_band': candidate.difficulty_band,
            'transformation_signature': candidate.transformation_signature,
        })
        seen_candidate_keys.add(key)
        if len(candidates) == READING_DISTRACTOR_COUNT:
            break

    if len(candidates) < READING_DISTRACTOR_COUNT:
        verified_shape = find_verified_shape_reading_candidates(
            card,
            snapshot=snapshot,
            valid_readings=valid_readings,
            source_entry_ids={item.reading.entry_id for item in confirmations},
            reading_suffix=reading_suffix,
            seen=seen_candidate_keys,
            limit=READING_DISTRACTOR_COUNT - len(candidates),
        )
        candidates.extend(verified_shape)
        seen_candidate_keys.update(
            normalize_reading_key(spec['text']) for spec in verified_shape
        )

    if len(candidates) < READING_DISTRACTOR_COUNT:
        same_deck = find_same_deck_reading_candidates(
            card,
            seen=seen_candidate_keys,
            limit=READING_DISTRACTOR_COUNT - len(candidates),
        )
        candidates.extend(same_deck)
        seen_candidate_keys.update(
            normalize_reading_key(spec['text']) for spec in same_deck
        )

    if len(candidates) < READING_DISTRACTOR_COUNT:
        rule_specs = _safe_rule_based_reading_specs(
            card,
            accepted_readings=valid_readings,
            seen=seen_candidate_keys,
            limit=READING_DISTRACTOR_COUNT - len(candidates),
        )
        candidates.extend(rule_specs)
        seen_candidate_keys.update(
            normalize_reading_key(spec['text']) for spec in rule_specs
        )

    ai_report = None
    if not _quality_contract_satisfied(candidates) and allow_ai:
        # Preserve only deterministic evidence before asking AI for extra
        # candidates. AI can add candidates but cannot rescue an unsafe pool.
        candidates = [
            spec for spec in candidates if _spec_is_evidence_backed(spec)
        ]
        if provider is None:
            from api.ai.exceptions import AIProviderError
            from api.ai.service import get_provider

            try:
                provider = get_provider(task='distractor')
            except AIProviderError:
                provider = None
        ai_report = _expand_with_ai_candidates(
            card,
            snapshot=snapshot,
            valid_readings=valid_readings,
            candidates=candidates,
            provider=provider,
            execution_context=execution_context,
        )
        candidates = list(ai_report.accepted)

    if not _quality_contract_satisfied(candidates):
        if dry_run:
            return PrecomputeResult(
                card_id=card.pk,
                ready=False,
                status=ReadingDistractorSet.Status.QUEUED,
                error='insufficient_verified_distractors',
                valid_readings=valid_readings,
                ai_attempt_count=(ai_report.ai_attempt_count if ai_report else 0),
                ai_candidate_count=(ai_report.candidate_count if ai_report else 0),
                ai_accepted_count=(ai_report.accepted_ai_count if ai_report else 0),
                rejected_reasons=(
                    dict(ai_report.rejection_reasons) if ai_report else {}
                ),
            )
        with transaction.atomic():
            prepared, _ = ReadingDistractorSet.objects.select_for_update().get_or_create(card=card)
            return _save_unavailable(
                prepared,
                card=card,
                snapshot=snapshot,
                error='insufficient_verified_distractors',
                valid_readings=valid_readings,
                ai_attempt_count=(ai_report.ai_attempt_count if ai_report else 0),
                ai_candidate_count=(ai_report.candidate_count if ai_report else 0),
                ai_accepted_count=(ai_report.accepted_ai_count if ai_report else 0),
                rejected_reasons=(
                    ai_report.rejection_reasons if ai_report else {}
                ),
                validation_version=validation_version,
            )

    if dry_run:
        return PrecomputeResult(
            card_id=card.pk,
            ready=True,
            status=ReadingDistractorSet.Status.COMPLETED,
            source_counts=dict(Counter(spec['source'] for spec in candidates)),
            valid_readings=valid_readings,
            ai_attempt_count=(ai_report.ai_attempt_count if ai_report else 0),
            ai_candidate_count=(ai_report.candidate_count if ai_report else 0),
            ai_accepted_count=(ai_report.accepted_ai_count if ai_report else 0),
            rejected_reasons=(
                dict(ai_report.rejection_reasons) if ai_report else {}
            ),
            candidate_values=tuple(spec['text'] for spec in candidates),
        )

    with transaction.atomic():
        prepared, _ = ReadingDistractorSet.objects.select_for_update().get_or_create(card=card)
        prepared.status = ReadingDistractorSet.Status.RUNNING
        prepared.correct_lexicon_reading = correct.reading
        prepared.correct_answer_fingerprint = reading_pool_fingerprint(
            card,
            snapshot,
            validation_version=validation_version,
        )
        prepared.valid_readings = list(valid_readings)
        prepared.source_dictionary_version = snapshot.source_version
        prepared.validation_version = validation_version
        prepared.last_error = ''
        prepared.completed_at = None
        prepared.save()
        prepared.assignments.all().delete()
        ReadingDistractorAssignment.objects.bulk_create([
            ReadingDistractorAssignment(
                distractor_set=prepared,
                source_flashcard=card,
                position=position,
                source=spec['source'],
                source_card=spec.get('source_card'),
                evidence_lexicon_reading=spec.get('evidence'),
                distractor_reading=spec['text'],
                normalized_reading=normalize_reading(spec['text']),
                normalized_reading_hash=normalized_reading_hash(spec['text']),
                evidence_lexicon_entry_id=spec.get('evidence_entry_id'),
                evidence_written_form=spec.get('evidence_written_form', ''),
                source_dictionary=spec.get('source_dictionary', ''),
                source_dictionary_version=spec.get('source_dictionary_version', ''),
                score=spec.get('score', 0),
                difficulty_band=spec.get('difficulty_band', ''),
                transformation_signature=spec.get('transformation_signature', ''),
                validation_status=ReadingDistractorAssignment.ValidationStatus.ACCEPTED,
                validation_rule_version=validation_version,
                source_fingerprint=(
                    reading_fingerprint(spec['source_card'].front_reading)
                    if spec.get('source_card') is not None
                    else reading_fingerprint(spec['text'])
                ),
                validation_version=validation_version,
            )
            for position, spec in enumerate(candidates)
        ])
        prepared.status = ReadingDistractorSet.Status.COMPLETED
        prepared.completed_at = timezone.now()
        prepared.save(update_fields=['status', 'completed_at', 'updated_at'])
    return PrecomputeResult(
        card_id=card.pk,
        ready=True,
        status=ReadingDistractorSet.Status.COMPLETED,
        source_counts=dict(Counter(spec['source'] for spec in candidates)),
        valid_readings=valid_readings,
        ai_attempt_count=(ai_report.ai_attempt_count if ai_report else 0),
        ai_candidate_count=(ai_report.candidate_count if ai_report else 0),
        ai_accepted_count=(ai_report.accepted_ai_count if ai_report else 0),
        rejected_reasons=(
            dict(ai_report.rejection_reasons) if ai_report else {}
        ),
    )


def precompute_card(
    card_or_id,
    *,
    imported_candidates=None,
    dry_run=False,
    force=False,
    allow_ai=False,
    provider=None,
    validation_version=None,
    execution_context=None,
):
    """Precompute one card and reconcile an exact queued current-version job."""
    from api.services.kanji_review import preserve_approved

    result = preserve_approved('kanji_to_hiragana')(_precompute_card_impl)(
        card_or_id,
        imported_candidates=imported_candidates,
        dry_run=dry_run,
        force=force,
        allow_ai=allow_ai,
        provider=provider,
        validation_version=validation_version,
        execution_context=execution_context,
    )
    if not dry_run:
        from api.services.distractor_generation import reconcile_current_job_result

        card = (
            card_or_id
            if isinstance(card_or_id, Card)
            else Card.objects.select_related('deck').get(pk=result.card_id)
        )
        reconcile_current_job_result(
            card,
            pipeline='kanji_to_hiragana',
            result=result,
            algorithm_version=str(
                validation_version or READING_VALIDATION_VERSION
            ),
            execution_context=execution_context,
        )
    return result


def mark_deck_for_rebuild(deck_id):
    # Import lazily to avoid a module cycle: the Hiragana -> Kanji service
    # reuses this module's Japanese-deck helper.
    from api.services.hiragana_kanji_distractors import mark_deck_stale

    mark_deck_stale(deck_id)
    set_ids = list(
        ReadingDistractorSet.objects.filter(card__deck_id=deck_id)
        .values_list('id', flat=True)
    )
    if set_ids:
        ReadingDistractorAssignment.objects.filter(
            distractor_set_id__in=set_ids,
            validation_status=ReadingDistractorAssignment.ValidationStatus.ACCEPTED,
        ).update(
            validation_status=ReadingDistractorAssignment.ValidationStatus.STALE,
            updated_at=timezone.now(),
        )
    ReadingDistractorSet.objects.filter(id__in=set_ids).update(
        status=ReadingDistractorSet.Status.QUEUED,
        last_error='stale_after_card_or_deck_change',
        completed_at=None,
        updated_at=timezone.now(),
    )


def rebuild_deck(deck_id, *, force=True):
    cards = Card.objects.filter(deck_id=deck_id).select_related('deck').order_by('id')
    return [
        precompute_card(card, force=force)
        for card in cards.iterator(chunk_size=200)
    ]


def _enqueue_deck_rebuild_after_commit(deck_id):
    # Import lazily because the worker also imports this service to precompute
    # verified reading choices.
    from api.services.distractor_generation import enqueue_deck_distractor_rebuild

    enqueue_deck_distractor_rebuild(deck_id)


def request_deck_rebuild(deck_id):
    if not deck_id:
        return
    mark_deck_for_rebuild(deck_id)
    if _defer_depth.get() > 0:
        pending = set(_deferred_deck_ids.get() or set())
        pending.add(int(deck_id))
        _deferred_deck_ids.set(pending)
        return
    transaction.on_commit(
        lambda deck_id=int(deck_id): _enqueue_deck_rebuild_after_commit(deck_id)
    )


@contextmanager
def defer_reading_distractor_rebuilds():
    depth = _defer_depth.get()
    depth_token = _defer_depth.set(depth + 1)
    ids_token = None
    if depth == 0:
        ids_token = _deferred_deck_ids.set(set())
    try:
        yield
    finally:
        pending = set(_deferred_deck_ids.get() or set()) if depth == 0 else set()
        _defer_depth.reset(depth_token)
        if depth == 0:
            _deferred_deck_ids.reset(ids_token)
            for deck_id in sorted(pending):
                transaction.on_commit(
                    lambda deck_id=deck_id: _enqueue_deck_rebuild_after_commit(deck_id)
                )
