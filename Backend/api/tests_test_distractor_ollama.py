import os
from unittest import skipUnless

from django.test import SimpleTestCase

from api.services.test_mode import generate_ollama_distractors


@skipUnless(os.getenv('RUN_OLLAMA_TESTS') == '1', 'Set RUN_OLLAMA_TESTS=1 to run live Ollama tests.')
class LiveDistractorOllamaTests(SimpleTestCase):
    def test_local_model_returns_requested_distractor_shape(self):
        values = generate_ollama_distractors(
            prompt='猫',
            correct_answer='mèo',
            language='Vietnamese',
            direction='front_to_back',
            difficulty='hard',
            count=2,
        )
        self.assertGreaterEqual(len(values), 1)
        self.assertTrue(all(isinstance(value, str) and value.strip() for value in values))
