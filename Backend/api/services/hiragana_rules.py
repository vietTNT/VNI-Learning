"""Unicode-normalized Hiragana rules shared by Japanese reading features.

This module deliberately validates Hiragana only. Katakana transliteration remains
legacy lexicon-normalization behaviour and is not part of the quiz contract.
"""

import re
import unicodedata


HIRAGANA_RULE_VERSION = '1'

BASIC_HIRAGANA = frozenset(
    'あいうえお'
    'かきくけこ'
    'さしすせそ'
    'たちつてと'
    'なにぬねの'
    'はひふへほ'
    'まみむめも'
    'やゆよ'
    'らりるれろ'
    'わをん'
)
DAKUTEN_HIRAGANA = frozenset('がぎぐげござじずぜぞだぢづでどばびぶべぼ')
HANDAKUTEN_HIRAGANA = frozenset('ぱぴぷぺぽ')

SMALL_SOKUON = 'っ'
SMALL_YOON = frozenset('ゃゅょ')
SMALL_VOWELS = frozenset('ぁぃぅぇぉ')
SMALL_WA = 'ゎ'
PROLONGED_SOUND_MARK = 'ー'

# These forms occur in JMdict Hiragana readings (primarily historical or loanword
# spellings). They preserve dictionary compatibility without accepting Katakana
# or arbitrary Hiragana Unicode characters.
EXTENDED_HIRAGANA = frozenset('ゔゐゑ')
COMBINING_SMALL_HIRAGANA = SMALL_YOON | SMALL_VOWELS | frozenset({SMALL_WA})
LEADING_SMALL_HIRAGANA = COMBINING_SMALL_HIRAGANA | frozenset({SMALL_SOKUON})
YOON_BASES = frozenset('きしちにひみりぎじびぴ')

CANONICAL_HIRAGANA = (
    BASIC_HIRAGANA
    | DAKUTEN_HIRAGANA
    | HANDAKUTEN_HIRAGANA
    | EXTENDED_HIRAGANA
    | COMBINING_SMALL_HIRAGANA
    | frozenset({SMALL_SOKUON, PROLONGED_SOUND_MARK})
)
HIRAGANA_RE = re.compile(f"^[{re.escape(''.join(sorted(CANONICAL_HIRAGANA)))}]+$")

_DAKUTEN_FAMILIES = (
    frozenset(('か', 'が')), frozenset(('き', 'ぎ')), frozenset(('く', 'ぐ')),
    frozenset(('け', 'げ')), frozenset(('こ', 'ご')), frozenset(('さ', 'ざ')),
    frozenset(('し', 'じ')), frozenset(('す', 'ず')), frozenset(('せ', 'ぜ')),
    frozenset(('そ', 'ぞ')), frozenset(('た', 'だ')), frozenset(('ち', 'ぢ')),
    frozenset(('つ', 'づ')), frozenset(('て', 'で')), frozenset(('と', 'ど')),
    frozenset(('は', 'ば', 'ぱ')), frozenset(('ひ', 'び', 'ぴ')),
    frozenset(('ふ', 'ぶ', 'ぷ')), frozenset(('へ', 'べ', 'ぺ')),
    frozenset(('ほ', 'ぼ', 'ぽ')),
)
_DAKUTEN_FAMILY_BY_KANA = {
    kana: family for family in _DAKUTEN_FAMILIES for kana in family
}

_VOWEL_GROUPS = {
    vowel: frozenset(kana)
    for vowel, kana in {
        'a': 'ぁあかがさざただなはばぱまゃやらゎわ',
        'i': 'ぃいきぎしじちぢにひびぴみり',
        'u': 'ぅうくぐすずつづぬふぶぷむゅゆるゔ',
        'e': 'ぇえけげせぜてでねへべぺめれゑ',
        'o': 'ぉおこごそぞとどのほぼぽもょよろを',
    }.items()
}


def normalize_hiragana(value):
    """Normalize Unicode and whitespace without converting Katakana to Hiragana."""
    normalized = unicodedata.normalize('NFKC', str(value or '')).strip()
    return re.sub(r'\s+', '', normalized)


def dakuten_family(kana):
    """Return the unvoiced/voiced/semi-voiced family containing *kana*."""
    normalized = normalize_hiragana(kana)
    return _DAKUTEN_FAMILY_BY_KANA.get(normalized, frozenset((normalized,)))


def is_yoon_mora(mora):
    return len(mora) == 2 and mora[0] in YOON_BASES and mora[1] in SMALL_YOON


def is_sokuon_mora(mora):
    return mora == SMALL_SOKUON


def parse_mora(value):
    """Return Hiragana morae, or an empty tuple when the reading is invalid.

    A yoon pair (for example ``きょ``) is one mora. Sokuon (``っ``) and a
    prolonged sound mark are each one mora for existing ranking compatibility.
    """
    reading = normalize_hiragana(value)
    if not reading or not HIRAGANA_RE.fullmatch(reading):
        return ()

    morae = []
    for index, kana in enumerate(reading):
        if kana in COMBINING_SMALL_HIRAGANA:
            if not morae or morae[-1] == SMALL_SOKUON:
                return ()
            if kana in SMALL_YOON and morae[-1] not in YOON_BASES:
                return ()
            morae[-1] += kana
            continue

        if kana == SMALL_SOKUON:
            if not morae or index == len(reading) - 1:
                return ()
            if reading[index + 1] in LEADING_SMALL_HIRAGANA | {PROLONGED_SOUND_MARK}:
                return ()
            morae.append(kana)
            continue

        if kana == PROLONGED_SOUND_MARK:
            if not morae or morae[-1] == SMALL_SOKUON:
                return ()
            morae.append(kana)
            continue

        morae.append(kana)

    return tuple(morae)


def is_valid_hiragana_reading(value):
    return bool(parse_mora(value))


def mora_count(value):
    return len(parse_mora(value))


def final_mora(value):
    morae = parse_mora(value)
    return morae[-1] if morae else ''


def vowel_group(mora):
    """Return the final vowel class used by existing reading-shape matching."""
    for kana in reversed(mora):
        for vowel, kana_set in _VOWEL_GROUPS.items():
            if kana in kana_set:
                return vowel
    return f'special:{mora}'
