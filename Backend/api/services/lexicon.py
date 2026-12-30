import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from django.db.models import Prefetch

from api.models import (
    LexiconReading,
    LexiconSnapshot,
    LexiconWrittenForm,
)
from api.services.hiragana_rules import (
    HIRAGANA_RE,
    is_valid_hiragana_reading as _is_valid_hiragana_reading,
    parse_mora,
)
from api.services.jlpt_ranking import candidate_jlpt_level, level_rank_adjustment


JAPANESE_LANGUAGE_KEYS = {'japanese', 'ja', 'jp', 'tiếng nhật', 'nhật'}

NAME_LABELS = frozenset({
    'surname',
    'given',
    'person',
    'place',
    'company',
    'organization',
    'product',
    'work',
    'station',
    'unclass',
    'fem',
    'masc',
})
ARCHAIC_LABELS = frozenset({'arch'})
OBSOLETE_LABELS = frozenset({'obs', 'obsc'})
RARE_LABELS = frozenset({'rare'})


@dataclass(frozen=True)
class ConfirmedReading:
    reading: LexiconReading
    evidence_written_form: str
    evidence_written_form_id: int | None = None


@dataclass(frozen=True)
class RankedCandidate:
    reading: LexiconReading
    evidence_written_form: str
    score: float
    difficulty_band: str
    transformation_signature: str


def normalize_written(value):
    return unicodedata.normalize('NFKC', str(value or '')).strip()


def contains_kanji(value):
    """Return whether a term includes a CJK ideograph used as Japanese Kanji."""
    for character in unicodedata.normalize('NFKC', str(value or '')):
        codepoint = ord(character)
        if (
            0x3400 <= codepoint <= 0x4DBF
            or 0x4E00 <= codepoint <= 0x9FFF
            or 0xF900 <= codepoint <= 0xFAFF
            or 0x20000 <= codepoint <= 0x323AF
        ):
            return True
    return False


def contains_katakana(value):
    """Return whether a term includes Katakana after Unicode normalization."""
    return any(
        0x30A0 <= ord(character) <= 0x30FF and character != '・'
        for character in unicodedata.normalize('NFKC', str(value or ''))
    )


def katakana_to_hiragana(value):
    converted = []
    for character in str(value or ''):
        codepoint = ord(character)
        if 0x30A1 <= codepoint <= 0x30F6:
            converted.append(chr(codepoint - 0x60))
        else:
            converted.append(character)
    return ''.join(converted)


def normalize_reading(value):
    normalized = unicodedata.normalize('NFKC', str(value or '')).strip()
    normalized = re.sub(r'\s+', '', normalized)
    return katakana_to_hiragana(normalized)


def is_valid_hiragana_reading(value):
    return _is_valid_hiragana_reading(value)


def is_kanji_reading_eligible(card):
    """Return whether a card can participate in either Kanji-reading direction."""
    deck = getattr(card, 'deck', None)
    if deck is not None:
        language = unicodedata.normalize(
            'NFKC',
            str(getattr(deck, 'front_lang', '') or ''),
        ).strip().casefold()
        if language not in JAPANESE_LANGUAGE_KEYS:
            return False
    if hasattr(card, 'is_active') and not card.is_active:
        return False
    if getattr(card, 'deleted_at', None) is not None:
        return False
    return (
        contains_kanji(getattr(card, 'front_content', ''))
        and not contains_katakana(getattr(card, 'front_content', ''))
        and is_valid_hiragana_reading(getattr(card, 'front_reading', ''))
    )


def split_morae(value):
    """Split kana by mora, not Unicode code point."""
    return parse_mora(normalize_reading(value))


def mora_count(value):
    return len(split_morae(value))


def priority_score(priorities):
    values = {str(value) for value in (priorities or [])}
    if values & {'ichi1', 'news1', 'spec1', 'gai1'}:
        return 1
    nf_values = []
    for value in values:
        match = re.fullmatch(r'nf(\d{2})', value)
        if match:
            nf_values.append(int(match.group(1)))
    if nf_values:
        return 5 + min(nf_values)
    if values & {'ichi2', 'news2', 'spec2', 'gai2'}:
        return 40
    return 999


def reading_applies_to_written_form(reading, written_form):
    if reading.no_kanji_reading:
        return False
    normalized = normalize_written(written_form)
    restrictions = {
        normalize_written(item)
        for item in (reading.reading_restrictions or [])
    }
    return not restrictions or normalized in restrictions


