from django.test import TestCase
from rest_framework.test import APIClient

from api.models import Card, CardExample, CardProgress, Deck, LearnQuestion, LearnSession, User


class LearnClozeTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='cloze-admin', is_staff=True)
        self.deck = Deck.objects.create(user=self.user, title='Vocabulary', is_public=True)
        self.cards = []
        for word, meaning in [('学校', 'trường học'), ('病院', 'bệnh viện'), ('銀行', 'ngân hàng'), ('公園', 'công viên')]:
            card = Card.objects.create(deck=self.deck, front_content=word, back_content=meaning)
            CardExample.objects.create(card=card, sentence=f'毎日、{word}へ行きます。', translation=f'Tôi đến {meaning}.')
            self.cards.append(card)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def create(self, **overrides):
        data = {'scope': 'all', 'question_types': ['cloze'], 'limit': 'all'}
        data.update(overrides)
        return self.client.post(f'/api/decks/{self.deck.pk}/learn-sessions/', data, format='json')

    def test_admin_question_and_answer_use_opaque_choices(self):
        response = self.create()
        self.assertEqual(response.status_code, 201, response.data)
        session_id = response.data['id']
        url = f'/api/learn-sessions/{session_id}/question/'
        question = self.client.get(url).data
        self.assertEqual(question['question_type'], 'cloze')
        self.assertIn('＿＿＿', question['prompt_snapshot'])
        self.assertEqual(len(question['choices']), 4)
        self.assertNotIn('correct_answer_snapshot', question)
        self.assertTrue(question['hint_snapshot'])
        self.assertEqual(self.client.get(url).data['id'], question['id'])
        stored = LearnQuestion.objects.get(pk=question['id'])
        correct = next(c for c in question['choices'] if c['text'] == stored.correct_answer_snapshot)
        self.assertNotIn('card_id', correct)
        answer_url = f'/api/learn-sessions/{session_id}/answer/'
        invalid = self.client.post(answer_url, {'question_id': stored.pk, 'selected_choice_id': 'forged'}, format='json')
        self.assertEqual(invalid.status_code, 400)
        result = self.client.post(answer_url, {'question_id': stored.pk, 'selected_choice_id': correct['choice_id']}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        self.assertTrue(result.data['is_correct'])

    def test_regular_user_is_rejected_without_creating_session(self):
        self.user.is_staff = False
        self.user.save()
        self.assertEqual(self.create().status_code, 403)
        self.assertFalse(LearnSession.objects.exists())

    def test_superuser_without_staff_flag_is_allowed(self):
        self.user.is_staff = False
        self.user.is_superuser = True
        self.user.save()
        self.assertEqual(self.create().status_code, 201)

    def test_revoked_admin_cannot_fetch_answer_or_relearn(self):
        session_id = self.create().data['id']
        self.user.is_staff = False
        self.user.save()
        self.assertEqual(self.client.get(f'/api/learn-sessions/{session_id}/question/').status_code, 403)
        for action in ['answer', 'skip', 'relearn']:
            self.assertEqual(self.client.post(f'/api/learn-sessions/{session_id}/{action}/', {}, format='json').status_code, 403)

    def test_missing_examples_returns_actionable_error(self):
        CardExample.objects.all().delete()
        response = self.create()
        self.assertEqual(response.status_code, 400)
        self.assertIn('detail', response.data)
        self.assertFalse(LearnSession.objects.exists())

    def test_scope_and_snapshot_survive_source_changes_and_relearn(self):
        CardProgress.objects.create(user=self.user, card=self.cards[0], status='known')
        response = self.create(scope='known')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['total_cards'], 1)
        session_id = response.data['id']
        CardExample.objects.all().delete()
        repeated = self.client.post(f'/api/learn-sessions/{session_id}/relearn/', {}, format='json')
        self.assertEqual(repeated.status_code, 201, repeated.data)
        question = self.client.get(f"/api/learn-sessions/{repeated.data['id']}/question/")
        self.assertEqual(question.status_code, 200, question.data)
        self.assertEqual(len(question.data['choices']), 4)

    def test_cloze_cannot_be_mixed_with_other_modes(self):
        self.assertEqual(self.create(question_types=['cloze', 'written']).status_code, 400)
