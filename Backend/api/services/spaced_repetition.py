from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from api.models import CardProgress, ReviewLog


MIN_EASE_FACTOR = 1.3
MASTERED_INTERVAL_DAYS = 21


@transaction.atomic
def review_card(user, card, rating, *, reviewed_at=None):
    if rating not in ReviewLog.Rating.values:
        raise ValueError('Unsupported review rating')

    reviewed_at = reviewed_at or timezone.now()
    progress, _ = CardProgress.objects.select_for_update().get_or_create(
        user=user,
        card=card,
        defaults={'next_review_at': reviewed_at},
    )
    previous_interval = progress.interval_days

    if rating == ReviewLog.Rating.FORGOT:
        progress.ease_factor = max(MIN_EASE_FACTOR, progress.ease_factor - 0.2)
        progress.interval_days = 0
        progress.status = CardProgress.Status.LEARNING
        progress.next_review_at = reviewed_at + timedelta(minutes=10)
    elif rating == ReviewLog.Rating.HARD:
        progress.ease_factor = max(MIN_EASE_FACTOR, progress.ease_factor - 0.15)
        progress.interval_days = max(1, round(max(progress.interval_days, 1) * 1.2))
        progress.status = (
            CardProgress.Status.LEARNING
            if progress.interval_days <= 1
            else CardProgress.Status.REVIEW
        )
        progress.next_review_at = reviewed_at + timedelta(days=progress.interval_days)
    elif rating == ReviewLog.Rating.GOOD:
        if progress.review_count == 0:
            progress.interval_days = 1
        elif progress.interval_days <= 1:
            progress.interval_days = 6
        else:
            progress.interval_days = max(1, round(progress.interval_days * progress.ease_factor))
        progress.status = _review_status(progress.interval_days)
        progress.next_review_at = reviewed_at + timedelta(days=progress.interval_days)
    else:
        progress.ease_factor += 0.15
        if progress.review_count == 0:
            progress.interval_days = 4
        else:
            progress.interval_days = max(
                4,
                round(max(progress.interval_days, 1) * progress.ease_factor * 1.3),
            )
        progress.status = _review_status(progress.interval_days)
        progress.next_review_at = reviewed_at + timedelta(days=progress.interval_days)

    progress.review_count += 1
    progress.last_reviewed_at = reviewed_at
    progress.save()
    ReviewLog.objects.create(
        progress=progress,
        rating=rating,
        reviewed_at=reviewed_at,
        previous_interval_days=previous_interval,
        next_interval_days=progress.interval_days,
        next_review_at=progress.next_review_at,
    )
    return progress


def _review_status(interval_days):
    if interval_days >= MASTERED_INTERVAL_DAYS:
        return CardProgress.Status.MASTERED
    return CardProgress.Status.REVIEW
