import requests
from PIL import Image
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIClient

from api.ai.base import FlashcardProvider
from api.ai.exceptions import (
    AIModelNotFound,
    AIProviderConnectionError,
    AIProviderError,
    AIProviderTimeout,
    AIResponseValidationError,
)
from api.ai.hybrid_provider import HybridProvider
from api.ai.ollama_provider import FLASHCARD_JSON_SCHEMA, OllamaProvider
from api.ai.service import get_ai_health, get_provider


def ollama_response(payload):
    response = Mock()
    response.status_code = 200
    response.json.return_value = {"response": payload}
    response.raise_for_status.return_value = None
    return response


@override_settings(
    OLLAMA_BASE_URL="http://127.0.0.1:11434",
    OLLAMA_FAST_MODEL="qwen3.5:4b",
    OLLAMA_QUALITY_MODEL="qwen3.5:9b",
    OLLAMA_NUM_CTX=8192,
    OLLAMA_TEMPERATURE=0.2,
    OLLAMA_TIMEOUT_SECONDS=17,
    DISTRACTOR_OLLAMA_TIMEOUT_SECONDS=7,
)
class OllamaProviderContractTests(SimpleTestCase):
    def build_provider(self, response_text=None, *, tier="fast"):
        session = Mock()
        session.post.return_value = ollama_response(
            response_text or '{"cards":[{"front":"Hello","back":"Xin chào"}]}'
        )
        return OllamaProvider(model_tier=tier, session=session), session

    def test_fast_model_uses_configured_url_options_and_json_schema(self):
        provider, session = self.build_provider()

        cards = provider.generate_flashcards("source", "English", "Vietnamese")

        self.assertIsInstance(provider, FlashcardProvider)
        self.assertEqual(cards, [{"front": "Hello", "reading": "", "back": "Xin chào", "example": "", "example_translation": ""}])
        _, kwargs = session.post.call_args
        self.assertEqual(session.post.call_args.args[0], "http://127.0.0.1:11434/api/generate")
        self.assertEqual(kwargs["timeout"], 17)
        self.assertEqual(kwargs["json"]["model"], "qwen3.5:4b")
        self.assertEqual(kwargs["json"]["format"], FLASHCARD_JSON_SCHEMA)
        self.assertEqual(kwargs["json"]["options"]["num_ctx"], 8192)
        self.assertEqual(kwargs["json"]["options"]["temperature"], 0.2)
        self.assertFalse(kwargs["json"]["stream"])
        self.assertFalse(kwargs["json"]["think"])

    def test_quality_model_uses_configured_quality_model(self):
        provider, session = self.build_provider(tier="quality")

        provider.generate_flashcards("source", "English", "Vietnamese")

        self.assertEqual(session.post.call_args.kwargs["json"]["model"], "qwen3.5:9b")

    def test_distractors_use_the_shorter_dedicated_timeout(self):
        provider, session = self.build_provider(
            '{"distractors":[{"text":"\u3057\u304f","confidence":0.9}]}'
        )

        items = provider.generate_distractors(
            prompt='\u5f15\u304f',
            correct_answer='\u3072\u304f',
            language='Japanese',
            direction='front_to_back',
            difficulty='very_hard',
            count=3,
        )

        self.assertEqual(items, [{'text': '\u3057\u304f', 'confidence': 0.9}])
        self.assertEqual(session.post.call_args.kwargs["timeout"], 7)

    def test_vision_model_receives_png_image_as_base64(self):
        provider, session = self.build_provider()
        image = Image.new("RGB", (2, 2), "white")

        provider.generate_flashcards(image, "Japanese", "Vietnamese", is_image=True)

        encoded_images = session.post.call_args.kwargs["json"]["images"]
        self.assertEqual(len(encoded_images), 1)
        self.assertTrue(encoded_images[0].startswith("iVBOR"))

    def test_reads_structured_output_from_thinking_for_compatible_models(self):
        provider, session = self.build_provider()
        response = Mock()
        response.status_code = 200
        response.json.return_value = {
            "response": "",
            "thinking": '{"cards":[{"front":"Hello","back":"Xin chào"}]}',
        }
        response.raise_for_status.return_value = None
        session.post.return_value = response

        cards = provider.generate_flashcards("source", "English", "Vietnamese")

        self.assertEqual(cards, [{"front": "Hello", "reading": "", "back": "Xin chào", "example": "", "example_translation": ""}])

    def test_prompt_requires_complete_vocabulary_pairs(self):
        prompt = OllamaProvider._build_prompt(
            "source",
            "Japanese",
            "Vietnamese",
            furigana_front=False,
            furigana_back=False,
        )

        self.assertIn("non-empty front and back", prompt)
        self.assertIn('return {"cards":[]}', prompt)
        self.assertIn("Do not create cards from interface labels", prompt)

    def test_missing_card_field_is_skipped(self):
        provider, _ = self.build_provider('{"cards":[{"front":"Hello"}]}')

        self.assertEqual(
            provider.generate_flashcards("source", "English", "Vietnamese"),
            [],
        )

    def test_invalid_schema_is_rejected(self):
        provider, _ = self.build_provider('{"items":[]}')

        with self.assertRaises(AIResponseValidationError):
            provider.generate_flashcards("source", "English", "Vietnamese")

    def test_connection_refused_becomes_domain_exception(self):
        provider, session = self.build_provider()
        session.post.side_effect = requests.ConnectionError("connection refused")

        with self.assertRaises(AIProviderConnectionError):
            provider.generate_flashcards("source", "English", "Vietnamese")

    def test_timeout_becomes_domain_exception(self):
        provider, session = self.build_provider()
        session.post.side_effect = requests.Timeout("request timed out")

        with self.assertRaises(AIProviderTimeout):
            provider.generate_flashcards("source", "English", "Vietnamese")

    def test_model_not_found_becomes_domain_exception(self):
        provider, session = self.build_provider()
        error_response = Mock(status_code=404)
        session.post.side_effect = requests.HTTPError(response=error_response)

        with self.assertRaises(AIModelNotFound):
            provider.generate_flashcards("source", "English", "Vietnamese")


