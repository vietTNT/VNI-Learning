from datetime import datetime, timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from api.models import Card, CardProgress, Deck, ReviewLog, User
from api.services.spaced_repetition import review_card


NOW = timezone.make_aware(datetime(2026, 1, 15, 9, 0, 0))


class SpacedRepetitionAlgorithmTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="reviewer", password="safe-test-password")
        self.deck = Deck.objects.create(user=self.user, title="Vocabulary")
        self.card = Card.objects.create(deck=self.deck, front_content="Hello", back_content="Xin chào")

    def test_forgot_moves_card_to_learning_and_reviews_soon(self):
        progress = review_card(self.user, self.card, "forgot", reviewed_at=NOW)

        self.assertEqual(progress.status, CardProgress.Status.LEARNING)
        self.assertEqual(progress.interval_days, 0)
        self.assertEqual(progress.next_review_at, NOW + timedelta(minutes=10))
        self.assertEqual(progress.review_count, 1)

    def test_hard_uses_one_day_interval_and_reduces_ease(self):
        progress = review_card(self.user, self.card, "hard", reviewed_at=NOW)

        self.assertEqual(progress.status, CardProgress.Status.LEARNING)
        self.assertEqual(progress.interval_days, 1)
        self.assertEqual(progress.next_review_at, NOW + timedelta(days=1))
        self.assertAlmostEqual(progress.ease_factor, 2.35)

    def test_good_schedules_new_card_for_tomorrow(self):
        progress = review_card(self.user, self.card, "good", reviewed_at=NOW)

        self.assertEqual(progress.status, CardProgress.Status.REVIEW)
        self.assertEqual(progress.interval_days, 1)
        self.assertEqual(progress.next_review_at, NOW + timedelta(days=1))

    def test_easy_schedules_new_card_for_four_days(self):
        progress = review_card(self.user, self.card, "easy", reviewed_at=NOW)

        self.assertEqual(progress.status, CardProgress.Status.REVIEW)
        self.assertEqual(progress.interval_days, 4)
        self.assertEqual(progress.next_review_at, NOW + timedelta(days=4))
        self.assertAlmostEqual(progress.ease_factor, 2.65)

    def test_repeated_good_reviews_expand_interval(self):
        CardProgress.objects.create(
            user=self.user,
            card=self.card,
            status=CardProgress.Status.REVIEW,
            ease_factor=2.5,
            interval_days=6,
            review_count=2,
            next_review_at=NOW,
        )

        progress = review_card(self.user, self.card, "good", reviewed_at=NOW)

        self.assertEqual(progress.interval_days, 15)
        self.assertEqual(progress.review_count, 3)

    def test_long_easy_interval_marks_card_mastered(self):
        CardProgress.objects.create(
            user=self.user,
            card=self.card,
            status=CardProgress.Status.REVIEW,
            ease_factor=2.5,
            interval_days=10,
            review_count=3,
            next_review_at=NOW,
        )

        progress = review_card(self.user, self.card, "easy", reviewed_at=NOW)

        self.assertEqual(progress.status, CardProgress.Status.MASTERED)
        self.assertGreaterEqual(progress.interval_days, 21)

    def test_progress_and_history_are_private_per_user(self):
        other = User.objects.create_user(username="other-reviewer", password="safe-test-password")

        review_card(self.user, self.card, "good", reviewed_at=NOW)
        review_card(other, self.card, "forgot", reviewed_at=NOW)

        self.assertEqual(CardProgress.objects.filter(card=self.card).count(), 2)
        self.assertEqual(ReviewLog.objects.filter(progress__user=self.user).count(), 1)
        self.assertEqual(ReviewLog.objects.filter(progress__user=other).count(), 1)

    def test_reviewing_public_deck_does_not_mutate_original_card(self):
        community_owner = User.objects.create_user(username="community-owner", password="safe-test-password")
        public_deck = Deck.objects.create(user=community_owner, title="Public", is_public=True)
        public_card = Card.objects.create(
            deck=public_deck,
            front_content="Public front",
            back_content="Public back",
        )

        review_card(self.user, public_card, "easy", reviewed_at=NOW)

        public_card.refresh_from_db()
        self.assertEqual(public_card.status, 0)
        self.assertEqual(public_card.front_content, "Public front")
        self.assertTrue(CardProgress.objects.filter(user=self.user, card=public_card).exists())


class SpacedRepetitionApiTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="deck-owner", password="safe-test-password")
        self.learner = User.objects.create_user(username="learner", password="safe-test-password")
        self.private_deck = Deck.objects.create(user=self.owner, title="Private", is_public=False)
        self.public_deck = Deck.objects.create(user=self.owner, title="Public", is_public=True)
        self.private_card = Card.objects.create(
            deck=self.private_deck,
            front_content="Private",
            back_content="Secret",
        )
        self.public_card = Card.objects.create(
            deck=self.public_deck,
            front_content="Hello",
            back_content="Xin chào",
        )
        self.client = APIClient()
        self.client.force_authenticate(self.learner)

    def test_new_public_card_is_due_for_authenticated_learner(self):
        response = self.client.get(f"/api/decks/{self.public_deck.pk}/reviews/due/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data[0]["card"]["id"], self.public_card.pk)
        self.assertEqual(response.data[0]["status"], CardProgress.Status.NEW)

    def test_future_review_is_not_returned_as_due(self):
        review_card(self.learner, self.public_card, "easy", reviewed_at=timezone.now())

        response = self.client.get(f"/api/decks/{self.public_deck.pk}/reviews/due/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, [])

    def test_rating_card_returns_schedule_and_history(self):
        response = self.client.post(
            f"/api/cards/{self.public_card.pk}/review/",
            {"rating": "good"},
            format="json",
        )
        history = self.client.get("/api/reviews/history/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], CardProgress.Status.REVIEW)
        self.assertEqual(response.data["review_count"], 1)
        self.assertEqual(history.status_code, 200)
        self.assertEqual(history.data["results"][0]["status"], CardProgress.Status.REVIEW)
        self.assertEqual(history.data["results"][0]["deck_id"], self.public_deck.pk)
        self.assertEqual(history.data["results"][0]["deck_title"], "Public")

    def test_private_card_of_another_user_cannot_be_reviewed(self):
        response = self.client.post(
            f"/api/cards/{self.private_card.pk}/review/",
            {"rating": "good"},
            format="json",
        )

        self.assertEqual(response.status_code, 404)
        self.assertFalse(CardProgress.objects.exists())

    def test_invalid_rating_is_rejected(self):
        response = self.client.post(
            f"/api/cards/{self.public_card.pk}/review/",
            {"rating": "perfect"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)

    def test_summary_reports_due_and_status_counts(self):
        review_card(self.learner, self.public_card, "forgot", reviewed_at=timezone.now() - timedelta(hours=1))

        response = self.client.get("/api/reviews/summary/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["due_count"], 1)
        self.assertEqual(response.data["status_counts"][CardProgress.Status.LEARNING], 1)
        self.assertEqual(response.data["total_reviews"], 1)
