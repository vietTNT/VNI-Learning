import hashlib
import json
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from enum import StrEnum

from django.conf import settings
from django.core.cache import cache


MATCHING_RULES_VERSION = '1'
_NOTE_PATTERN = re.compile(r'\([^)]*\)|（[^）]*）|\[[^]]*\]|\{[^}]*\}')
_EXAMPLE_PATTERN = re.compile(r'(?i)(?:^|\s)(?:ví\s*dụ|vd|example|例)\s*:')
_MEANING_SEPARATOR = re.compile(r'\s+-\s+|\s*[–—]\s*|[,;/|\n]+|\s*:\s*')


class AnswerKind(StrEnum):
    VOCABULARY = 'vocabulary'
    MEANING = 'meaning'
    READING = 'reading'


@dataclass(frozen=True)
class AnswerSpec:
    kind: AnswerKind
    language: str
    canonical_answer: str
    accepted_variants: tuple[str, ...] = field(default_factory=tuple)
    reading_variants: tuple[str, ...] = field(default_factory=tuple)
    question_direction: str = ''
    metadata: dict = field(default_factory=dict)

    def to_snapshot(self):
        payload = asdict(self)
        payload['kind'] = self.kind.value
        payload['accepted_variants'] = list(self.accepted_variants)
        payload['reading_variants'] = list(self.reading_variants)
        return payload

    @classmethod
    def from_snapshot(cls, payload):
        if not isinstance(payload, dict) or not payload.get('kind'):
            raise ValueError('Answer snapshot is missing or invalid.')
        return cls(
            kind=AnswerKind(payload['kind']),
            language=str(payload.get('language', '')),
            canonical_answer=str(payload.get('canonical_answer', payload.get('canonical', ''))),
            accepted_variants=tuple(payload.get('accepted_variants', payload.get('variants', [])) or []),
            reading_variants=tuple(payload.get('reading_variants', []) or []),
            question_direction=str(payload.get('question_direction', '')),
            metadata=dict(payload.get('metadata', {}) or {}),
        )

    def fingerprint(self):
        encoded = json.dumps(self.to_snapshot(), ensure_ascii=False, sort_keys=True).encode('utf-8')
        return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class AnswerMatchResult:
    is_correct: bool
    method: str = 'none'
    matched_variant: str = ''
    confidence: float = 0.0
    reason_code: str = 'no_match'


def _katakana_to_hiragana(value):
    converted = []
    for char in value:
        code = ord(char)
        if 0x30A1 <= code <= 0x30F6 or 0x30FD <= code <= 0x30FE:
            converted.append(chr(code - 0x60))
        else:
            converted.append(char)
    return ''.join(converted)


def normalize_answer_key(value, *, normalize_kana=False):
    text = unicodedata.normalize('NFKC', str(value or '')).strip().casefold()
    if normalize_kana:
        text = _katakana_to_hiragana(text)
    return ''.join(
        char for char in text
        if not unicodedata.category(char).startswith('P') and not char.isspace()
    )


def _content_without_notes_or_examples(value):
    text = unicodedata.normalize('NFKC', str(value or ''))
    marker = _EXAMPLE_PATTERN.search(text)
    if marker:
        text = text[:marker.start()]
    previous = None
    while previous != text:
        previous = text
        text = _NOTE_PATTERN.sub('', text)
    return text.strip()


def extract_meaning_variants(value):
    clean = _content_without_notes_or_examples(value)
    return tuple(
        part.strip(' .,:;!?()[]{}\"\'')
        for part in _MEANING_SEPARATOR.split(clean)
        if normalize_answer_key(part)
    )


def build_answer_spec(card, question_direction, question_type):
    deck = getattr(card, 'deck', None)
    if question_type == 'reading':
        readings = tuple(filter(None, [str(getattr(card, 'front_reading', '')).strip()]))
        return AnswerSpec(
            kind=AnswerKind.READING,
            language=str(getattr(deck, 'front_lang', '')),
            canonical_answer=readings[0] if readings else '',
            reading_variants=readings,
            question_direction=question_direction,
        )
    if question_direction == 'back_to_front':
        canonical = str(getattr(card, 'front_content', ''))
        reading = str(getattr(card, 'front_reading', '')).strip()
        return AnswerSpec(
            kind=AnswerKind.VOCABULARY,
            language=str(getattr(deck, 'front_lang', '')),
            canonical_answer=canonical,
            accepted_variants=(canonical,),
            reading_variants=(reading,) if reading else (),
            question_direction=question_direction,
        )
    canonical = str(getattr(card, 'back_content', ''))
    return AnswerSpec(
        kind=AnswerKind.MEANING,
        language=str(getattr(deck, 'back_lang', '')),
        canonical_answer=canonical,
        accepted_variants=extract_meaning_variants(canonical),
        question_direction=question_direction,
    )


