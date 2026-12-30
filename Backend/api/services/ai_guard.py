from contextlib import contextmanager
from threading import BoundedSemaphore

from django.conf import settings


class AIConcurrencyLimitError(RuntimeError):
    """Raised when an AI request cannot acquire a worker slot in time."""


class AIConcurrencyGate:
    def __init__(self, limit):
        if limit < 1:
            raise ValueError("AI concurrency limit must be at least one")
        self._semaphore = BoundedSemaphore(limit)

    @contextmanager
    def slot(self, timeout):
        acquired = self._semaphore.acquire(timeout=timeout)
        if not acquired:
            raise AIConcurrencyLimitError("All AI request slots are busy")
        try:
            yield
        finally:
            self._semaphore.release()


_gate = AIConcurrencyGate(settings.AI_MAX_CONCURRENT_REQUESTS)


@contextmanager
def ai_request_slot():
    with _gate.slot(timeout=settings.AI_QUEUE_TIMEOUT_SECONDS):
        yield
