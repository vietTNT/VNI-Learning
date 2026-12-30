"""Deterministic JLPT affinity used as a soft distractor-ranking signal."""
import re


JLPT_LEVELS = ('n5', 'n4', 'n3', 'n2', 'n1')
_LEVEL_INDEX = {level: index for index, level in enumerate(JLPT_LEVELS)}
_JLPT_TAG = re.compile(r'^jlpt[-_ ]?(n[1-5])$', re.IGNORECASE)


def normalize_jlpt_level(value):
    normalized = str(value or '').strip().casefold()
    if normalized in {'alphabet', *JLPT_LEVELS}:
        return normalized
    return ''


def candidate_jlpt_level(entry):
    """Read an explicit JLPT tag already retained in lexicon metadata.

    JMdict itself does not classify words by JLPT.  Untagged entries therefore
    remain unknown; this function intentionally never infers a level from
    frequency, spelling, or an AI response.
    """
    metadata = tuple(getattr(entry, 'usage_labels', ()) or ()) + tuple(
        getattr(entry, 'commonness_priority', ()) or ()
    )
    levels = set()
    for raw in metadata:
        value = str(raw or '').strip().casefold()
        if value in JLPT_LEVELS:
            levels.add(value)
            continue
        match = _JLPT_TAG.fullmatch(value)
        if match:
            levels.add(match.group(1).casefold())
    # Multiple levels are malformed metadata. Keeping it unknown is safer than
    # inventing a curriculum placement from conflicting labels.
    return levels.pop() if len(levels) == 1 else ''


def level_rank_adjustment(deck_level, candidate_level):
    """Return the stable, soft JLPT affinity bonus for one candidate.

    The scale deliberately cannot filter a candidate out.  N5→N1 is ordered
    from easier to harder; unknown data remains neutral.  Alphabet decks only
    penalize explicitly vocabulary-tagged JLPT entries, preserving the current
    safe fallback behavior when the lexicon has no alphabet metadata.
    """
    deck = normalize_jlpt_level(deck_level)
    candidate = normalize_jlpt_level(candidate_level)
    if not deck or not candidate:
        return 0.0
    if deck == 'alphabet':
        return 30.0 if candidate == 'alphabet' else -40.0
    if candidate == 'alphabet':
        return -40.0

    delta = _LEVEL_INDEX[candidate] - _LEVEL_INDEX[deck]
    if delta == 0:
        return 18.0
    if delta == -1:
        return 10.0
    if delta < -1:
        return 4.0
    if delta == 1:
        return 6.0
    return -12.0
