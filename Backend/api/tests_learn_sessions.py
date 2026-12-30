import random

from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from api.models import Card, CardProgress, Deck, LearnSession, LearnSessionCard, User
from api.services.learn import create_learn_session, create_relearn_session


class LearnSessionApiTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="learn-owner", password="test-password")
        self.learner = User.objects.create_user(username="learn-user", password="test-password")
        self.other = User.objects.create_user(username="learn-other", password="test-password")
        self.own_deck = Deck.objects.create(user=self.learner, title="Own")
        self.public_deck = Deck.objects.create(user=self.owner, title="Public", is_public=True)
        self.private_deck = Deck.objects.create(user=self.owner, title="Private")
        self.own_cards = [
            Card.objects.create(deck=self.own_deck, front_content=f"Front {index}", back_content=f"Back {index}")
            for index in range(25)
        ]
        self.public_card = Card.objects.create(deck=self.public_deck, front_content="Public", back_content="Answer")
        Card.objects.create(deck=self.private_deck, front_content="Private", back_content="Answer")
        CardProgress.objects.create(user=self.learner, card=self.own_cards[0], status=CardProgress.Status.KNOWN)
        CardProgress.objects.create(user=self.learner, card=self.own_cards[1], status=CardProgress.Status.UNKNOWN)
        self.client = APIClient()
        self.client.force_authenticate(self.learner)

    def create_session(self, deck=None, **overrides):
        payload = {
            "scope": "all",
            "direction": "front_to_back",
            "question_types": ["multiple_choice", "written"],
            "limit": 20,
        }
        payload.update(overrides)
        deck = deck or self.own_deck
        return self.client.post(f"/api/decks/{deck.pk}/learn-sessions/", payload, format="json")

    def test_creates_session_for_own_deck_with_selected_cards(self):
        response = self.create_session()

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["user_id"], self.learner.pk)
        self.assertEqual(response.data["deck_id"], self.own_deck.pk)
        self.assertEqual(response.data["total_cards"], 20)
        self.assertEqual(response.data["mastered_cards"], 0)
        self.assertEqual(response.data["status"], "active")
        session = LearnSession.objects.get(pk=response.data["id"])
        self.assertEqual(session.cards.count(), 20)
        self.assertEqual(list(session.session_cards.values_list("queue_position", flat=True)), list(range(20)))

    def test_combined_session_retains_original_cards_and_selection_on_relearn(self):
        ids = sorted([self.own_deck.pk, self.public_deck.pk])
        response = self.create_session(deck_ids=ids, limit='all')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['source_deck_ids'], ids)
        session = LearnSession.objects.get(pk=response.data['id'])
        self.assertEqual(session.cards.count(), 26)
        self.assertTrue(session.cards.filter(pk=self.public_card.pk).exists())
        repeated = create_relearn_session(session)
        self.assertEqual(repeated.source_deck_ids, ids)
        self.assertEqual(repeated.cards.count(), 26)
        single = self.client.get(f'/api/decks/{self.own_deck.pk}/learn-sessions/')
        self.assertEqual(single.status_code, 204)
        combined = self.client.get(f'/api/decks/{self.own_deck.pk}/learn-sessions/', {'deck_ids': ','.join(map(str, ids))})
        self.assertEqual(combined.data['id'], repeated.pk)

    def test_combined_selection_checks_access_and_scope(self):
        denied = self.create_session(deck_ids=[self.own_deck.pk, self.private_deck.pk])
        self.assertEqual(denied.status_code, 400)
        CardProgress.objects.create(user=self.learner, card=self.public_card, status=CardProgress.Status.KNOWN)
        response = self.create_session(deck_ids=[self.own_deck.pk, self.public_deck.pk], scope='known', limit='all')
        self.assertEqual(response.data['total_cards'], 2)

    def test_answer_feedback_includes_vocabulary_for_correct_and_incorrect_answers(self):
        for answer in ['Answer', 'wrong']:
            session = self.create_session(deck=self.public_deck, question_types=['written'])
            question = self.client.get(f"/api/learn-sessions/{session.data['id']}/question/")
            response = self.client.post(f"/api/learn-sessions/{session.data['id']}/answer/", {'question_id': question.data['id'], 'answer': answer}, format='json')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data['word'], 'Public')
            self.assertEqual(response.data['meaning'], 'Answer')
            self.assertIn('reading', response.data)

    def test_new_sessions_shuffle_cards_before_applying_the_limit(self):
        options = {
            "scope": "all",
            "direction": "front_to_back",
            "question_types": ["multiple_choice", "written"],
            "limit": 10,
        }

        first = create_learn_session(
            user=self.learner,
            deck=self.own_deck,
            options=options,
            rng=random.Random(11),
        )
        second = create_learn_session(
            user=self.learner,
            deck=self.own_deck,
            options=options,
            rng=random.Random(29),
        )
        first_order = list(
            first.session_cards.order_by("queue_position").values_list("card_id", flat=True)
        )
        second_order = list(
            second.session_cards.order_by("queue_position").values_list("card_id", flat=True)
        )

        self.assertEqual(len(first_order), 10)
        self.assertEqual(len(second_order), 10)
        self.assertNotEqual(first_order, second_order)
        self.assertNotEqual(set(first_order), {card.pk for card in self.own_cards[:10]})

    def test_relearn_sessions_shuffle_the_unfinished_queue(self):
        options = {
            "scope": "all",
            "direction": "front_to_back",
            "question_types": ["multiple_choice", "written"],
            "limit": 10,
        }
        source = create_learn_session(
            user=self.learner,
            deck=self.own_deck,
            options=options,
            rng=random.Random(3),
        )

        first = create_relearn_session(source, rng=random.Random(7))
        second = create_relearn_session(source, rng=random.Random(13))
        first_order = list(
            first.session_cards.order_by("queue_position").values_list("card_id", flat=True)
        )
        second_order = list(
            second.session_cards.order_by("queue_position").values_list("card_id", flat=True)
        )

        self.assertEqual(set(first_order), set(second_order))
        self.assertNotEqual(first_order, second_order)

    def test_creates_session_for_public_deck_and_rejects_private_deck(self):
        self.assertEqual(self.create_session(self.public_deck, limit="all").status_code, 201)
        self.assertEqual(self.create_session(self.private_deck, limit="all").status_code, 404)

    def test_requires_authentication(self):
        anonymous = APIClient()
        response = anonymous.post(
            f"/api/decks/{self.own_deck.pk}/learn-sessions/",
            {"scope": "all", "direction": "front_to_back", "question_types": ["written"], "limit": 10},
            format="json",
        )
        self.assertEqual(response.status_code, 401)

    def test_session_is_private_to_its_user(self):
        session_id = self.create_session().data["id"]
        other_client = APIClient()
        other_client.force_authenticate(self.other)

        self.assertEqual(other_client.get(f"/api/learn-sessions/{session_id}/").status_code, 404)
        self.assertEqual(self.client.get(f"/api/learn-sessions/{session_id}/").status_code, 200)

    def test_returns_latest_active_session_for_deck(self):
        self.assertEqual(
            self.client.get(f"/api/decks/{self.own_deck.pk}/learn-sessions/").status_code,
            204,
        )
        first = self.create_session().data['id']
        latest = self.create_session().data['id']
        LearnSession.objects.filter(pk=latest).update(status=LearnSession.Status.COMPLETED)

        response = self.client.get(f"/api/decks/{self.own_deck.pk}/learn-sessions/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['id'], first)

    def test_scope_all_not_known_and_known(self):
        for card in self.own_cards:
            CardProgress.objects.create(
                user=self.other,
                card=card,
                status=CardProgress.Status.KNOWN,
            )

        all_response = self.create_session(limit="all")
        not_known_response = self.create_session(scope="not_known", limit="all")
        known_response = self.create_session(scope="known", limit="all")

        self.assertEqual(all_response.data["total_cards"], 25)
        self.assertEqual(not_known_response.data["total_cards"], 24)
        self.assertEqual(known_response.data["total_cards"], 1)
        known_session = LearnSession.objects.get(pk=known_response.data["id"])
        self.assertEqual(list(known_session.cards.values_list("id", flat=True)), [self.own_cards[0].pk])

    def test_does_not_create_empty_session(self):
        empty_deck = Deck.objects.create(user=self.learner, title="Empty")
        response = self.create_session(empty_deck, limit="all")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(LearnSession.objects.filter(deck=empty_deck).exists())

    def test_validates_limit_and_session_options(self):
        for valid_limit, expected in ((10, 10), (20, 20), ("all", 25)):
            with self.subTest(valid_limit=valid_limit):
                self.assertEqual(self.create_session(limit=valid_limit).data["total_cards"], expected)

        invalid_payloads = [
            {"limit": 0},
            {"limit": 11},
            {"limit": "invalid"},
            {"scope": "invalid"},
            {"direction": "invalid"},
            {"question_types": []},
            {"question_types": ["multiple_choice", "invalid"]},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                self.assertEqual(self.create_session(**payload).status_code, 400)

    def test_session_card_constraint_is_unique_and_progress_is_unchanged(self):
        session = LearnSession.objects.get(pk=self.create_session(limit="all").data["id"])
        original_progress = CardProgress.objects.get(user=self.learner, card=self.own_cards[0])

        with self.assertRaises(IntegrityError), transaction.atomic():
            LearnSessionCard.objects.create(session=session, card=self.own_cards[0], queue_position=99)
        original_progress.refresh_from_db()
        self.assertEqual(original_progress.status, CardProgress.Status.KNOWN)
