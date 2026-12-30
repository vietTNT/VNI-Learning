import io
import json
import logging
from unittest.mock import patch

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from api.models import Card, Deck, User


class DeckQueryPerformanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username="query-user", password="safe-test-password")
        for index in range(15):
            deck = Deck.objects.create(
                user=cls.user,
                title=f"Deck {index}",
                is_public=index % 2 == 0,
            )
            Card.objects.bulk_create(
                [
                    Card(deck=deck, front_content=f"Front {card}", back_content=f"Back {card}")
                    for card in range(3)
                ]
            )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_personal_deck_list_is_paginated_without_nested_cards_or_n_plus_one(self):
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get("/api/my-decks/")

        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(queries), 2)
        self.assertEqual(response.data["count"], 15)
        self.assertLessEqual(len(response.data["results"]), 12)
        self.assertNotIn("cards", response.data["results"][0])
        self.assertEqual(response.data["results"][0]["card_count"], 3)

    def test_community_deck_list_has_constant_query_count(self):
        self.client.force_authenticate(user=None)

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get("/api/community-decks/")

        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(queries), 2)
        self.assertIn("results", response.data)

    def test_deck_detail_prefetches_author_and_cards(self):
        deck = Deck.objects.filter(user=self.user).first()

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(f"/api/decks/{deck.pk}/")

        self.assertEqual(response.status_code, 200)
        # Deck, cards, and normalized card examples must each be fetched in one
        # bounded query; this guards against per-card example queries.
        self.assertLessEqual(len(queries), 3)
        self.assertEqual(len(response.data["cards"]), 3)


class AIConcurrencyGuardTests(TestCase):
    def test_rejects_work_when_all_ai_slots_are_busy(self):
        from api.services.ai_guard import AIConcurrencyGate, AIConcurrencyLimitError

        gate = AIConcurrencyGate(limit=1)

        with gate.slot(timeout=0):
            with self.assertRaises(AIConcurrencyLimitError):
                with gate.slot(timeout=0):
                    pass

    def test_releases_slot_after_failure(self):
        from api.services.ai_guard import AIConcurrencyGate

        gate = AIConcurrencyGate(limit=1)

        with self.assertRaises(RuntimeError):
            with gate.slot(timeout=0):
                raise RuntimeError("provider failed")

        with gate.slot(timeout=0):
            pass


class AIRequestProtectionTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            username="protected-ai-user", password="safe-test-password"
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def tearDown(self):
        cache.clear()

    @patch("api.views.generate_flashcards")
    @patch("api.views.ai_request_slot")
    def test_busy_ai_returns_stable_503_without_calling_provider(self, slot, generate):
        from api.services.ai_guard import AIConcurrencyLimitError

        slot.side_effect = AIConcurrencyLimitError("busy")
        response = self.client.post(
            "/api/decks/create-ai/",
            {
                "title": "Busy",
                "files": [
                    SimpleUploadedFile(
                        "notes.txt", b"hello", content_type="text/plain"
                    )
                ],
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data, {"error": "AI service is busy", "code": "ai_busy"})
        generate.assert_not_called()
        self.assertFalse(Deck.objects.exists())

    @override_settings(AI_RATE_LIMIT="1/min")
    @patch("api.views.generate_flashcards")
    def test_ai_endpoint_enforces_user_quota(self, generate):
        generate.return_value = [{"front": "A", "back": "B"}]

        def request():
            return self.client.post(
                "/api/decks/create-ai/",
                {
                    "title": "Quota",
                    "front_lang": "English",
                    "back_lang": "Vietnamese",
                    "files": [
                        SimpleUploadedFile(
                            "notes.txt", b"hello", content_type="text/plain"
                        )
                    ],
                },
                format="multipart",
            )

        self.assertEqual(request().status_code, 201)
        self.assertEqual(request().status_code, 429)


class StructuredLoggingTests(TestCase):
    def test_distractor_provider_telemetry_is_routed_through_safe_json(self):
        from django.conf import settings

        for logger_name in (
            'api.ai',
            'api.services.distractor_resolver',
            'api.services.reading_distractors',
        ):
            logger_config = settings.LOGGING['loggers'][logger_name]
            self.assertEqual(logger_config['handlers'], ['console'])
            self.assertEqual(logger_config['level'], 'INFO')
            self.assertFalse(logger_config['propagate'])

    def test_formatter_redacts_secrets_tokens_and_document_content(self):
        from backend_NQN.logging_utils import SafeJsonFormatter

        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(SafeJsonFormatter())
        logger = logging.getLogger("safe-logging-test")
        logger.handlers = [handler]
        logger.propagate = False
        logger.setLevel(logging.INFO)

        logger.info(
            "request_event",
            extra={
                "event_data": {
                    "token": "secret-token-value",
                    "password": "secret-password-value",
                    "document": "private-document-content",
                    "path": "/api/decks/",
                }
            },
        )

        payload = json.loads(stream.getvalue())
        output = stream.getvalue()
        self.assertEqual(payload["data"]["token"], "[REDACTED]")
        self.assertNotIn("secret-token-value", output)
        self.assertNotIn("secret-password-value", output)
        self.assertNotIn("private-document-content", output)
        self.assertEqual(payload["data"]["path"], "/api/decks/")
