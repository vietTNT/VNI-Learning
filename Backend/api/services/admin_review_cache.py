import uuid

from django.core.cache import cache

EPOCH_KEY = 'admin-kanji-list-epoch'
LIST_CACHE_SECONDS = 60


def invalidate_review_lists():
    cache.set(EPOCH_KEY, uuid.uuid4().hex, timeout=None)
