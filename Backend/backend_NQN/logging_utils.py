import json
import logging
from datetime import datetime, timezone


REDACTED = "[REDACTED]"
SENSITIVE_KEY_PARTS = (
    "token",
    "authorization",
    "password",
    "secret",
    "api_key",
    "otp",
    "credential",
    "document",
    "content",
    "input_data",
    "jwt",
    "refresh",
    "access",
)


def redact_sensitive(value):
    if isinstance(value, dict):
        sanitized = {}
        for key, item in value.items():
            normalized = str(key).lower()
            sanitized[key] = (
                REDACTED
                if any(part in normalized for part in SENSITIVE_KEY_PARTS)
                else redact_sensitive(item)
            )
        return sanitized
    if isinstance(value, (list, tuple)):
        return [redact_sensitive(item) for item in value]
    return value


class SafeJsonFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "timestamp": datetime.fromtimestamp(
                record.created, tz=timezone.utc
            ).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        event_data = getattr(record, "event_data", None)
        if event_data is not None:
            payload["data"] = redact_sensitive(event_data)
        return json.dumps(payload, ensure_ascii=False, default=str)
