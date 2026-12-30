import json
import base64
from io import BytesIO

import requests
from django.conf import settings

from .base import FlashcardProvider
from .exceptions import (
    AIConfigurationError,
    AIProviderConnectionError,
    AIProviderError,
    AIProviderTimeout,
    AIResponseValidationError,
)
from .schemas import normalize_flashcards
from .example_rules import EXAMPLE_EXTRACTION_RULES
from .usage import extract_openai_usage, record_ai_usage


class XkiroProvider(FlashcardProvider):
    """OpenAI-compatible provider using task-specific Xkiro models."""

    def __init__(
        self, *, api_key=None, model_name=None, vision_model=None, distractor_model=None, session=None,
    ):
        self.api_key = api_key or getattr(settings, "XKIRO_API_KEY", "")
        self.model_name = model_name or getattr(settings, "XKIRO_MODEL", "")
        self.vision_model = vision_model or getattr(settings, "XKIRO_VISION_MODEL", "")
        self.distractor_model = distractor_model or getattr(settings, "XKIRO_DISTRACTOR_MODEL", self.model_name)
        self.session = session or requests.Session()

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
        if not self.api_key:
            raise AIConfigurationError("Xkiro is not configured")
        prompt = self._build_prompt(
            front_lang,
            back_lang,
            furigana_front=furigana_front,
            furigana_back=furigana_back,
        )
        user_content = self._image_content(input_data) if is_image else (
            f"INPUT DATA:\n{str(input_data)[:20000]}"
        )
        payload = {
            "model": self.vision_model if is_image else self.model_name,
            "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": user_content}],
            "temperature": settings.XKIRO_TEMPERATURE,
            "max_tokens": settings.XKIRO_MAX_TOKENS,
            "response_format": {"type": "json_object"},
        }
        response = self._request(payload, task="vision" if is_image else "text")
        try:
            content = response.json()["choices"][0]["message"]["content"]
            parsed = content if isinstance(content, (dict, list)) else json.loads(self._strip_code_fence(content))
        except (AttributeError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise AIResponseValidationError("Xkiro returned invalid JSON") from exc
        return normalize_flashcards(parsed, skip_invalid=True)

    def generate_distractors(
        self, *, prompt, correct_answer, language, direction, difficulty, count,
        level="", part_of_speech="",
    ):
        if not self.api_key:
            raise AIConfigurationError("Xkiro is not configured")
        instruction = (
            f"Create exactly {count} plausible but certainly incorrect distractors.\n"
            f"Question: {prompt}\nCorrect answer: {correct_answer}\nLanguage: {language}\n"
            f"Direction: {direction}\nDifficulty: {difficulty}\nLevel: {level or 'unknown'}\n"
            f"Part of speech: {part_of_speech or 'unknown'}\n"
            'Return JSON only: {"distractors":[{"text":"string","confidence":0.0}]}.'
        )
        response = self._request({
            "model": self.distractor_model,
            "messages": [{"role": "user", "content": instruction}],
            "temperature": 0.35,
            "max_tokens": settings.XKIRO_MAX_TOKENS,
            "response_format": {"type": "json_object"},
        }, task="distractor")
        try:
            content = response.json()["choices"][0]["message"]["content"]
            parsed = json.loads(self._strip_code_fence(content))
            items = parsed.get("distractors", [])
            if not isinstance(items, list):
                raise TypeError
            return [item for item in items if isinstance(item, dict)]
        except (AttributeError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise AIResponseValidationError("Xkiro returned invalid distractor JSON") from exc

    def _request(self, payload, *, task):
        try:
            response = self.session.post(
                f"{settings.XKIRO_BASE_URL.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                json=payload,
                timeout=settings.XKIRO_TIMEOUT_SECONDS,
            )
            if response.status_code >= 400:
                raise AIProviderError(f"Xkiro request failed ({response.status_code})")
            try:
                body = response.json()
            except (AttributeError, TypeError, ValueError):
                body = {}
            record_ai_usage(
                provider="Xkiro",
                model=payload.get("model"),
                task=task,
                usage=extract_openai_usage(body),
            )
            return response
        except requests.Timeout as exc:
            raise AIProviderTimeout("Xkiro request timed out") from exc
        except requests.RequestException as exc:
            raise AIProviderConnectionError("Could not connect to Xkiro") from exc

    @staticmethod
    def _image_content(image):
        buffer = BytesIO()
        try:
            image.save(buffer, format="PNG")
        except (AttributeError, OSError, ValueError) as exc:
            raise AIConfigurationError("Xkiro image input is invalid") from exc
        encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
        return [
            {"type": "text", "text": "Extract vocabulary and learning content from this image."},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{encoded}"}},
        ]

    @staticmethod
    def _strip_code_fence(value):
        text = value.strip()
        if text.startswith("```"):
            lines = text.splitlines()[1:]
            if lines and lines[-1].strip().startswith("```"):
                lines.pop()
            return "\n".join(lines).strip()
        return text

    @staticmethod
    def _build_prompt(front_lang, back_lang, *, furigana_front, furigana_back):
        reading_rule = "Provide reading in Hiragana only." if furigana_front else "Use an empty reading when unavailable."
        return f"""You are a flashcard generator. Extract vocabulary from the input.
Front language: {front_lang}
Back language: {back_lang}
Rules: front is the term only; reading is Hiragana only; back is a short meaning in {back_lang};
{EXAMPLE_EXTRACTION_RULES} {reading_rule}
Return JSON only with this schema:
{{\"cards\":[{{\"front\":\"string\",\"reading\":\"string\",\"back\":\"string\",\"examples\":[{{\"sentence\":\"string\",\"translation\":\"string\"}}]}}]}}"""