def active_jmdict_snapshot():
    return (
        LexiconSnapshot.objects.filter(
            source_dictionary=LexiconSnapshot.Source.JMDICT,
            status=LexiconSnapshot.Status.READY,
            is_active=True,
        )
        .order_by('-imported_at', '-id')
        .first()
    )


def reading_evidence_for_written_form(written_form, *, snapshot=None):
    """Return every exact-form JMdict reading row without collapsing lexemes."""
    snapshot = snapshot or active_jmdict_snapshot()
    normalized_written = normalize_written(written_form)
    if snapshot is None or not normalized_written:
        return []

    written_rows = list(
        LexiconWrittenForm.objects.filter(
            entry__snapshot=snapshot,
            normalized_written_form=normalized_written,
        )
        .select_related('entry')
        .prefetch_related(
            'entry__written_forms',
            'entry__readings',
            'entry__senses',
        )
        .order_by('entry__entry_id', 'id')
    )
    evidence = []
    for written in written_rows:
        for reading in written.entry.readings.all():
            if (
                reading_applies_to_written_form(reading, written.written_form)
                and is_valid_hiragana_reading(reading.reading)
            ):
                evidence.append(ConfirmedReading(
                    reading=reading,
                    evidence_written_form=written.written_form,
                    evidence_written_form_id=written.pk,
                ))
    return evidence


def confirmed_readings_for_written_form(written_form, *, snapshot=None):
    """Return one deterministic best row per normalized reading."""
    confirmed_by_key = {}
    for confirmation in reading_evidence_for_written_form(
        written_form,
        snapshot=snapshot,
    ):
        key = normalize_reading(confirmation.reading.reading)
        current = confirmed_by_key.get(key)
        if (
            current is None
            or (
                confirmation.reading.priority_score,
                confirmation.reading.entry.entry_id,
                confirmation.reading.id,
            )
            < (
                current.reading.priority_score,
                current.reading.entry.entry_id,
                current.reading.id,
            )
        ):
            confirmed_by_key[key] = confirmation
    return list(confirmed_by_key.values())


def sense_applies_to_reading(sense, *, written_form, reading):
    """Apply JMdict stagk/stagr restrictions to one written/reading pair."""
    written_restrictions = {
        normalize_written(item)
        for item in (sense.restricted_written_forms or [])
    }
    reading_restrictions = {
        normalize_reading(item)
        for item in (sense.restricted_readings or [])
    }
    return (
        (not written_restrictions or normalize_written(written_form) in written_restrictions)
        and (not reading_restrictions or normalize_reading(reading) in reading_restrictions)
    )


def _levenshtein(left, right):
    if left == right:
        return 0
    if not left:
        return len(right)
    previous = list(range(len(right) + 1))
    for left_index, left_item in enumerate(left, start=1):
        current = [left_index]
        for right_index, right_item in enumerate(right, start=1):
            current.append(min(
                current[-1] + 1,
                previous[right_index] + 1,
                previous[right_index - 1] + (left_item != right_item),
            ))
        previous = current
    return previous[-1]


def evidence_written_form_for_reading(reading):
    """Return one deterministic written form supported by a JMdict reading."""
    restrictions = {
        normalize_written(item)
        for item in (reading.reading_restrictions or [])
    }
    for written in reading.entry.written_forms.all():
        if not restrictions or written.normalized_written_form in restrictions:
            return written.written_form
    return ''


def _confusion_score(correct_morae, candidate_morae):
    correct = ''.join(correct_morae)
    candidate = ''.join(candidate_morae)
    pairs = (
        ('かきくけこ', 'がぎぐげご'),
        ('さしすせそ', 'ざじずぜぞ'),
        ('たちつてと', 'だぢづでど'),
        ('はひふへほ', 'ばびぶべぼ'),
        ('はひふへほ', 'ぱぴぷぺぽ'),
    )
    if 'っ' in correct or 'っ' in candidate:
        return 5
    if any(character in correct + candidate for character in 'ゃゅょ'):
        return 5
    for plain, voiced in pairs:
        if any(a in plain and b in voiced for a, b in zip(correct, candidate)):
            return 5
        if any(a in voiced and b in plain for a, b in zip(correct, candidate)):
            return 5
    return 0


