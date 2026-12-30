import random
from unittest.mock import patch

from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from api.models import Card, CardProgress, Deck, DistractorCache, TestQuestion, User
from api.services.test_mode import _fingerprint, create_test_session


class TestModeApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='tester', password='password')
        self.other = User.objects.create_user(username='other', password='password')
        self.deck = Deck.objects.create(
            user=self.user,
            title='Japanese N2',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        self.cards = [
            Card.objects.create(
                deck=self.deck,
                front_content=f'語{index}',
                back_content=f'nghĩa {index}',
            )
            for index in range(12)
        ]
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def payload(self, **overrides):
        data = {
            'scope': 'all',
            'question_count': 10,
            'question_types': ['multiple_choice', 'true_false', 'written'],
            'direction': 'mixed',
            'option_count': 6,
            'distractor_difficulty': 'hard',
            'shuffle_questions': True,
            'shuffle_choices': True,
        }
        data.update(overrides)
        return data

    def create_session(self, **overrides):
        return self.client.post(
            f'/api/decks/{self.deck.pk}/test-sessions/',
            self.payload(**overrides),
            format='json',
        )

    def test_create_distributes_types_and_never_leaks_correct_fields(self):
        response = self.create_session()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['actual_question_count'], 10)
        self.assertEqual(len(response.data['questions']), 10)
        counts = {}
        for question in response.data['questions']:
            counts[question['question_type']] = counts.get(question['question_type'], 0) + 1
            self.assertNotIn('correct_answer_snapshot', question)
            self.assertNotIn('correct_choice_id', question)
            self.assertNotIn('expected_boolean', question)
        self.assertEqual(counts, {'multiple_choice': 4, 'true_false': 3, 'written': 3})

    def test_multiple_choice_has_unique_choices_and_exactly_one_stored_correct_choice(self):
        response = self.create_session(
            question_count=5,
            question_types=['multiple_choice'],
            direction='front_to_back',
            option_count=8,
            shuffle_questions=False,
        )
        self.assertEqual(response.status_code, 201)
        from api.models import TestQuestion

        for question in TestQuestion.objects.filter(session_id=response.data['id']):
            texts = [choice['text'] for choice in question.choices]
            ids = [choice['id'] for choice in question.choices]
            self.assertEqual(len(texts), 8)
            self.assertEqual(len(set(texts)), 8)
            self.assertEqual(ids.count(question.correct_choice_id), 1)
            self.assertEqual(
                next(choice['text'] for choice in question.choices if choice['id'] == question.correct_choice_id),
                question.correct_answer_snapshot,
            )

    @patch('api.services.test_mode.generate_ollama_distractors')
    def test_database_pool_is_used_without_ai_and_excludes_other_private_decks(self, generate_ai):
        private_deck = Deck.objects.create(
            user=self.other,
            title='Private',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        Card.objects.create(deck=private_deck, front_content='秘密', back_content='PRIVATE SECRET')
        response = self.create_session(
            question_count=5,
            question_types=['multiple_choice'],
            direction='front_to_back',
            option_count=6,
        )
        self.assertEqual(response.status_code, 201)
        generate_ai.assert_not_called()
        self.assertNotIn('PRIVATE SECRET', [choice['text'] for choice in response.data['questions'][0]['choices']])

    def test_scope_not_known_includes_unrated_and_unknown_but_not_known(self):
        CardProgress.objects.create(user=self.user, card=self.cards[0], status='known')
        CardProgress.objects.create(user=self.user, card=self.cards[1], status='unknown')
        for card in self.cards:
            CardProgress.objects.create(user=self.other, card=card, status='known')
        response = self.create_session(
            scope='not_known',
            question_count='all',
            question_types=['written'],
            direction='front_to_back',
            shuffle_questions=False,
        )
        self.assertEqual(response.status_code, 201)
        prompts = [item['prompt_snapshot'] for item in response.data['questions']]
        self.assertNotIn(self.cards[0].front_content, prompts)
        self.assertIn(self.cards[1].front_content, prompts)
        self.assertEqual(len(prompts), 11)

    def test_requested_count_is_capped_and_empty_sessions_are_rejected(self):
        response = self.create_session(question_count=20, question_types=['written'])
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['requested_question_count'], 20)
        self.assertEqual(response.data['actual_question_count'], 12)
        self.assertTrue(response.data['question_count_limited'])

        for card in self.cards:
            CardProgress.objects.create(user=self.user, card=card, status='known')
        empty = self.create_session(scope='not_known')
        self.assertEqual(empty.status_code, 400)

    def test_draft_response_hides_grading_then_submit_is_idempotent_and_immutable(self):
        created = self.create_session(
            question_count=5,
            question_types=['written'],
            direction='front_to_back',
            shuffle_questions=False,
        )
        session_id = created.data['id']
        question = created.data['questions'][0]
        saved = self.client.put(
            f'/api/test-sessions/{session_id}/questions/{question["id"]}/response/',
            {'submitted_text': 'nghĩa 0'},
            format='json',
        )
        self.assertEqual(saved.status_code, 200)
        self.assertNotIn('is_correct', saved.data)
        self.assertNotIn('correct_answer', saved.data)

        before_progress = CardProgress.objects.filter(user=self.user).count()
        submitted = self.client.post(f'/api/test-sessions/{session_id}/submit/', {}, format='json')
        self.assertEqual(submitted.status_code, 200)
        self.assertEqual(submitted.data['correct_count'], 1)
        self.assertEqual(submitted.data['unanswered_count'], 4)
        self.assertAlmostEqual(submitted.data['score'], 20)
        again = self.client.post(f'/api/test-sessions/{session_id}/submit/', {}, format='json')
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.data, submitted.data)
        locked = self.client.put(
            f'/api/test-sessions/{session_id}/questions/{question["id"]}/response/',
            {'submitted_text': 'changed'},
            format='json',
        )
        self.assertEqual(locked.status_code, 409)
        self.assertEqual(CardProgress.objects.filter(user=self.user).count(), before_progress)

    def test_written_uses_flexible_snapshot_and_is_unchanged_when_card_is_edited(self):
        card = self.cards[0]
        card.front_content = '根せる'
        card.front_reading = 'ねせる'
        card.back_content = 'Lõm - Buồn, suy sụp'
        card.save(update_fields=['front_content', 'front_reading', 'back_content'])

        meaning_session = self.create_session(
            question_count=5, question_types=['written'], direction='front_to_back',
            shuffle_questions=False,
        )
        meaning_question = meaning_session.data['questions'][0]
        self.assertNotIn('accepted_answers_snapshot', meaning_question)
        card.back_content = 'đã sửa sau khi tạo đề'
        card.save(update_fields=['back_content'])
        self.client.put(
            f'/api/test-sessions/{meaning_session.data["id"]}/questions/{meaning_question["id"]}/response/',
            {'submitted_text': 'buồn'}, format='json',
        )
        meaning_result = self.client.post(
            f'/api/test-sessions/{meaning_session.data["id"]}/submit/', {}, format='json'
        )
        self.assertEqual(meaning_result.data['correct_count'], 1)

        card.back_content = 'Lõm - Buồn, suy sụp'
        card.save(update_fields=['back_content'])
        vocabulary_session = self.create_session(
            question_count=5, question_types=['written'], direction='back_to_front',
            shuffle_questions=False,
        )
        vocabulary_question = vocabulary_session.data['questions'][0]
        self.client.put(
            f'/api/test-sessions/{vocabulary_session.data["id"]}/questions/{vocabulary_question["id"]}/response/',
            {'submitted_text': 'ねせる'}, format='json',
        )
        vocabulary_result = self.client.post(
            f'/api/test-sessions/{vocabulary_session.data["id"]}/submit/', {}, format='json'
        )
        self.assertEqual(vocabulary_result.data['correct_count'], 1)

    def test_old_written_question_without_answer_spec_uses_safe_canonical_fallback(self):
        from api.models import TestQuestion

        created = self.create_session(
            question_count=5, question_types=['written'], direction='front_to_back',
            shuffle_questions=False,
        )
        question = TestQuestion.objects.get(pk=created.data['questions'][0]['id'])
        question.correct_answer_snapshot = 'Lõm - Buồn, suy sụp'
        question.accepted_answers_snapshot = {}
        question.save(update_fields=['correct_answer_snapshot', 'accepted_answers_snapshot'])
        self.client.put(
            f'/api/test-sessions/{created.data["id"]}/questions/{question.pk}/response/',
            {'submitted_text': 'buồn'}, format='json',
        )

        result = self.client.post(
            f'/api/test-sessions/{created.data["id"]}/submit/', {}, format='json'
        )
        self.assertEqual(result.data['correct_count'], 1)

    def test_true_false_and_multiple_choice_are_graded_only_on_submit(self):
        created = self.create_session(
            question_count=5,
            question_types=['true_false', 'multiple_choice'],
            direction='front_to_back',
            option_count=4,
            shuffle_questions=False,
        )
        session_id = created.data['id']
        from api.models import TestQuestion

        stored = list(TestQuestion.objects.filter(session_id=session_id).order_by('position'))
        for question in stored:
            payload = (
                {'selected_boolean': question.expected_boolean}
                if question.question_type == 'true_false'
                else {'selected_choice_id': question.correct_choice_id}
            )
            saved = self.client.put(
                f'/api/test-sessions/{session_id}/questions/{question.pk}/response/',
                payload,
                format='json',
            )
            self.assertNotIn('is_correct', saved.data)
        result = self.client.post(f'/api/test-sessions/{session_id}/submit/', {}, format='json')
        self.assertEqual(result.data['correct_count'], 5)

    def test_results_are_private_and_available_only_after_submit(self):
        created = self.create_session(question_count=5, question_types=['written'])
        session_id = created.data['id']
        self.assertEqual(self.client.get(f'/api/test-sessions/{session_id}/results/').status_code, 409)
        other_client = APIClient()
        other_client.force_authenticate(self.other)
        self.assertEqual(other_client.get(f'/api/test-sessions/{session_id}/').status_code, 404)
        self.assertEqual(other_client.post(f'/api/test-sessions/{session_id}/submit/').status_code, 404)

    def test_retry_incorrect_creates_new_draft_without_changing_original(self):
        created = self.create_session(
            question_count=5,
            question_types=['written'],
            direction='front_to_back',
            shuffle_questions=False,
        )
        session_id = created.data['id']
        first = created.data['questions'][0]
        self.client.put(
            f'/api/test-sessions/{session_id}/questions/{first["id"]}/response/',
            {'submitted_text': 'wrong'},
            format='json',
        )
        self.client.post(f'/api/test-sessions/{session_id}/submit/', {}, format='json')
        retry = self.client.post(f'/api/test-sessions/{session_id}/retry-incorrect/', {}, format='json')
        self.assertEqual(retry.status_code, 201)
        self.assertEqual(retry.data['source_session_id'], session_id)
        self.assertEqual(retry.data['actual_question_count'], 1)
        self.assertEqual(self.client.get(f'/api/test-sessions/{session_id}/results/').status_code, 200)

    def test_incorrect_questions_can_be_sent_to_a_new_learn_session(self):
        created = self.create_session(
            question_count=5,
            question_types=['written'],
            direction='front_to_back',
            shuffle_questions=False,
        )
        session_id = created.data['id']
        first = created.data['questions'][0]
        self.client.put(
            f'/api/test-sessions/{session_id}/questions/{first["id"]}/response/',
            {'submitted_text': 'wrong'},
            format='json',
        )
        self.client.post(f'/api/test-sessions/{session_id}/submit/', {}, format='json')

        response = self.client.post(
            f'/api/test-sessions/{session_id}/learn-incorrect/', {}, format='json'
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['total_cards'], 1)
        self.assertEqual(response.data['question_types'], ['multiple_choice', 'reading', 'written'])

    def test_delete_only_draft_and_public_deck_is_allowed(self):
        public = Deck.objects.create(user=self.other, title='Public', is_public=True)
        Card.objects.create(deck=public, front_content='one', back_content='một')
        response = self.client.post(
            f'/api/decks/{public.pk}/test-sessions/',
            self.payload(question_count=5, question_types=['written']),
            format='json',
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.client.delete(f'/api/test-sessions/{response.data["id"]}/').status_code, 204)


class DistractorFallbackTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='small', password='password')
        self.deck = Deck.objects.create(user=self.user, title='Small')
        self.card = Card.objects.create(deck=self.deck, front_content='cat', back_content='mèo')

    @override_settings(DISTRACTOR_CACHE_ENABLED=True, DISTRACTOR_SOURCE='ollama')
    @patch('api.services.test_mode.generate_ollama_distractors')
    def test_ollama_only_fills_missing_and_valid_results_are_cached(self, generate_ai):
        generate_ai.return_value = ['chó', 'chim', 'cá']
        from api.services.test_mode import build_distractors

        first = build_distractors(
            user=self.user,
            card=self.card,
            direction='front_to_back',
            correct_answer='mèo',
            count=3,
            difficulty='hard',
            rng=random.Random(1),
            allow_remote=True,
        )
        self.assertEqual(len(first), 3)
        generate_ai.assert_called_once()
        generate_ai.reset_mock()
        second = build_distractors(
            user=self.user,
            card=self.card,
            direction='front_to_back',
            correct_answer='mèo',
            count=3,
            difficulty='hard',
            rng=random.Random(1),
            allow_remote=True,
        )
        self.assertEqual(set(first), set(second))
        generate_ai.assert_not_called()

    @override_settings(DISTRACTOR_SOURCE='ollama', TEST_SESSION_SYNC_AI_DISTRACTORS=True)
    @patch('api.services.test_mode.generate_ollama_distractors', side_effect=Exception('offline'))
    def test_ai_failure_falls_back_to_written_question(self, _generate_ai):
        from api.services.test_mode import create_test_session

        session = create_test_session(
            user=self.user,
            deck=self.deck,
            options={
                'scope': 'all', 'question_count': 1,
                'question_types': ['multiple_choice'], 'direction': 'front_to_back',
                'option_count': 6, 'distractor_difficulty': 'hard',
                'shuffle_questions': False, 'shuffle_choices': True,
            },
            rng=random.Random(1),
        )
        question = session.questions.get()
        _generate_ai.assert_called_once()
        self.assertEqual(question.question_type, 'written')

class TestSessionPerformanceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='performance-tester', password='password')
        self.deck = Deck.objects.create(
            user=self.user,
            title='Performance deck',
            front_lang='English',
            back_lang='Vietnamese',
        )
        Card.objects.bulk_create([
            Card(deck=self.deck, front_content=f'word-{index}', back_content=f'nghĩa-{index}')
            for index in range(8)
        ])
        self.cards = list(self.deck.cards.order_by('id'))

    @staticmethod
    def options(**overrides):
        value = {
            'scope': 'all',
            'question_count': 5,
            'question_types': ['multiple_choice'],
            'direction': 'front_to_back',
            'option_count': 4,
            'distractor_difficulty': 'hard',
            'shuffle_questions': False,
            'shuffle_choices': False,
        }
        value.update(overrides)
        return value

    def seed_cached_distractors(self):
        rows = []
        for card in self.cards[:5]:
            fingerprint = _fingerprint(card.back_content)
            for index in range(3):
                text = f'lựa chọn cache {card.pk}-{index}'
                rows.append(DistractorCache(
                    card=card,
                    direction='front_to_back',
                    correct_answer_fingerprint=fingerprint,
                    distractor_text=text,
                    normalized_text=text,
                    source=DistractorCache.Source.DATABASE,
                    difficulty='hard',
                ))
        DistractorCache.objects.bulk_create(rows)

    @patch('api.services.test_mode._candidate_pool_for_test')
    def test_uses_prefetched_cache_before_a_candidate_pool_and_batches_usage_updates(self, candidate_pool):
        self.seed_cached_distractors()

        with CaptureQueriesContext(connection) as queries:
            session = create_test_session(user=self.user, deck=self.deck, options=self.options())

        self.assertIsNotNone(session)
        self.assertLessEqual(len(queries), 8)
        candidate_pool.assert_not_called()
        self.assertEqual(TestQuestion.objects.filter(session=session, question_type='multiple_choice').count(), 5)
        self.assertTrue(all(
            row.usage_count == 1
            for row in DistractorCache.objects.filter(card__in=self.cards[:5])
        ))

    @override_settings(DISTRACTOR_SOURCE='ollama', TEST_SESSION_SYNC_AI_DISTRACTORS=False)
    @patch('api.services.test_mode.generate_ollama_distractors')
    def test_test_creation_never_waits_for_ai_unless_explicitly_enabled(self, generate_ai):
        solo_deck = Deck.objects.create(
            user=self.user,
            title='Solo',
            front_lang='English',
            back_lang='Klingon',
        )
        solo_card = Card.objects.create(
            deck=solo_deck,
            front_content='cat',
            back_content='mèo',
        )
        generate_ai.return_value = ['chó', 'chim', 'cá']

        session = create_test_session(
            user=self.user,
            deck=solo_deck,
            options=self.options(question_count=1),
            cards_override=[solo_card],
        )

        generate_ai.assert_not_called()
        self.assertEqual(session.questions.get().question_type, TestQuestion.QuestionType.WRITTEN)
