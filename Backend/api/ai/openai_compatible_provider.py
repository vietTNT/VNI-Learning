import base64
import json
from io import BytesIO

import requests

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


class OpenAICompatibleProvider(FlashcardProvider):
    """Configurable provider for OpenAI-compatible hosted APIs."""

    def __init__(
        self,
        *,
        provider_name,
        api_key,
        base_url,
        model_name,
        vision_model,
        distractor_model,
        timeout,
        max_tokens,
        temperature,
        session=None,
    ):
        self.provider_name = provider_name
        self.api_key = api_key
        self.base_url = base_url
        self.model_name = model_name
        self.vision_model = vision_model
        self.distractor_model = distractor_model
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.temperature = temperature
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
        self._require_key()
        prompt = self._build_prompt(
            front_lang,
            back_lang,
            furigana_front=furigana_front,
            furigana_back=furigana_back,
        )
        content = self._image_content(input_data) if is_image else (
            f"INPUT DATA:\n{str(input_data)[:20000]}"
        )
        response = self._request({
            "model": self.vision_model if is_image else self.model_name,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": content},
            ],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "response_format": {"type": "json_object"},
        }, task="vision" if is_image else "text")
        try:
            message = response.json()["choices"][0]["message"]
            content = message.get("content") or ""
            parsed = content if isinstance(content, (dict, list)) else json.loads(
                self._strip_code_fence(content)
            )
        except (AttributeError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise AIResponseValidationError(
                f"{self.provider_name} returned invalid JSON"
            ) from exc
        cards = normalize_flashcards(parsed, skip_invalid=True)
        if not cards:
            raise AIResponseValidationError(
                f"{self.provider_name} returned no valid flashcards"
            )
        return cards

    def generate_distractors(
        self,
        *,
        prompt,
        correct_answer,
        language,
        direction,
        difficulty,
        count,
        level="",
        part_of_speech="",
    ):
        self._require_key()
        instruction = (
            f"Create exactly {count} plausible but certainly incorrect distractors.\n"
            f"Question: {prompt}\nCorrect answer: {correct_answer}\n"
            f"Language: {language}\nDirection: {direction}\nDifficulty: {difficulty}\n"
            f"Level: {level or 'unknown'}\nPart of speech: {part_of_speech or 'unknown'}\n"
            'Return JSON only: {"distractors":[{"text":"string","confidence":0.0}]}'
        )
        response = self._request({
            "model": self.distractor_model or self.model_name,
            "messages": [{"role": "user", "content": instruction}],
            "temperature": min(0.35, max(0.0, self.temperature + 0.1)),
            "max_tokens": self.max_tokens,
            "response_format": {"type": "json_object"},
        }, task="distractor")
        try:
            message = response.json()["choices"][0]["message"]
            content = message.get("content") or ""
            parsed = json.loads(self._strip_code_fence(content))
            items = parsed.get("distractors", [])
            if not isinstance(items, list):
                raise TypeError
            return [item for item in items if isinstance(item, dict)]
        except (AttributeError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise AIResponseValidationError(
                f"{self.provider_name} returned invalid distractor JSON"
            ) from exc

    def _require_key(self):
        if not self.api_key:
            raise AIConfigurationError(f"{self.provider_name} is not configured")

    def _request(self, payload, *, task):
        try:
            response = self.session.post(
                f"{self.base_url.rstrip('/')}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=self.timeout,
            )
            if response.status_code >= 400:
                raise AIProviderError(
                    f"{self.provider_name} request failed ({response.status_code})"
                )
            try:
                body = response.json()
            except (AttributeError, TypeError, ValueError):
                body = {}
            record_ai_usage(
                provider=self.provider_name,
                model=payload.get("model"),
                task=task,
                usage=extract_openai_usage(body),
            )
            return response
        except requests.Timeout as exc:
            raise AIProviderTimeout(
                f"{self.provider_name} request timed out"
            ) from exc
        except requests.RequestException as exc:
            raise AIProviderConnectionError(
                f"Could not connect to {self.provider_name}"
            ) from exc

    @staticmethod
    def _image_content(image):
        buffer = BytesIO()
        try:
            image.save(buffer, format="PNG")
        except (AttributeError, OSError, ValueError) as exc:
            raise AIConfigurationError("Image input is invalid") from exc
        encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
        return [
            {"type": "text", "text": "Extract vocabulary and learning content from this image."},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{encoded}"}},
        ]

    @staticmethod
    def _strip_code_fence(value):
        text = str(value or "").strip()
        if text.startswith("```"):
            lines = text.splitlines()[1:]
            if lines and lines[-1].strip().startswith("```"):
                lines.pop()
            return "\n".join(lines).strip()
        return text

    @staticmethod
    def _build_prompt(front_lang, back_lang, *, furigana_front, furigana_back):
        reading_rule = (
            "Provide reading in Hiragana only."
            if furigana_front else "Use an empty reading when unavailable."
        )
        return f"""You are a flashcard generator. Extract vocabulary from the input.
Front language: {front_lang}
Back language: {back_lang}
Rules: front is the term only; reading is Hiragana only; back is a short meaning in {back_lang};
{EXAMPLE_EXTRACTION_RULES} {reading_rule}
Return JSON only with this schema:
{{"cards":[{{"front":"string","reading":"string","back":"string","examples":[{{"sentence":"string","translation":"string"}}]}}]}}"""
