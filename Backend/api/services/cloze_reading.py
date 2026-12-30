"""Align stored sentence readings without guessing or exposing the blank."""
import re
import unicodedata
from functools import lru_cache

HAN = r'[\u3400-\u9fff々]'


def kana_text(value):
    return ''.join(chr(ord(c) - 0x60) if 'ァ' <= c <= 'ヶ' else c
                   for c in unicodedata.normalize('NFKC', value or ''))


def compact(value):
    # Punctuation anchors prevent adjacent Kanji words separated by a comma
    # from having multiple possible reading boundaries.
    return ''.join(c for c in kana_text(value) if not c.isspace())


def masked_sentence_reading(sentence, reading, start, end):
    if not reading or max(len(sentence), len(reading)) > 2000:
        return ''
    tokens = []
    for match in re.finditer(HAN + '+|[^\u3400-\u9fff々]+', sentence):
        is_han = bool(re.match(HAN, match.group()))
        if is_han and any(match.start() < edge < match.end() for edge in (start, end)):
            return ''
        edges = sorted({match.start(), match.end(), *(edge for edge in (start, end) if match.start() < edge < match.end())})
        for left, right in zip(edges, edges[1:]):
            tokens.append((sentence[left:right], is_han, left >= start and right <= end))
    if len(tokens) > 200:
        return ''
    target = compact(reading)
    budget = 8000

    @lru_cache(maxsize=None)
    def solve(index, offset):
        nonlocal budget
        budget -= 1
        if budget < 0:
            return []
        if index == len(tokens):
            return [()] if offset == len(target) else []
        text, is_han, _ = tokens[index]
        if not is_han:
            base = compact(text)
            if not target.startswith(base, offset):
                return []
            return [(kana_text(text), *rest) for rest in solve(index + 1, offset + len(base))]
        solutions = []
        for stop in range(offset + 1, min(len(target), offset + 120) + 1):
            value = target[offset:stop]
            if not re.fullmatch(r'[ぁ-ゖー]+', value):
                break
            for rest in solve(index + 1, stop):
                solutions.append((value, *rest))
                if len(solutions) >= 2:
                    return solutions
            if budget < 0:
                break
        return solutions

    solutions = solve(0, 0)
    if budget < 0 or len(solutions) != 1:
        return ''
    result, blanked = [], False
    for token, value in zip(tokens, solutions[0]):
        if token[2]:
            if not blanked:
                result.append('＿＿＿')
                blanked = True
        else:
            result.append(value)
    return ''.join(result) if blanked else ''
