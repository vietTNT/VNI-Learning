import base64
import json
from io import BytesIO

import requests
from django.conf import settings

from .base import FlashcardProvider
from .exceptions import (
    AIConfigurationError,
    AIModelNotFound,
    AIProviderConnectionError,
    AIProviderError,
    AIProviderTimeout,
    AIResponseValidationError,
)
from .schemas import normalize_flashcards
from .example_rules import EXAMPLE_EXTRACTION_RULES
from .usage import extract_ollama_usage, record_ai_usage


HIRAGANA_REFERENCE = (
    "Basic gojuon rows: あいうえお / かきくけこ / さしすせそ / "
    "たちつてと / なにぬねの / はひふへほ / まみむめも / やゆよ / "
    "らりるれろ / わをん. Dakuten and handakuten rows: がぎぐげご / "
    "ざじずぜぞ / だぢづでど / ばびぶべぼ / ぱぴぷぺぽ."
)
KATAKANA_REFERENCE = (
    "Katakana equivalents: アイウエオ / カキクケコ / サシスセソ / タチツテト / "
    "ナニヌネノ / ハヒフヘホ / マミムメモ / ヤユヨ / ラリルレロ / ワヲン."
)


FLASHCARD_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "cards": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "front": {"type": "string"},
                    "reading": {"type": "string"},
                    "back": {"type": "string"},
                    "examples": {"type": "array", "maxItems": 20, "items": {
                        "type": "object", "properties": {"sentence": {"type": "string"}, "translation": {"type": "string"}},
                        "required": ["sentence", "translation"], "additionalProperties": False,
                    }},
                },
                "required": ["front", "reading", "back", "examples"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["cards"],
    "additionalProperties": False,
}

DISTRACTOR_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "distractors": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "level": {"type": "string"},
                    "part_of_speech": {"type": "string"},
                    "reason_incorrect": {"type": "string"},
                    "confidence": {"type": "number"},
                },
                "required": ["text", "level", "part_of_speech", "reason_incorrect", "confidence"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["distractors"],
    "additionalProperties": False,
}

ANSWER_MATCH_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "relation": {
            "type": "string",
            "enum": ["equivalent", "related", "broader", "narrower", "opposite", "wrong"],
        },
        "equivalent": {"type": "boolean"},
        "confidence": {"type": "number"},
        "matched_variant": {"type": "string"},
        "reason_code": {"type": "string"},
    },
    "required": ["relation", "equivalent", "confidence", "matched_variant", "reason_code"],
    "additionalProperties": False,
}


