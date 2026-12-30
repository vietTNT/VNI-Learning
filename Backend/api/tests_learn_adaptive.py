import random

from django.test import TestCase
from rest_framework.test import APIClient

from api.models import Card, CardProgress, Deck, LearnSession, LearnSessionCard, User
from api.services.learn import build_question, grade_question
from api.services.learn_choice_ids import public_choices


class AdaptiveLearnQueueTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='adaptive-user', password='test-password')
        self.deck = Deck.objects.create(user=self.user, title='Adaptive')
        self.cards = [
            Card.objects.create(deck=self.deck, front_content=f'front-{index}', back_content=f'back-{index}')
            for index in range(5)
        ]

    def make_session(self, question_types=None):
        types = question_types or ['multiple_choice', 'written']
        session = LearnSession.objects.create(
            user=self.user,
            deck=self.deck,
            scope='all',
            direction='front_to_back',
            enabled_question_types=types,
            total_cards=len(self.cards),
        )
        LearnSessionCard.objects.bulk_create(
            LearnSessionCard(session=session, card=card, queue_position=index)
            for index, card in enumerate(self.cards)
        )
        return session

    def answer(self, session, question, *, correct=True, rng=None):
        if question.question_type == 'multiple_choice':
            selected = next(
                choice['choice_id'] for choice in public_choices(question)
                if (choice['text'] == question.correct_answer_snapshot) is correct
            )
            return grade_question(
                session=session,
                question_id=question.pk,
                selected_choice_id=selected,
                rng=rng,
            )
        return grade_question(
            session=session,
            question_id=question.pk,
            answer=question.correct_answer_snapshot if correct else 'wrong',
            rng=rng,
        )

    def test_new_card_uses_choices_then_written_and_mastered_after_two_correct(self):
        session = self.make_session()
        first = build_question(session, rng=random.Random(1))
        self.assertEqual(first.question_type, 'multiple_choice')
        self.answer(session, first)

        row = session.session_cards.get(card=self.cards[0])
        self.assertEqual(row.state, 'learning')
        self.assertEqual(row.consecutive_correct, 1)

        for _ in range(4):
            question = build_question(session, rng=random.Random(1))
            self.answer(session, question)
        second = build_question(session, rng=random.Random(1))
        self.assertEqual(second.card_id, self.cards[0].pk)
        self.assertEqual(second.question_type, 'written')
        self.answer(session, second)

        row.refresh_from_db()
        session.refresh_from_db()
        self.assertEqual(row.state, 'mastered')
        self.assertTrue(row.has_written_correct)
        self.assertEqual(session.mastered_cards, 1)
        self.assertEqual(CardProgress.objects.get(user=self.user, card=self.cards[0]).status, 'known')

    def test_wrong_card_returns_after_seeded_two_to_four_other_questions(self):
        session = self.make_session()
        first = build_question(session, rng=random.Random(1))
        self.answer(session, first, correct=False, rng=random.Random(3))

        row = session.session_cards.get(card=self.cards[0])
        self.assertEqual(row.state, 'learning')
        self.assertEqual(row.incorrect_count, 1)
        self.assertEqual(row.consecutive_correct, 0)
        self.assertEqual(CardProgress.objects.get(user=self.user, card=self.cards[0]).status, 'unknown')

        cards_before_retry = []
        while True:
            question = build_question(session, rng=random.Random(1))
            if question.card_id == self.cards[0].pk:
                break
            cards_before_retry.append(question.card_id)
            self.answer(session, question)
        self.assertGreaterEqual(len(cards_before_retry), 2)
        self.assertLessEqual(len(cards_before_retry), 4)
        self.assertNotIn(self.cards[0].pk, cards_before_retry)

    def test_multiple_choice_only_mastery_does_not_require_written(self):
        session = self.make_session(['multiple_choice'])
        first = build_question(session, rng=random.Random(1))
        self.answer(session, first)
        for _ in range(4):
            question = build_question(session, rng=random.Random(1))
            self.answer(session, question)
        second = build_question(session, rng=random.Random(1))
        self.answer(session, second)

        row = session.session_cards.get(card=self.cards[0])
        self.assertEqual(row.state, 'mastered')
        self.assertFalse(row.has_written_correct)

    def test_session_completes_only_after_every_card_is_mastered(self):
        session = self.make_session(['multiple_choice'])
        while session.status == 'active':
            question = build_question(session, rng=random.Random(1))
            self.answer(session, question)
            session.refresh_from_db()
            if session.mastered_cards < session.total_cards:
                self.assertEqual(session.status, 'active')

        self.assertEqual(session.mastered_cards, session.total_cards)
        self.assertEqual(session.status, 'completed')
        self.assertIsNotNone(session.completed_at)
        self.assertIsNone(build_question(session))


class LearnSessionLifecycleApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='lifecycle-user', password='test-password')
        self.other = User.objects.create_user(username='lifecycle-other', password='test-password')
        self.deck = Deck.objects.create(user=self.user, title='Lifecycle')
        for index in range(3):
            Card.objects.create(deck=self.deck, front_content=f'f-{index}', back_content=f'b-{index}')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.session_id = self.client.post(
            f'/api/decks/{self.deck.pk}/learn-sessions/',
            {'scope': 'all', 'direction': 'front_to_back', 'question_types': ['written'], 'limit': 'all'},
            format='json',
        ).data['id']

    def test_resume_preserves_pending_question_and_queue(self):
        first = self.client.get(f'/api/learn-sessions/{self.session_id}/question/').data
        resumed = self.client.get(f'/api/learn-sessions/{self.session_id}/question/').data
        self.assertEqual(resumed['id'], first['id'])

        self.client.post(
            f'/api/learn-sessions/{self.session_id}/answer/',
            {'question_id': first['id'], 'answer': 'wrong'},
            format='json',
        )
        next_question = self.client.get(f'/api/learn-sessions/{self.session_id}/question/').data
        self.assertNotEqual(next_question['id'], first['id'])
        self.assertNotEqual(next_question['prompt_snapshot'], first['prompt_snapshot'])

    def test_reset_deletes_only_owned_session_and_keeps_deck_cards_progress(self):
        first_card = self.deck.cards.first()
        CardProgress.objects.create(user=self.user, card=first_card, status='known')
        other_client = APIClient()
        other_client.force_authenticate(self.other)
        self.assertEqual(other_client.delete(f'/api/learn-sessions/{self.session_id}/').status_code, 404)

        response = self.client.delete(f'/api/learn-sessions/{self.session_id}/')
        self.assertEqual(response.status_code, 204)
        self.assertFalse(LearnSession.objects.filter(pk=self.session_id).exists())
        self.assertTrue(Deck.objects.filter(pk=self.deck.pk).exists())
        self.assertEqual(Card.objects.filter(deck=self.deck).count(), 3)
        self.assertTrue(CardProgress.objects.filter(user=self.user, card=first_card).exists())

    def test_session_detail_reports_mastered_learning_and_remaining(self):
        session = LearnSession.objects.get(pk=self.session_id)
        rows = list(session.session_cards.order_by('queue_position'))
        rows[0].state = LearnSessionCard.State.MASTERED
        rows[1].state = LearnSessionCard.State.LEARNING
        LearnSessionCard.objects.bulk_update(rows[:2], ['state'])
        session.mastered_cards = 1
        session.save(update_fields=['mastered_cards'])

        response = self.client.get(f'/api/learn-sessions/{self.session_id}/')
        self.assertEqual(response.data['mastered_cards'], 1)
        self.assertEqual(response.data['learning_cards'], 1)
        self.assertEqual(response.data['remaining_cards'], 1)

    def test_pause_keeps_session_resumable_and_private(self):
        other_client = APIClient()
        other_client.force_authenticate(self.other)
        self.assertEqual(other_client.post(f'/api/learn-sessions/{self.session_id}/pause/').status_code, 404)

        response = self.client.post(f'/api/learn-sessions/{self.session_id}/pause/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], 'active')
        active = self.client.get(f'/api/decks/{self.deck.pk}/learn-sessions/')
        self.assertEqual(active.data['id'], self.session_id)

    def test_relearn_creates_session_for_only_unmastered_cards(self):
        session = LearnSession.objects.get(pk=self.session_id)
        first = session.session_cards.order_by('queue_position').first()
        first.state = LearnSessionCard.State.MASTERED
        first.save(update_fields=['state'])

        response = self.client.post(f'/api/learn-sessions/{self.session_id}/relearn/')
        self.assertEqual(response.status_code, 201)
        repeated = LearnSession.objects.get(pk=response.data['id'])
        self.assertEqual(repeated.total_cards, 2)
        self.assertNotIn(first.card_id, repeated.cards.values_list('id', flat=True))
