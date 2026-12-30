from django.db import IntegrityError, connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from api.models import Card, CardProgress, Deck, User


class CardProgressApiTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="owner-progress", password="safe-test-password")
        self.learner = User.objects.create_user(username="learner-progress", password="safe-test-password")
        self.other = User.objects.create_user(username="other-progress", password="safe-test-password")
        self.own_deck = Deck.objects.create(user=self.learner, title="Own deck")
        self.public_deck = Deck.objects.create(user=self.owner, title="Public deck", is_public=True)
        self.private_deck = Deck.objects.create(user=self.owner, title="Private deck", is_public=False)
        self.own_card = Card.objects.create(deck=self.own_deck, front_content="Own", back_content="One")
        self.public_card = Card.objects.create(deck=self.public_deck, front_content="Public", back_content="Two")
        self.private_card = Card.objects.create(deck=self.private_deck, front_content="Private", back_content="Three")
        self.client = APIClient()
        self.client.force_authenticate(self.learner)

    def mark(self, card, status):
        return self.client.post(f"/api/cards/{card.pk}/progress/", {"status": status}, format="json")

    def test_login_and_access_rules_are_enforced(self):
        anonymous = APIClient()
        self.assertEqual(anonymous.post(f"/api/cards/{self.own_card.pk}/progress/", {"status": "known"}, format="json").status_code, 401)
        self.assertEqual(self.mark(self.public_card, "known").status_code, 200)
        self.assertEqual(self.mark(self.private_card, "known").status_code, 404)
        self.assertEqual(self.mark(self.own_card, "invalid").status_code, 400)
        self.assertEqual(self.client.post("/api/cards/999999/progress/", {"status": "known"}, format="json").status_code, 404)

    def test_first_mark_creates_private_known_progress(self):
        response = self.mark(self.own_card, "known")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["card_id"], self.own_card.pk)
        self.assertEqual(response.data["status"], "known")
        self.assertEqual(response.data["known_count"], 1)
        self.assertEqual(response.data["unknown_count"], 0)
        self.assertIsNotNone(response.data["last_reviewed_at"])
        self.assertEqual(CardProgress.objects.filter(user=self.learner, card=self.own_card).count(), 1)
        self.own_card.refresh_from_db()
        self.assertEqual(self.own_card.status, 0)

    def test_updates_one_progress_record_and_preserves_history_counts(self):
        first = self.mark(self.own_card, "known")
        first_time = first.data["last_reviewed_at"]
        second = self.mark(self.own_card, "unknown")
        third = self.mark(self.own_card, "known")

        self.assertEqual(CardProgress.objects.filter(user=self.learner, card=self.own_card).count(), 1)
        self.assertEqual(second.data["status"], "unknown")
        self.assertEqual(second.data["known_count"], 1)
        self.assertEqual(second.data["unknown_count"], 1)
        self.assertEqual(third.data["status"], "known")
        self.assertEqual(third.data["known_count"], 2)
        self.assertGreaterEqual(third.data["last_reviewed_at"], first_time)

    def test_progress_is_independent_for_each_user_and_constraint_is_unique(self):
        self.mark(self.public_card, "known")
        other_client = APIClient()
        other_client.force_authenticate(self.other)
        other_client.post(f"/api/cards/{self.public_card.pk}/progress/", {"status": "unknown"}, format="json")

        self.assertEqual(CardProgress.objects.filter(card=self.public_card).count(), 2)
        self.assertEqual(CardProgress.objects.get(user=self.learner, card=self.public_card).status, "known")
        self.assertEqual(CardProgress.objects.get(user=self.other, card=self.public_card).status, "unknown")
        with self.assertRaises(IntegrityError):
            CardProgress.objects.create(user=self.learner, card=self.public_card, status="known")

    def test_deck_progress_returns_current_counts_and_only_request_user_data(self):
        extra = Card.objects.create(deck=self.own_deck, front_content="Extra", back_content="Four")
        self.mark(self.own_card, "known")
        self.mark(extra, "unknown")
        CardProgress.objects.create(user=self.other, card=self.own_card, status="unknown")

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(f"/api/decks/{self.own_deck.pk}/progress/")

        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(queries), 3)
        self.assertEqual(response.data["total_cards"], 2)
        self.assertEqual(response.data["reviewed_cards"], 2)
        self.assertEqual(response.data["known_cards"], 1)
        self.assertEqual(response.data["unknown_cards"], 1)
        self.assertEqual(response.data["cards"], {str(self.own_card.pk): "known", str(extra.pk): "unknown"})

    def test_reset_deletes_only_current_users_progress_and_keeps_cards(self):
        self.mark(self.public_card, "known")
        CardProgress.objects.create(user=self.other, card=self.public_card, status="unknown")

        response = self.client.delete(f"/api/decks/{self.public_deck.pk}/progress/")

        self.assertEqual(response.status_code, 204)
        self.assertFalse(CardProgress.objects.filter(user=self.learner, card=self.public_card).exists())
        self.assertTrue(CardProgress.objects.filter(user=self.other, card=self.public_card).exists())
        self.assertTrue(Card.objects.filter(pk=self.public_card.pk).exists())

    def test_recent_history_uses_card_progress_for_known_unknown_marks(self):
        self.mark(self.own_card, "known")

        response = self.client.get("/api/reviews/history/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["results"][0]["status"], "known")
        self.assertEqual(response.data["results"][0]["deck_id"], self.own_deck.pk)
        self.assertEqual(response.data["results"][0]["deck_title"], "Own deck")