class OllamaProvider(FlashcardProvider):
    def __init__(self, *, model_tier="fast", model_overrides=None, session=None):
        if model_tier not in {"fast", "quality"}:
            raise AIConfigurationError("Ollama model tier must be fast or quality")
        self.model_tier = model_tier
        self.model_overrides = dict(model_overrides or {})
        self.session = session or requests.Session()

    @property
    def model_name(self):
        override = self.model_overrides.get(self.model_tier)
        if isinstance(override, str) and override.strip():
            return override.strip()
        if self.model_tier == "quality":
            return settings.OLLAMA_QUALITY_MODEL
        return settings.OLLAMA_FAST_MODEL

    @property
    def distractor_model(self):
        override = self.model_overrides.get('distractor')
        return override.strip() if isinstance(override, str) and override.strip() else getattr(
            settings, 'DISTRACTOR_MODEL', self.model_name,
        )

    @property
    def answer_match_model(self):
        override = self.model_overrides.get('answer_match')
        return override.strip() if isinstance(override, str) and override.strip() else getattr(
            settings, 'ANSWER_MATCH_AI_MODEL', self.model_name,
        )

    def generate_flashcards(
        self,
        input_data,
        front_lang,
        back_lang,
        *,
        is_image=False,
        furigana_front=False,
        furigana_back=False,
    ):
        prompt = self._build_prompt(
            input_data,
            front_lang,
            back_lang,
            furigana_front=furigana_front,
            furigana_back=furigana_back,
        )
        payload = {
            "model": self.model_name,
            "prompt": prompt,
            "stream": False,
            "think": False,
            "format": FLASHCARD_JSON_SCHEMA,
            "options": {
                "num_ctx": settings.OLLAMA_NUM_CTX,
                "temperature": settings.OLLAMA_TEMPERATURE,
            },
        }
        if is_image:
            image_buffer = BytesIO()
            try:
                input_data.save(image_buffer, format="PNG")
            except (AttributeError, OSError, ValueError) as exc:
                raise AIConfigurationError("Ollama image input is invalid") from exc
            payload["images"] = [base64.b64encode(image_buffer.getvalue()).decode("ascii")]

        response = self._request(
            "post",
            "/api/generate",
            timeout=settings.OLLAMA_TIMEOUT_SECONDS,
            json=payload,
            task="vision" if is_image else "text",
        )
        try:
            body = response.json()
            raw_payload = body.get("response") or body.get("thinking")
            if not raw_payload:
                raise ValueError("Ollama returned no generated content")
            parsed = raw_payload if isinstance(raw_payload, (dict, list)) else json.loads(raw_payload)
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise AIResponseValidationError("Ollama returned invalid JSON") from exc

        return normalize_flashcards(parsed, skip_invalid=True)

    def health(self):
        response = self._request(
            "get",
            "/api/tags",
            timeout=min(settings.OLLAMA_TIMEOUT_SECONDS, 5),
        )
        try:
            models = [item.get("name", "") for item in response.json().get("models", [])]
        except (AttributeError, TypeError, ValueError) as exc:
            raise AIResponseValidationError("Ollama health response is invalid") from exc
        return {"available": True, "models": [name for name in models if name]}

    def generate_distractors(
        self, *, prompt, correct_answer, language, direction, difficulty, count,
        level='', part_of_speech='',
    ):
        instruction = (
            "Create plausible but certainly incorrect flashcard distractors. "
            "Never include the correct answer, synonyms that could also be correct, explanations, labels, or markdown. "
            f"Question: {prompt}\nCorrect answer: {correct_answer}\nLanguage: {language}\n"
            f"Direction: {direction}\nDifficulty: {difficulty}\nLevel: {level or 'unknown'}\n"
            f"Part of speech: {part_of_speech or 'unknown'}\nRequired distractors: {count}. "
            "Return only the requested JSON schema."
        )
        if str(language or '').casefold() == 'japanese':
            instruction += (
                f" For Japanese reading questions, use these kana references: {HIRAGANA_REFERENCE} {KATAKANA_REFERENCE} "
                "Return only Hiragana. Keep the exact same mora count and the exact same final kana as the correct reading "
                "(for example, ひく may use しく/みく/にく, but never a distractor ending in ぐ). "
                "Change earlier morae within plausible kana families. Before returning, identify every valid reading of the exact Kanji "
                "and exclude all of them; a distractor must be wrong for this exact Kanji, not merely uncommon."
            )
        response = self._request(
            "post",
            "/api/generate",
            timeout=getattr(
                settings,
                'DISTRACTOR_OLLAMA_TIMEOUT_SECONDS',
                getattr(settings, 'DISTRACTOR_AI_TIMEOUT_SECONDS', 60),
            ),
            json={
                "model": self.distractor_model,
                "prompt": instruction,
                "stream": False,
                "think": False,
                "format": DISTRACTOR_JSON_SCHEMA,
                "options": {"num_ctx": settings.OLLAMA_NUM_CTX, "temperature": 0.35},
            },
            task="distractor",
        )
        try:
            raw = response.json().get('response')
            parsed = raw if isinstance(raw, dict) else json.loads(raw)
            items = parsed.get('distractors', [])
        except (AttributeError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise AIResponseValidationError('Ollama returned invalid distractor JSON') from exc
        return [item for item in items if isinstance(item, dict)]

    def assess_answer_equivalence(
        self, *, user_answer, canonical_answer, accepted_variants, language,
    ):
        instruction = (
            "Judge whether the submitted answer is exactly equivalent in meaning to one accepted dictionary answer. "
            "Reject related, broader, narrower, opposite, partially correct, misspelled, and mixed correct/incorrect answers. "
            f"Language: {language or 'unknown'}\nCanonical: {canonical_answer}\n"
            f"Accepted variants: {json.dumps(accepted_variants, ensure_ascii=False)}\n"
            f"Submitted answer: {user_answer}\nReturn only the requested JSON schema."
        )
        response = self._request(
            "post",
            "/api/generate",
            timeout=getattr(settings, 'ANSWER_MATCH_AI_TIMEOUT_SECONDS', 10),
            json={
                "model": self.answer_match_model,
                "prompt": instruction,
                "stream": False,
                "think": False,
                "format": ANSWER_MATCH_JSON_SCHEMA,
                "options": {"num_ctx": settings.OLLAMA_NUM_CTX, "temperature": 0},
            },
            task="answer_match",
        )
        try:
            raw = response.json().get('response')
            parsed = raw if isinstance(raw, dict) else json.loads(raw)
        except (AttributeError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise AIResponseValidationError('Ollama returned invalid answer match JSON') from exc
        if not isinstance(parsed, dict):
            raise AIResponseValidationError('Ollama returned invalid answer match payload')
        return parsed

    def _request(self, method, path, *, timeout, task=None, **kwargs):
        url = f"{settings.OLLAMA_BASE_URL.rstrip('/')}{path}"
        try:
            response = getattr(self.session, method)(url, timeout=timeout, **kwargs)
            response.raise_for_status()
            if task:
                try:
                    body = response.json()
                except (AttributeError, TypeError, ValueError):
                    body = {}
                record_ai_usage(
                    provider="Ollama",
                    model=(kwargs.get('json') or {}).get('model'),
                    task=task,
                    usage=extract_ollama_usage(body),
                )
            return response
        except requests.Timeout as exc:
            raise AIProviderTimeout("Ollama request timed out") from exc
        except requests.ConnectionError as exc:
            raise AIProviderConnectionError("Ollama is unavailable") from exc
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 404:
                raise AIModelNotFound(f"Ollama model is unavailable: {self.model_name}") from exc
            raise AIProviderError("Ollama request failed") from exc
        except requests.RequestException as exc:
            raise AIProviderError("Ollama request failed") from exc

    @staticmethod
    def _build_prompt(
        input_data,
        front_lang,
        back_lang,
        *,
        furigana_front,
        furigana_back,
    ):
        rules = []
        if furigana_front:
            rules.append("Provide the Hiragana reading in the separate reading field.")
        furigana_rules = " ".join(rules) or "Do not add extra Furigana."
        return (
            "Extract vocabulary flashcards from the supplied content or image. "
            f"Front language: {front_lang}. Back language: {back_lang}. "
            f"{furigana_rules} Put only the vocabulary term in front. Put its reading only in reading. "
            "Put only the short dictionary meaning in back; never include an example sentence in back. "
            f"{EXAMPLE_EXTRACTION_RULES} "
            "Use an empty string for unavailable reading and an empty array for unavailable examples. Every card must have a non-empty front and back. "
            "Do not create cards from interface labels, buttons, filenames, or error messages. "
            "If no valid vocabulary pair exists, return {\"cards\":[]}. "
            "Return only the requested JSON schema.\n\n"
            f"CONTENT:\n{str(input_data)[:20000]}"
        )
