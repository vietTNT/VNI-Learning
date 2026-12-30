"""Optional, privacy-preserving MongoDB storage for AI generation telemetry.

MySQL remains the system of record for all user, learning, and queue data.
This module intentionally stores only bounded operational metadata; it never
receives prompts, generated card text, files, credentials, or exception text.
"""

import logging
from datetime import datetime, timezone

from django.conf import settings

try:
    from pymongo import MongoClient
except ImportError:  # Allows management commands to explain a missing optional dependency.
    MongoClient = None


logger = logging.getLogger(__name__)

_MAX_PROVIDER_NAME_LENGTH = 120
_MAX_LANGUAGE_LENGTH = 64
_MAX_TRACE_ATTEMPTS = 12
_MAX_CARD_COUNT = 100_000
_MAX_ELAPSED_MS = 86_400_000
_TRACE_FIELDS = (
    "provider",
    "order",
    "request_count",
    "http_success",
    "parse_success",
    "candidate_count",
    "status",
    "error_type",
)


def _bounded_text(value, *, limit, fallback="unknown"):
    if not isinstance(value, str):
        return fallback
    normalized = value.strip()
    return normalized[:limit] if normalized else fallback


def _bounded_nonnegative_int(value, *, maximum):
    if isinstance(value, bool):
        return 0
    try:
        normalized = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, min(normalized, maximum))


def _safe_attempts(provider_trace):
    if not isinstance(provider_trace, (list, tuple)):
        return []

    attempts = []
    for trace in provider_trace[:_MAX_TRACE_ATTEMPTS]:
        if not isinstance(trace, dict):
            continue
        safe_trace = {}
        for field in _TRACE_FIELDS:
            value = trace.get(field)
            if field in {"provider", "status", "error_type"}:
                safe_trace[field] = _bounded_text(value, limit=_MAX_PROVIDER_NAME_LENGTH)
            elif field in {"order", "request_count", "candidate_count"}:
                safe_trace[field] = _bounded_nonnegative_int(value, maximum=_MAX_CARD_COUNT)
            elif field in {"http_success", "parse_success"}:
                safe_trace[field] = bool(value)
        attempts.append(safe_trace)
    return attempts


class MongoAIEventStore:
    """Best-effort writer for expiring AI telemetry documents."""

    def __init__(self, *, client_factory=None):
        self._client_factory = client_factory
        self._client = None
        self._ttl_index_created = False

    @staticmethod
    def _enabled():
        return bool(
            getattr(settings, "MONGODB_AI_EVENTS_ENABLED", False)
            and str(getattr(settings, "MONGODB_URI", "")).strip()
        )

    def _get_collection(self):
        if self._client is None:
            client_factory = self._client_factory or MongoClient
            if client_factory is None:
                raise RuntimeError("PyMongo is unavailable")
            self._client = client_factory(
                settings.MONGODB_URI,
                appname="vni-learning-ai-observability",
                connect=False,
                serverSelectionTimeoutMS=getattr(
                    settings, "MONGODB_SERVER_SELECTION_TIMEOUT_MS", 1000
                ),
                tz_aware=True,
            )
        database = self._client[getattr(settings, "MONGODB_DATABASE", "flashcard_observability")]
        return database[getattr(settings, "MONGODB_AI_EVENT_COLLECTION", "ai_generation_events")]

    def record_flashcard_generation(
        self,
        *,
        provider_name,
        input_characters,
        front_lang,
        back_lang,
        is_image,
        furigana_front,
        furigana_back,
        card_count=0,
        elapsed_ms=0,
        status="succeeded",
        error_type=None,
        provider_trace=None,
    ):
        if not self._enabled():
            return False

        event = {
            "schema_version": 1,
            "event_type": "flashcard_generation",
            "created_at": datetime.now(timezone.utc),
            "provider": {
                "name": _bounded_text(provider_name, limit=_MAX_PROVIDER_NAME_LENGTH),
                "attempts": _safe_attempts(provider_trace),
            },
            "request": {
                "input_kind": "image" if is_image else "text",
                "input_characters": _bounded_nonnegative_int(
                    input_characters, maximum=_MAX_CARD_COUNT * 1000
                ),
                "front_language": _bounded_text(front_lang, limit=_MAX_LANGUAGE_LENGTH),
                "back_language": _bounded_text(back_lang, limit=_MAX_LANGUAGE_LENGTH),
                "furigana_front": bool(furigana_front),
                "furigana_back": bool(furigana_back),
            },
            "response": {
                "status": "succeeded" if status == "succeeded" else "failed",
                "card_count": _bounded_nonnegative_int(card_count, maximum=_MAX_CARD_COUNT),
            },
            "timing": {
                "elapsed_ms": _bounded_nonnegative_int(
                    elapsed_ms, maximum=_MAX_ELAPSED_MS
                ),
            },
        }
        if status != "succeeded":
            event["response"]["error_type"] = _bounded_text(
                error_type, limit=_MAX_PROVIDER_NAME_LENGTH
            )

        try:
            collection = self._get_collection()
            if not self._ttl_index_created:
                collection.create_index(
                    "created_at",
                    expireAfterSeconds=getattr(
                        settings, "MONGODB_AI_EVENT_TTL_SECONDS", 7_776_000
                    ),
                )
                self._ttl_index_created = True
            collection.insert_one(event)
        except Exception as exc:  # Telemetry must never change the product outcome.
            logger.warning(
                "mongo_ai_event_write_failed",
                extra={"event_data": {"error_type": type(exc).__name__}},
            )
            return False
        return True


mongo_ai_event_store = MongoAIEventStore()


def record_flashcard_generation(**kwargs):
    """Write an event without allowing observability failures to escape."""
    return mongo_ai_event_store.record_flashcard_generation(**kwargs)