def _rank_candidate(correct, candidate, source_entry, *, deck_level=''):
    correct_morae = split_morae(correct.reading)
    candidate_morae = split_morae(candidate.reading)
    distance = _levenshtein(correct_morae, candidate_morae)
    mora_delta = abs(len(correct_morae) - len(candidate_morae))

    score = 0.0
    if set(source_entry.part_of_speech or []) & set(candidate.entry.part_of_speech or []):
        score += 25
    score += {0: 20, 1: 15, 2: 8}.get(mora_delta, 0)
    if correct_morae and candidate_morae and correct_morae[-1] == candidate_morae[-1]:
        score += 15
    if distance in {1, 2}:
        score += 15
    elif distance == 3:
        score += 10
    elif distance == 4:
        score += 5
    priority_delta = abs(source_entry.priority_score - candidate.entry.priority_score)
    if priority_delta <= 5:
        score += 10
    elif priority_delta <= 30:
        score += 7
    elif candidate.entry.priority_score < 999:
        score += 3
    score += _confusion_score(correct_morae, candidate_morae)
    jlpt_level = candidate_jlpt_level(candidate.entry)
    jlpt_adjustment = level_rank_adjustment(deck_level, jlpt_level)
    score += jlpt_adjustment

    if distance <= 2 and mora_delta <= 1:
        band = 'near'
    elif distance <= 4 and mora_delta <= 1:
        band = 'medium'
    else:
        band = 'easy'
    signature = ':'.join([
        str(mora_delta),
        str(distance),
        'same_end' if correct_morae and candidate_morae and correct_morae[-1] == candidate_morae[-1] else 'different_end',
        'sokuon' if ('っ' in correct.reading) != ('っ' in candidate.reading) else 'no_sokuon_change',
        f'jlpt:{jlpt_level or "unknown"}',
    ])
    return score, band, signature


def _snapshot_cache_identity(snapshot):
    """Keep in-process ORM caches isolated across immutable JMdict imports."""
    return (
        snapshot.pk,
        snapshot.checksum_sha256,
        snapshot.imported_at.isoformat() if snapshot.imported_at else '',
    )


@lru_cache(maxsize=64)
def _cached_candidate_pool(
    snapshot_id,
    snapshot_identity,
    minimum_mora,
    maximum_mora,
    candidate_limit,
):
    """Reuse immutable JMdict rows across a backfill process."""
    written_prefetch = Prefetch(
        'entry__written_forms',
        queryset=LexiconWrittenForm.objects.order_by('id'),
    )
    return tuple(
        LexiconReading.objects.filter(
            entry__snapshot_id=snapshot_id,
            is_eligible_distractor=True,
            mora_count__gte=minimum_mora,
            mora_count__lte=maximum_mora,
        )
        .select_related('entry')
        .prefetch_related(written_prefetch)
        .order_by('priority_score', 'entry__priority_score', 'id')[:candidate_limit]
    )


def ranked_distractor_candidates(
    correct,
    *,
    valid_reading_keys,
    source_entry_ids,
    snapshot,
    candidate_limit=1200,
    deck_level='',
):
    correct_mora_count = mora_count(correct.reading.reading)
    minimum_mora = max(1, correct_mora_count - 2)
    maximum_mora = correct_mora_count + 2
    queryset = _cached_candidate_pool(
        snapshot.pk,
        _snapshot_cache_identity(snapshot),
        minimum_mora,
        maximum_mora,
        candidate_limit,
    )

    candidates = []
    seen = set(valid_reading_keys)
    for reading in queryset:
        if reading.entry_id in source_entry_ids:
            continue
        key = normalize_reading(reading.reading)
        if key in seen or not is_valid_hiragana_reading(reading.reading):
            continue
        evidence_written = evidence_written_form_for_reading(reading)
        if not evidence_written:
            continue
        score, band, signature = _rank_candidate(
            correct.reading,
            reading,
            correct.reading.entry,
            deck_level=deck_level,
        )
        candidates.append(RankedCandidate(
            reading=reading,
            evidence_written_form=evidence_written,
            score=score,
            difficulty_band=band,
            transformation_signature=signature,
        ))
        seen.add(key)

    candidates.sort(key=lambda item: (-item.score, item.reading.priority_score, item.reading.id))
    # The caller applies the direction-specific shape validator before taking
    # three rows. Returning the ranked pool avoids discarding valid strict-shape
    # candidates merely because three looser candidates ranked above them.
    return candidates
