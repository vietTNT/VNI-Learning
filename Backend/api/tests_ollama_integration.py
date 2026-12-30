import os
from unittest import skipUnless

from django.test import SimpleTestCase

from api.ai.exceptions import AIProviderError
from api.ai.ollama_provider import OllamaProvider


@skipUnless(os.getenv("RUN_OLLAMA_TESTS") == "1", "RUN_OLLAMA_TESTS is not enabled")
class OllamaIntegrationTests(SimpleTestCase):
    def setUp(self):
        self.provider = OllamaProvider(model_tier="fast")
        try:
            self.provider.health()
        except AIProviderError as exc:
            self.skipTest(f"Ollama is unavailable: {type(exc).__name__}")

    def test_health_is_available(self):
        self.assertTrue(self.provider.health()["available"])

    def test_generates_non_empty_flashcard_schema(self):
        try:
            cards = self.provider.generate_flashcards(
                "hello means xin chào",
                "English",
                "Vietnamese",
            )
        except AIProviderError as exc:
            self.skipTest(f"Ollama model is unavailable: {type(exc).__name__}")

        self.assertTrue(cards)
        self.assertTrue(cards[0]["front"])
        self.assertTrue(cards[0]["back"])

    def test_answer_equivalence_returns_structured_result(self):
        try:
            result = self.provider.assess_answer_equivalence(
                user_answer='u sầu',
                canonical_answer='buồn',
                accepted_variants=['buồn'],
                language='Vietnamese',
            )
        except AIProviderError as exc:
            self.skipTest(f"Ollama model is unavailable: {type(exc).__name__}")

        self.assertIn(result.get('relation'), {
            'equivalent', 'related', 'broader', 'narrower', 'opposite', 'wrong',
        })
        self.assertIsInstance(result.get('equivalent'), bool)
        self.assertIsInstance(result.get('confidence'), (int, float))