def fallback_answer_spec(*, canonical_answer, question_direction, question_type='written'):
    canonical = str(canonical_answer or '')
    if question_type == 'reading':
        return AnswerSpec(
            kind=AnswerKind.READING, language='', canonical_answer=canonical,
            reading_variants=(canonical,), question_direction=question_direction,
        )
    if question_direction == 'back_to_front':
        return AnswerSpec(
            kind=AnswerKind.VOCABULARY, language='', canonical_answer=canonical,
            accepted_variants=(canonical,), question_direction=question_direction,
        )
    return AnswerSpec(
        kind=AnswerKind.MEANING, language='', canonical_answer=canonical,
        accepted_variants=extract_meaning_variants(canonical), question_direction=question_direction,
    )


def _deterministic_match(user_answer, spec):
    canonical_key = normalize_answer_key(
        spec.canonical_answer, normalize_kana=spec.kind == AnswerKind.READING
    )
    user_key = normalize_answer_key(user_answer, normalize_kana=spec.kind == AnswerKind.READING)
    if not user_key:
        return AnswerMatchResult(False, reason_code='empty')
    if canonical_key and user_key == canonical_key:
        return AnswerMatchResult(True, 'canonical', spec.canonical_answer, 1.0, 'canonical_match')

    if spec.kind == AnswerKind.MEANING:
        accepted = {
            normalize_answer_key(variant): variant
            for variant in spec.accepted_variants
            if normalize_answer_key(variant)
        }
        submitted_parts = extract_meaning_variants(user_answer)
        submitted_keys = [normalize_answer_key(part) for part in submitted_parts]
        if submitted_keys and all(key in accepted for key in submitted_keys):
            matched = ', '.join(accepted[key] for key in submitted_keys)
            return AnswerMatchResult(True, 'variant', matched, 1.0, 'meaning_variant')
        return AnswerMatchResult(False, reason_code='meaning_no_match')

    accepted = {
        normalize_answer_key(variant): variant
        for variant in spec.accepted_variants
        if normalize_answer_key(variant)
    }
    if user_key in accepted:
        return AnswerMatchResult(True, 'variant', accepted[user_key], 1.0, 'variant_match')

    reading_key = normalize_answer_key(user_answer, normalize_kana=True)
    readings = {
        normalize_answer_key(variant, normalize_kana=True): variant
        for variant in spec.reading_variants
        if normalize_answer_key(variant, normalize_kana=True)
    }
    if reading_key and reading_key in readings:
        return AnswerMatchResult(True, 'reading', readings[reading_key], 1.0, 'reading_match')
    return AnswerMatchResult(False, reason_code='no_match')


def _call_ai_matcher(user_answer, spec):
    from api.ai.ollama_provider import OllamaProvider

    return OllamaProvider().assess_answer_equivalence(
        user_answer=user_answer,
        canonical_answer=spec.canonical_answer,
        accepted_variants=list(spec.accepted_variants),
        language=spec.language,
    )


def _ai_cache_key(user_answer, spec):
    model = getattr(settings, 'ANSWER_MATCH_AI_MODEL', 'qwen3.5:4b')
    user_hash = hashlib.sha256(normalize_answer_key(user_answer).encode('utf-8')).hexdigest()
    raw = f'{MATCHING_RULES_VERSION}:{spec.fingerprint()}:{user_hash}:{model}'
    return 'answer-match:' + hashlib.sha256(raw.encode('utf-8')).hexdigest()


def match_answer(user_answer, spec):
    deterministic = _deterministic_match(user_answer, spec)
    if deterministic.is_correct:
        return deterministic
    ai_mode = getattr(settings, 'ANSWER_MATCH_MODE', 'deterministic')
    if (
        spec.kind != AnswerKind.MEANING
        or not getattr(settings, 'ANSWER_MATCH_AI_ENABLED', False)
        or ai_mode not in {'hybrid', 'ai'}
    ):
        return deterministic
    if len(extract_meaning_variants(user_answer)) != 1:
        return deterministic

    cache_enabled = getattr(settings, 'ANSWER_MATCH_AI_CACHE_ENABLED', True)
    cache_key = _ai_cache_key(user_answer, spec)
    payload = cache.get(cache_key) if cache_enabled else None
    if payload is None:
        try:
            payload = _call_ai_matcher(user_answer, spec)
        except Exception:
            return AnswerMatchResult(False, reason_code='ai_unavailable')
        if cache_enabled and isinstance(payload, dict):
            cache.set(
                cache_key,
                {
                    key: payload.get(key)
                    for key in ('equivalent', 'confidence', 'relation', 'matched_variant', 'reason_code')
                },
                timeout=getattr(settings, 'ANSWER_MATCH_AI_CACHE_SECONDS', 86400),
            )
    if not isinstance(payload, dict):
        return AnswerMatchResult(False, reason_code='ai_invalid')
    confidence = float(payload.get('confidence', 0) or 0)
    accepted = (
        payload.get('equivalent') is True
        and payload.get('relation') == 'equivalent'
        and confidence >= getattr(settings, 'ANSWER_MATCH_AI_MIN_CONFIDENCE', 0.95)
    )
    if not accepted:
        return AnswerMatchResult(False, confidence=confidence, reason_code='ai_rejected')
    return AnswerMatchResult(
        True, 'ai', str(payload.get('matched_variant', '')), confidence, 'ai_equivalent'
    )


def batch_match_answers(items):
    return [match_answer(user_answer, spec) for user_answer, spec in items]