class HybridProviderTests(SimpleTestCase):
    def build_provider(self, *, fallback=True):
        primary = Mock(spec=FlashcardProvider)
        secondary = Mock(spec=FlashcardProvider) if fallback else None
        return HybridProvider(primary=primary, fallback=secondary), primary, secondary

    def test_falls_back_to_secondary_provider_after_primary_failure(self):
        provider, primary, fallback = self.build_provider()
        primary.generate_flashcards.side_effect = AIProviderConnectionError("offline")
        fallback.generate_flashcards.return_value = [{"front": "A", "back": "B"}]

        cards = provider.generate_flashcards("source", "English", "Vietnamese")

        self.assertEqual(cards, [{"front": "A", "back": "B"}])
        fallback.generate_flashcards.assert_called_once()

    def test_does_not_call_secondary_provider_when_primary_succeeds(self):
        provider, primary, fallback = self.build_provider()
        primary.generate_flashcards.return_value = [{"front": "A", "back": "B"}]

        cards = provider.generate_flashcards("source", "English", "Vietnamese")

        self.assertEqual(cards, [{"front": "A", "back": "B"}])
        fallback.generate_flashcards.assert_not_called()

    def test_local_only_propagates_error_without_fallback(self):
        provider, primary, _ = self.build_provider(fallback=False)
        primary.generate_flashcards.side_effect = AIProviderConnectionError("offline")

        with self.assertRaises(AIProviderConnectionError):
            provider.generate_flashcards("source", "English", "Vietnamese")


@override_settings(
    AI_PROVIDER="hybrid",
    OLLAMA_MODEL_TIER="fast",
    OLLAMA_BASE_URL="http://127.0.0.1:11434",
)
class AIRoutingAndHealthTests(SimpleTestCase):
    def test_legacy_hybrid_name_is_a_local_only_alias(self):
        provider = get_provider()

        self.assertIsInstance(provider, OllamaProvider)

    def test_fast_and_quality_modes_select_corresponding_models(self):
        fast = get_provider("fast")
        quality = get_provider("quality")

        self.assertEqual(fast.model_tier, "fast")
        self.assertEqual(quality.model_tier, "quality")

    def test_local_only_selects_ollama(self):
        provider = get_provider("local-only")

        self.assertIsInstance(provider, OllamaProvider)

    @patch("api.ai.service.OllamaProvider.health")
    def test_health_report_survives_ollama_outage(self, health):
        health.side_effect = AIProviderConnectionError("offline")

        result = get_ai_health()

        self.assertEqual(result["provider"], "hybrid")
        self.assertFalse(result["ollama"]["available"])

    @patch("api.views.get_ai_health")
    def test_health_endpoint_returns_stable_response(self, health):
        health.return_value = {
            "provider": "hybrid",
            "ollama": {"available": False},
        }

        response = APIClient().get("/api/ai/health/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["ollama"], {"available": False})
