from datetime import timedelta
import signal
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from api.ai.base import FlashcardProvider
from api.ai.exceptions import (
    AIProviderError,
    AIProviderTimeout,
    AIResponseValidationError,
    UnsupportedAIProvider,
)
from api.ai.schemas import normalize_flashcards
from api.ai.service import generate_flashcards, get_ai_health, get_provider
from api.models import Card, Deck, LocalAIJob, LocalAIJobUpload, User
from api.utils_ai import extract_flashcards_with_ai


class FlashcardSchemaTests(SimpleTestCase):
    def test_normalizes_target_and_legacy_response_shapes(self):
        target = {"cards": [{"front": "Hello", "back": "Xin chào"}]}
        legacy = [{"front": "Hello", "back": "Xin chào"}]

        expected = [{"front": "Hello", "reading": "", "back": "Xin chào", "example": "", "example_translation": ""}]
        self.assertEqual(normalize_flashcards(target), expected)
        self.assertEqual(normalize_flashcards(legacy), expected)

    def test_rejects_cards_missing_required_fields(self):
        with self.assertRaises(AIResponseValidationError):
            normalize_flashcards({"cards": [{"front": "Hello"}]})

    def test_tolerant_provider_mode_keeps_valid_cards(self):
        cards = normalize_flashcards(
            {"cards": [
                {"front": "", "back": "invalid"},
                {"front": "Hello", "back": "Xin chào"},
            ]},
            skip_invalid=True,
        )

        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["front"], "Hello")

    def test_rejects_non_object_response(self):
        with self.assertRaises(AIResponseValidationError):
            normalize_flashcards("not-json-data")


class AIServiceTests(SimpleTestCase):
    @override_settings(AI_PROVIDER="unknown")
    def test_rejects_unknown_provider(self):
        with self.assertRaises(UnsupportedAIProvider):
            get_provider()

    def test_service_delegates_to_selected_provider(self):
        provider = Mock(spec=FlashcardProvider)
        provider.generate_flashcards.return_value = [{"front": "A", "back": "B"}]

        cards = generate_flashcards("source", "English", "Vietnamese", provider=provider)

        self.assertEqual(cards, [{"front": "A", "back": "B"}])
        provider.generate_flashcards.assert_called_once_with(
            "source",
            "English",
            "Vietnamese",
            is_image=False,
            furigana_front=False,
            furigana_back=False,
        )

    @override_settings(
        AI_PROVIDER="xkiro",
        XKIRO_API_KEY="test-xkiro-key",
        XKIRO_MODEL="deepseek/deepseek-v4-flash",
        XKIRO_VISION_MODEL="xiaomi/mimo-v2.5:free",
        XKIRO_DISTRACTOR_MODEL="deepseek/deepseek-v4-flash",
    )
    def test_xkiro_health_reports_remote_task_models(self):
        health = get_ai_health()

        self.assertEqual(health["provider"], "xkiro")
        self.assertTrue(health["configured"])
        self.assertEqual(health["models"]["vision"], "xiaomi/mimo-v2.5:free")

    def test_queued_ai_worker_has_django_settings_available(self):
        from api.services import local_ai_queue

        self.assertTrue(hasattr(local_ai_queue.settings, "AI_PROVIDER"))


class LegacyUtilityCompatibilityTests(SimpleTestCase):
    @patch("api.utils_ai.generate_flashcards")
    def test_legacy_entry_point_delegates_to_provider_service(self, generate):
        generate.return_value = [{"front": "A", "back": "B"}]

        cards = extract_flashcards_with_ai("source", "English", "Vietnamese")

        self.assertEqual(cards, [{"front": "A", "back": "B"}])

    @patch("api.utils_ai.generate_flashcards")
    def test_legacy_entry_point_preserves_empty_list_on_provider_failure(self, generate):
        generate.side_effect = AIProviderError("provider failed")

        self.assertEqual(
            extract_flashcards_with_ai("source", "English", "Vietnamese"),
            [],
        )


class CreateDeckFromAICompatibilityTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="learner", password="safe-test-password")
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    @patch("api.views.generate_flashcards")
    def test_successful_provider_result_keeps_deck_and_card_contract(self, generate):
        generate.return_value = [{"front": "Hello", "back": "Xin chào"}]
        upload = SimpleUploadedFile("vocabulary.txt", b"Hello = Xin chao", content_type="text/plain")

        response = self.client.post(
            "/api/decks/create-ai/",
            {
                "title": "Starter",
                "front_lang": "Japanese",
                "back_lang": "Vietnamese",
                "level": "n3",
                "files": [upload],
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Deck.objects.count(), 1)
        self.assertEqual(Deck.objects.get().level, Deck.Level.N3)
        self.assertEqual(Card.objects.count(), 1)
        self.assertEqual(response.data["cards"][0]["front_content"], "Hello")
        generate.assert_called_once()

    @patch("api.views.generate_flashcards")
    def test_provider_failure_returns_stable_error_without_creating_deck(self, generate):
        generate.side_effect = AIProviderTimeout("provider timed out")
        upload = SimpleUploadedFile("vocabulary.txt", b"Hello", content_type="text/plain")

        response = self.client.post(
            "/api/decks/create-ai/",
            {
                "title": "Starter",
                "front_lang": "English",
                "back_lang": "Vietnamese",
                "files": [upload],
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.data, {"error": "AI provider is unavailable"})
        self.assertFalse(Deck.objects.exists())

    @patch("api.views.get_provider_for_user")
    @patch("api.views.generate_flashcards")
    def test_request_can_explicitly_queue_remote_provider_processing(self, generate, get_provider_for_user):
        provider = Mock(spec=FlashcardProvider)
        get_provider_for_user.return_value = provider
        generate.return_value = [{"front": "Hello", "back": "Xin chào"}]
        upload = SimpleUploadedFile("vocabulary.txt", b"Hello", content_type="text/plain")

        response = self.client.post(
            "/api/decks/create-ai/",
            {"title": "Queued", "front_lang": "Japanese", "back_lang": "Vietnamese", "level": "n3", "ai_provider": "queued", "files": [upload]},
            format="multipart",
        )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.data['status'], LocalAIJob.Status.QUEUED)
        job = LocalAIJob.objects.get(pk=response.data['job_id'])
        self.assertEqual(job.level, Deck.Level.N3)
        get_provider_for_user.assert_not_called()
        generate.assert_not_called()

    def test_legacy_local_only_provider_is_rejected(self):
        upload = SimpleUploadedFile("vocabulary.txt", b"Hello", content_type="text/plain")

        response = self.client.post(
            "/api/decks/create-ai/",
            {
                "title": "Legacy local",
                "front_lang": "English",
                "back_lang": "Vietnamese",
                "ai_provider": "local-only",
                "files": [upload],
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["code"], "invalid_ai_provider")

    @patch("api.services.local_ai_queue.get_provider")
    @patch("api.services.local_ai_queue.generate_flashcards")
    @patch("api.services.local_ai_queue.process_uploads")
    def test_queued_japanese_level_is_persisted_on_the_completed_deck(
        self, process_uploads, generate_flashcards, get_provider
    ):
        from api.services.local_ai_queue import process_next_local_ai_job

        job = LocalAIJob.objects.create(
            user=self.user,
            title="N3 vocabulary",
            front_lang="Japanese",
            back_lang="Vietnamese",
            level=Deck.Level.N3,
            furigana_back=True,
        )
        process_uploads.return_value = SimpleNamespace(images=[], text_chunks=["term"])
        generate_flashcards.return_value = [{"front": "term", "back": "meaning", "reading": "reading"}]

        self.assertTrue(process_next_local_ai_job())

        job.refresh_from_db()
        self.assertEqual(job.status, LocalAIJob.Status.SUCCEEDED)
        self.assertEqual(job.deck.level, Deck.Level.N3)
        generate_flashcards.assert_called_once_with(
            "term",
            "Japanese",
            "Vietnamese",
            furigana_front=False,
            furigana_back=True,
            provider=get_provider.return_value,
        )

    @patch("api.services.local_ai_queue.get_provider")
    @patch("api.services.local_ai_queue.generate_flashcards")
    def test_worker_preserves_mime_type_for_persisted_uploads(
        self, generate_flashcards, get_provider
    ):
        from api.services.local_ai_queue import process_next_local_ai_job

        job = LocalAIJob.objects.create(
            user=self.user,
            title="Queued upload",
            front_lang="Japanese",
            back_lang="Vietnamese",
            level=Deck.Level.N5,
        )
        LocalAIJobUpload.objects.create(
            job=job,
            file=SimpleUploadedFile(
                "vocabulary.txt",
                "猫 - con mèo".encode(),
                content_type="text/plain",
            ),
            original_name="vocabulary.txt",
        )
        generate_flashcards.return_value = [
            {"front": "猫", "back": "con mèo", "reading": "ねこ"},
        ]

        self.assertTrue(process_next_local_ai_job())

        job.refresh_from_db()
        self.assertEqual(job.status, LocalAIJob.Status.SUCCEEDED)
        self.assertEqual(job.deck.cards.count(), 1)
        generate_flashcards.assert_called_once_with(
            "猫 - con mèo",
            "Japanese",
            "Vietnamese",
            furigana_front=False,
            furigana_back=False,
            provider=get_provider.return_value,
        )

    @override_settings(AI_JOB_LEASE_SECONDS=60, AI_JOB_MAX_ATTEMPTS=3)
    @patch("api.services.local_ai_queue.get_provider")
    @patch("api.services.local_ai_queue.generate_flashcards")
    @patch("api.services.local_ai_queue.process_uploads")
    def test_worker_reclaims_an_expired_remote_ai_job(
        self, process_uploads, generate_flashcards, get_provider
    ):
        from api.services.local_ai_queue import process_next_local_ai_job

        job = LocalAIJob.objects.create(
            user=self.user,
            title="Recover me",
            front_lang="English",
            back_lang="Vietnamese",
            status=LocalAIJob.Status.RUNNING,
            attempt_count=1,
            started_at=timezone.now() - timedelta(minutes=10),
            heartbeat_at=timezone.now() - timedelta(minutes=10),
        )
        process_uploads.return_value = SimpleNamespace(images=[], text_chunks=["term"])
        generate_flashcards.return_value = [{"front": "term", "back": "meaning"}]

        self.assertTrue(process_next_local_ai_job())

        job.refresh_from_db()
        self.assertEqual(job.status, LocalAIJob.Status.SUCCEEDED)
        self.assertEqual(job.attempt_count, 2)
        self.assertIsNone(job.claim_token)

    @override_settings(AI_JOB_LEASE_SECONDS=60, AI_JOB_MAX_ATTEMPTS=3)
    def test_worker_fails_an_expired_job_at_the_retry_limit(self):
        from api.services.local_ai_queue import process_next_local_ai_job

        job = LocalAIJob.objects.create(
            user=self.user,
            title="Retry exhausted",
            front_lang="English",
            back_lang="Vietnamese",
            status=LocalAIJob.Status.RUNNING,
            attempt_count=3,
            started_at=timezone.now() - timedelta(minutes=10),
            heartbeat_at=timezone.now() - timedelta(minutes=10),
        )

        self.assertFalse(process_next_local_ai_job())

        job.refresh_from_db()
        self.assertEqual(job.status, LocalAIJob.Status.FAILED)
        self.assertEqual(job.error_code, "lease_expired_retry_limit")

    @patch("api.management.commands.process_ai_jobs.requeue_active_ai_job")
    @patch("api.management.commands.process_ai_jobs.signal.signal")
    @patch("api.management.commands.process_ai_jobs.process_next_local_ai_job")
    def test_sigterm_immediately_requeues_the_active_claim(
        self, process_next, register_signal, requeue_active
    ):
        handlers = {}

        def capture_handler(signal_number, handler):
            handlers[signal_number] = handler
            return Mock()

        def simulate_blocking_call_interrupted_by_sigterm():
            handlers[signal.SIGTERM](signal.SIGTERM, None)
            return False

        register_signal.side_effect = capture_handler
        process_next.side_effect = simulate_blocking_call_interrupted_by_sigterm

        call_command("process_ai_jobs", once=True)

        requeue_active.assert_called_once_with()

    def test_rejects_unknown_requested_provider(self):
        upload = SimpleUploadedFile("vocabulary.txt", b"Hello", content_type="text/plain")
        response = self.client.post(
            "/api/decks/create-ai/",
            {"title": "Invalid", "front_lang": "English", "back_lang": "Vietnamese", "ai_provider": "unknown", "files": [upload]},
            format="multipart",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["code"], "invalid_ai_provider")
