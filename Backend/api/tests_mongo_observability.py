from unittest.mock import Mock, patch

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from api.ai.base import FlashcardProvider
from api.ai.exceptions import AIProviderError
from api.ai.service import generate_flashcards
from api.mongo_observability import MongoAIEventStore


class FakeMongoCollection:
    def __init__(self):
        self.indexes = []
        self.documents = []

    def create_index(self, *args, **kwargs):
        self.indexes.append((args, kwargs))

    def insert_one(self, document):
        self.documents.append(document)


class FakeMongoDatabase:
    def __init__(self, collection):
        self.collection = collection

    def __getitem__(self, name):
        self.collection_name = name
        return self.collection


class FakeMongoClient:
    def __init__(self, database):
        self.database = database
        self.databases = []

    def __getitem__(self, name):
        self.databases.append(name)
        return self.database


class SuccessfulProvider(FlashcardProvider):
    provider_name = "test-provider"

    def generate_flashcards(self, *args, **kwargs):
        return [
            {
                "front": "secret generated front",
                "back": "secret generated back",
            }
        ]


class FailingProvider(FlashcardProvider):
    provider_name = "test-provider"

    def generate_flashcards(self, *args, **kwargs):
        raise AIProviderError("provider secret failure detail")


class MongoAIEventStoreTests(SimpleTestCase):
    def test_test_settings_never_connect_to_mongodb(self):
        self.assertFalse(settings.MONGODB_AI_EVENTS_ENABLED)
        self.assertEqual(settings.MONGODB_URI, "")

    @override_settings(MONGODB_AI_EVENTS_ENABLED=False, MONGODB_URI="")
    def test_disabled_store_does_not_create_a_client(self):
        client_factory = Mock()
        store = MongoAIEventStore(client_factory=client_factory)

        written = store.record_flashcard_generation(
            provider_name="test-provider",
            input_characters=len("sensitive source text"),
            front_lang="English",
            back_lang="Vietnamese",
            is_image=False,
            furigana_front=False,
            furigana_back=False,
            card_count=1,
            elapsed_ms=12,
        )

        self.assertFalse(written)
        client_factory.assert_not_called()

    @override_settings(
        MONGODB_AI_EVENTS_ENABLED=True,
        MONGODB_URI="mongodb://mongo.example.test:27017",
        MONGODB_DATABASE="flashcard_observability",
        MONGODB_AI_EVENT_COLLECTION="ai_generation_events",
        MONGODB_SERVER_SELECTION_TIMEOUT_MS=750,
        MONGODB_AI_EVENT_TTL_SECONDS=3600,
    )
    def test_store_writes_sanitized_success_event_and_ttl_index(self):
        collection = FakeMongoCollection()
        database = FakeMongoDatabase(collection)
        client = FakeMongoClient(database)
        client_factory = Mock(return_value=client)
        store = MongoAIEventStore(client_factory=client_factory)

        written = store.record_flashcard_generation(
            provider_name="test-provider",
            input_characters=len("sensitive source text"),
            front_lang="English",
            back_lang="Vietnamese",
            is_image=False,
            furigana_front=True,
            furigana_back=False,
            card_count=2,
            elapsed_ms=12,
            provider_trace=[
                {
                    "provider": "test-provider",
                    "order": 1,
                    "status": "succeeded",
                    "http_success": True,
                    "parse_success": True,
                    "candidate_count": 2,
                    "unexpected": "must not persist",
                }
            ],
        )

        self.assertTrue(written)
        self.assertEqual(client.databases, ["flashcard_observability"])
        self.assertEqual(database.collection_name, "ai_generation_events")
        self.assertEqual(len(collection.documents), 1)
        event = collection.documents[0]
        self.assertEqual(event["event_type"], "flashcard_generation")
        self.assertEqual(event["request"]["input_characters"], len("sensitive source text"))
        self.assertEqual(event["response"], {"status": "succeeded", "card_count": 2})
        self.assertEqual(event["provider"]["attempts"][0]["provider"], "test-provider")
        self.assertNotIn("unexpected", event["provider"]["attempts"][0])
        self.assertNotIn("sensitive source text", str(event))
        self.assertNotIn("secret generated front", str(event))
        self.assertEqual(
            collection.indexes,
            [(("created_at",), {"expireAfterSeconds": 3600})],
        )

    @override_settings(
        MONGODB_AI_EVENTS_ENABLED=True,
        MONGODB_URI="mongodb://mongo.example.test:27017",
        MONGODB_DATABASE="flashcard_observability",
        MONGODB_AI_EVENT_COLLECTION="ai_generation_events",
    )
    def test_store_failure_never_breaks_flashcard_generation(self):
        collection = FakeMongoCollection()
        collection.insert_one = Mock(side_effect=RuntimeError("mongo unavailable"))
        store = MongoAIEventStore(
            client_factory=Mock(return_value=FakeMongoClient(FakeMongoDatabase(collection)))
        )

        with self.assertLogs("api.mongo_observability", level="WARNING") as logs:
            written = store.record_flashcard_generation(
                provider_name="test-provider",
                input_characters=len("sensitive source text"),
                front_lang="English",
                back_lang="Vietnamese",
                is_image=False,
                furigana_front=False,
                furigana_back=False,
                card_count=1,
                elapsed_ms=12,
            )

        self.assertFalse(written)
        self.assertNotIn("mongo unavailable", "\n".join(logs.output))


class MongoAIEventIntegrationTests(SimpleTestCase):
    def test_successful_generation_records_only_metadata(self):
        store = Mock()
        provider = SuccessfulProvider()

        with patch("api.ai.service.record_flashcard_generation", store):
            cards = generate_flashcards(
                "sensitive source text",
                "English",
                "Vietnamese",
                provider=provider,
            )

        self.assertEqual(len(cards), 1)
        store.assert_called_once()
        event = store.call_args.kwargs
        self.assertEqual(event["input_characters"], len("sensitive source text"))
        self.assertEqual(event["card_count"], 1)
        self.assertNotIn("sensitive source text", str(event))
        self.assertNotIn("secret generated front", str(event))

    def test_failed_generation_records_only_error_type(self):
        store = Mock()

        with patch("api.ai.service.record_flashcard_generation", store):
            with self.assertRaises(AIProviderError):
                generate_flashcards(
                    "sensitive source text",
                    "English",
                    "Vietnamese",
                    provider=FailingProvider(),
                )

        event = store.call_args.kwargs
        self.assertEqual(event["status"], "failed")
        self.assertEqual(event["error_type"], "AIProviderError")
        self.assertNotIn("provider secret failure detail", str(event))
