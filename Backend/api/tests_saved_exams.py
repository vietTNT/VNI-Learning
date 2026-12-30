import random

from django.test import TestCase
from rest_framework.test import APIClient

from api.models import Card, CardExample, Deck, SavedExam, TestQuestion, TestSession, User
from api.services.saved_exams import QUESTION_TYPES, build_question_bank, cloze, start_exam
from api.services.test_mode import save_test_response, submit_test_session
from api.services.cloze_reading import masked_sentence_reading


class SavedExamTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user(username='exam-staff', is_staff=True)
        self.student = User.objects.create_user(username='exam-student')
        self.deck = Deck.objects.create(user=self.staff, title='N4 source', level='n4', front_lang='Japanese')
        self.deck2 = Deck.objects.create(user=self.staff, title='N1 source', level='n1', front_lang='Japanese')
        words = [('学校', 'がっこう', 'trường học'), ('病院', 'びょういん', 'bệnh viện'), ('銀行', 'ぎんこう', 'ngân hàng'), ('図書館', 'としょかん', 'thư viện'), ('公園', 'こうえん', 'công viên'), ('会社', 'かいしゃ', 'công ty')]
        self.cards = []
        for i, (word, reading, meaning) in enumerate(words):
            card = Card.objects.create(deck=self.deck if i < 3 else self.deck2, front_content=word, front_reading=reading, back_content=meaning)
            CardExample.objects.create(card=card, sentence=f'毎日、{word}へ行きます。', translation=f'Hằng ngày tôi đến {meaning}.')
            self.cards.append(card)
        self.client = APIClient()
        self.client.force_authenticate(self.staff)

    def create(self, **overrides):
        data = dict(title='Bài kiểm tra N3', level='n3', deck_ids=[self.deck.pk, self.deck2.pk], question_count=6, question_types=list(QUESTION_TYPES), is_public=False)
        data.update(overrides)
        return self.client.post('/api/exams/', data, format='json')

    def test_staff_can_create_cross_level_exam_and_bank_is_hidden(self):
        response = self.create()
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['level'], 'n3')
        self.assertNotIn('question_bank', response.data)
        exam = SavedExam.objects.get(pk=response.data['id'])
        self.assertEqual(set(row['kind'] for row in exam.question_bank), set(QUESTION_TYPES))
        self.assertEqual(set(exam.source_decks.values_list('level', flat=True)), {'n4', 'n1'})
        listing = self.client.get('/api/exams/')
        self.assertEqual(listing.data['results'][0]['id'], exam.pk)
        self.assertNotIn('question_bank', listing.data['results'][0])

    def test_ordinary_user_cannot_create_but_staff_can_select_foreign_private_decks(self):
        self.client.force_authenticate(self.student)
        self.assertEqual(self.create().status_code, 403)
        self.client.force_authenticate(self.staff)
        self.deck2.user = self.student
        self.deck2.save()
        response = self.create()
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(SavedExam.objects.get(pk=response.data['id']).source_decks.count(), 2)

    def test_source_decks_include_private_foreign_decks_for_staff_and_admin(self):
        self.deck.user = self.student
        self.deck.save()
        self.deck2.user = self.student
        self.deck2.save()
        for is_staff, is_superuser in [(True, False), (False, True)]:
            with self.subTest(is_staff=is_staff, is_superuser=is_superuser):
                self.staff.is_staff, self.staff.is_superuser = is_staff, is_superuser
                self.staff.save()
                response = self.client.get('/api/exams/source-decks/')
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data['count'], 2)
                self.assertEqual({row['id'] for row in response.data['results']}, {self.deck.pk, self.deck2.pk})
                for row in response.data['results']:
                    self.assertEqual(row['card_count'], 3)
                    self.assertEqual(row['author_name'], self.student.get_display_name())
                    self.assertNotIn('cards', row)
                    self.assertNotIn('email', row)
                self.assertEqual(self.create().status_code, 201)

    def test_source_decks_are_paginated_and_do_not_change_personal_library(self):
        Deck.objects.bulk_create([Deck(user=self.student, title=f'Private {i}') for i in range(101)])
        response = self.client.get('/api/exams/source-decks/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 103)
        self.assertEqual(len(response.data['results']), 100)
        next_page = self.client.get('/api/exams/source-decks/?page=2')
        self.assertEqual(len(next_page.data['results']), 3)
        self.assertEqual(self.client.get('/api/my-decks/').data['count'], 2)

    def test_source_decks_and_creation_reject_revoked_or_ordinary_roles(self):
        self.client.force_authenticate(self.student)
        self.assertEqual(self.client.get('/api/exams/source-decks/').status_code, 403)
        self.client.force_authenticate(None)
        self.assertIn(self.client.get('/api/exams/source-decks/').status_code, (401, 403))
        self.staff.is_staff = False
        self.staff.save()
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.client.get('/api/exams/source-decks/').status_code, 403)
        self.assertEqual(self.create().status_code, 403)

    def test_deleted_source_id_returns_validation_error(self):
        response = self.create(deck_ids=[self.deck.pk, 99999999])
        self.assertEqual(response.status_code, 400)
        self.assertEqual(SavedExam.objects.count(), 0)

    def test_superuser_without_staff_flag_can_create(self):
        self.staff.is_staff = False
        self.staff.is_superuser = True
        self.staff.save()
        self.assertEqual(self.create().status_code, 201)

    def test_private_visibility_and_ownership_enforced(self):
        exam_id = self.create().data['id']
        self.client.force_authenticate(self.student)
        self.assertEqual(self.client.get(f'/api/exams/{exam_id}/').status_code, 404)
        self.assertEqual(self.client.post(f'/api/exams/{exam_id}/start/').status_code, 404)
        self.assertEqual(self.client.get('/api/exams/?scope=public').data['count'], 0)
        self.assertEqual(self.client.patch(f'/api/exams/{exam_id}/', {'is_public': True}, format='json').status_code, 403)
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.client.patch(f'/api/exams/{exam_id}/', {'is_public': True}, format='json').status_code, 200)
        self.client.force_authenticate(self.student)
        self.assertEqual(self.client.get('/api/exams/?scope=public').data['count'], 1)
        attempt = self.client.post(f'/api/exams/{exam_id}/start/')
        self.assertEqual(attempt.status_code, 201, attempt.data)
        self.assertEqual(self.client.get('/api/exams/').data['count'], 0)
        self.student.is_staff = True
        self.student.save()
        self.assertEqual(self.client.patch(f'/api/exams/{exam_id}/', {'is_public': False}, format='json').status_code, 404)
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.client.get(f"/api/test-sessions/{attempt.data['id']}/").status_code, 404)
        self.client.patch(f'/api/exams/{exam_id}/', {'is_public': False}, format='json')
        self.client.force_authenticate(self.student)
        self.assertEqual(self.client.get(f"/api/test-sessions/{attempt.data['id']}/").status_code, 404)

    def test_attempt_snapshot_shuffles_and_grades_all_types(self):
        exam = SavedExam.objects.get(pk=self.create().data['id'])
        first = start_exam(exam, self.staff, rng=random.Random(12))
        second = start_exam(exam, self.staff, rng=random.Random(88))
        self.assertNotEqual(list(first.questions.values_list('prompt_snapshot', flat=True)), list(second.questions.values_list('prompt_snapshot', flat=True)))
        first_choices = {q.prompt_snapshot: q.choices for q in first.questions.all() if q.choices}
        second_choices = {q.prompt_snapshot: q.choices for q in second.questions.all() if q.choices}
        self.assertTrue(any([x['text'] for x in first_choices[key]] != [x['text'] for x in second_choices[key]] for key in first_choices))
        draft = self.client.get(f'/api/test-sessions/{first.pk}/')
        self.assertEqual(draft.status_code, 200, draft.data)
        self.assertEqual(draft.data['exam_title'], exam.title)
        for row in draft.data['questions']:
            self.assertNotIn('correct_answer_snapshot', row)
            self.assertNotIn('correct_choice_id', row)
            self.assertNotIn('accepted_answers_snapshot', row)
        self.assertEqual(draft.data['questions'], self.client.get(f'/api/test-sessions/{first.pk}/').data['questions'])
        for question in first.questions.all():
            if question.question_type == 'multiple_choice':
                self.assertEqual(len(question.choices), 4)
                self.assertEqual(len({c['text'] for c in question.choices}), 4)
                payload = {'selected_choice_id': question.correct_choice_id}
            elif question.question_type == 'true_false':
                payload = {'selected_boolean': question.expected_boolean}
            else:
                payload = {'submitted_text': question.correct_answer_snapshot}
            saved = self.client.put(f'/api/test-sessions/{first.pk}/questions/{question.pk}/response/', payload, format='json')
            self.assertEqual(saved.status_code, 200, saved.data)
        graded = self.client.post(f'/api/test-sessions/{first.pk}/submit/')
        self.assertEqual(graded.status_code, 200, graded.data)
        self.assertEqual(graded.data['score'], 100)
        self.assertEqual(self.client.post(f'/api/test-sessions/{first.pk}/learn-incorrect/').status_code, 400)
        self.assertEqual(self.client.post(f'/api/test-sessions/{first.pk}/retry-incorrect/').status_code, 400)

    def test_invalid_counts_types_and_insufficient_data_do_not_create_exam(self):
        for data in [dict(question_count=0), dict(question_count=201), dict(question_count=1), dict(question_count=1.5), dict(question_types=[]), dict(question_types=['unknown']), dict(title=' '), dict(question_count=50)]:
            with self.subTest(data=data):
                self.assertEqual(self.create(**data).status_code, 400)
        CardExample.objects.all().delete()
        self.assertEqual(self.create(question_types=['cloze']).status_code, 400)
        self.assertEqual(SavedExam.objects.count(), 0)

    def test_cloze_highlight_handles_inflection_and_skips_invalid_or_ambiguous_data(self):
        card = self.cards[0]
        card.front_content = '食べる'
        card.save()
        example = card.examples.get()
        example.sentence = '昨日パンを食べました。'
        example.translation = 'Hôm qua tôi đã ăn bánh mì.'
        example.highlight = {'start': 5, 'end': 10, 'text': '食べました'}
        example.save()
        self.assertEqual(cloze(card), ('昨日パンを＿＿＿。', '食べました', example.translation))
        example.highlight['start'] = 2
        example.save()
        self.assertIsNone(cloze(card))
        example.highlight = None
        example.sentence = '食べる、食べる。'
        example.save()
        self.assertIsNone(cloze(card))

    def test_homophones_never_become_distractors(self):
        Card.objects.create(deck=self.deck, front_content='校校', front_reading='がっこう', back_content='khác')
        bank = build_question_bank([self.deck, self.deck2], ['hiragana_to_kanji'], 6)
        row = next(row for row in bank if row['prompt'] == 'がっこう')
        self.assertFalse(set(row['distractors']) & {'学校', '校校'})

    def test_exam_remains_usable_after_source_deck_deleted(self):
        exam = SavedExam.objects.get(pk=self.create().data['id'])
        self.deck.delete()
        self.deck2.delete()
        response = self.client.post(f'/api/exams/{exam.pk}/start/')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(len(response.data['questions']), 6)
        self.assertFalse(TestQuestion.objects.filter(session_id=response.data['id'], card__isnull=False).exists())

    def test_cloze_does_not_remove_a_substring_inside_a_compound(self):
        card = self.cards[0]
        card.front_content = '学'
        card.save()
        self.assertIsNone(cloze(card))

    def test_cloze_translation_distinguishes_identical_blank_sentences(self):
        response = self.create(question_types=['cloze'], question_count=6)
        self.assertEqual(response.status_code, 201, response.data)
        bank = SavedExam.objects.get(pk=response.data['id']).question_bank
        self.assertEqual(len({row['answer'] for row in bank}), 6)

    def test_reading_questions_skip_embedded_reading_annotations(self):
        self.cards[0].front_content = '学校（がっこう）'
        self.cards[0].save()
        bank = build_question_bank([self.deck, self.deck2], ['kanji_to_hiragana'], 5)
        self.assertFalse(any('がっこう' in row['prompt'] for row in bank))

    def test_stale_draft_cannot_overwrite_a_submitted_answer(self):
        exam = SavedExam.objects.get(pk=self.create().data['id'])
        session = start_exam(exam, self.staff)
        question = session.questions.first()
        submit_test_session(session)
        with self.assertRaises(ValueError):
            save_test_response(session=session, question=question, data={'submitted_text': 'late answer'})

    def test_cloze_choices_mask_reading_and_only_reveal_explanations_after_submit(self):
        example = self.cards[0].examples.get()
        example.reading = 'まいにち、がっこうへいきます。'
        example.save()
        response = self.create(question_types=['cloze'], question_count=6)
        exam = SavedExam.objects.get(pk=response.data['id'])
        session = start_exam(exam, self.staff)
        question = session.questions.get(card=self.cards[0])
        self.assertEqual(question.question_type, 'multiple_choice')
        self.assertEqual(len(question.choices), 4)
        self.assertEqual(question.prompt_reading_snapshot, 'まいにち、＿＿＿へいきます。')
        draft = self.client.get(f'/api/test-sessions/{session.pk}/').data
        for row in draft['questions']:
            self.assertNotIn('explanation_snapshot', row)
            self.assertNotIn('correct_choice_id', row)
        self.assertNotIn('がっこう', str(draft))
        self.assertEqual(self.client.get(f'/api/test-sessions/{session.pk}/results/').status_code, 409)
        self.cards[0].back_content = 'changed source'
        self.cards[0].save()
        saved = self.client.put(f'/api/test-sessions/{session.pk}/questions/{question.pk}/response/', {'selected_choice_id': question.correct_choice_id}, format='json')
        self.assertEqual(saved.status_code, 200)
        result = self.client.post(f'/api/test-sessions/{session.pk}/submit/').data
        row = next(row for row in result['questions'] if row['id'] == question.pk)
        self.assertTrue(row['response']['is_correct'])
        self.assertEqual(row['explanation_snapshot']['sentence'], '毎日、学校へ行きます。')
        self.assertEqual(row['explanation_snapshot']['vocabulary_meaning'], 'trường học')
        self.assertEqual(row['explanation_snapshot']['vocabulary_reading'], 'がっこう')

    def test_masked_reading_covers_inflected_word_and_rejects_uncertain_alignment(self):
        self.assertEqual(masked_sentence_reading('昨日パンを食べました。', 'きのうパンをたべました。', 5, 10), 'きのうぱんを＿＿＿。')
        self.assertEqual(masked_sentence_reading('毎日、学校へ行きます。', 'incorrect', 3, 5), '')
        self.assertEqual(masked_sentence_reading('学校へ行きます。', '', 0, 2), '')

    def test_old_written_cloze_exam_upgrades_new_attempt_but_preserves_old_attempt(self):
        exam = SavedExam.objects.get(pk=self.create(question_types=['cloze'], question_count=6).data['id'])
        old_session = TestSession.objects.create(user=self.staff, exam=exam, direction='front_to_back')
        old_question = TestQuestion.objects.create(
            session=old_session, card=self.cards[0], position=0, question_type='written',
            exam_question_type='cloze', direction='front_to_back',
            prompt_snapshot='毎日、＿＿＿へ行きます。', correct_answer_snapshot='学校',
        )
        save_test_response(session=old_session, question=old_question, data={'submitted_text': '学校'})
        for row in exam.question_bank:
            row['question_type'] = 'written'
            row['distractors'] = []
            row.pop('explanation', None)
            row.pop('prompt_reading', None)
        exam.save()
        session = start_exam(exam, self.staff)
        self.assertTrue(all(q.question_type == 'multiple_choice' and len(q.choices) == 4 for q in session.questions.all()))
        exam.refresh_from_db()
        self.assertTrue(all(row['question_type'] == 'multiple_choice' for row in exam.question_bank))
        old_question.refresh_from_db()
        self.assertEqual(old_question.question_type, 'written')
        self.assertEqual(old_question.response.submitted_text, '学校')

    def test_single_cloze_uses_source_words_without_examples_as_distractors(self):
        CardExample.objects.exclude(card=self.cards[0]).delete()
        response = self.create(question_types=['cloze'], question_count=1)
        self.assertEqual(response.status_code, 201, response.data)
        exam = SavedExam.objects.get(pk=response.data['id'])
        self.assertEqual(len(exam.question_bank[0]['distractors']), 3)

    def test_maximum_question_count_is_selected_card_count_not_fixed_200(self):
        decks = [Deck.objects.create(user=self.staff, title=f'100 words {i}') for i in range(3)]
        Card.objects.bulk_create([Card(deck=deck, front_content=f'word {i}-{n}', back_content=f'meaning {i}-{n}') for i, deck in enumerate(decks) for n in range(100)])
        response = self.create(deck_ids=[deck.pk for deck in decks], question_count=300, question_types=['written'])
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(len(SavedExam.objects.get(pk=response.data['id']).question_bank), 300)
        rejected = self.create(deck_ids=[deck.pk for deck in decks], question_count=301, question_types=['written', 'multiple_choice'])
        self.assertEqual(rejected.status_code, 400)
        self.assertIn('300', str(rejected.data))

    def test_only_staff_owner_can_delete_exam_and_attempts(self):
        exam = SavedExam.objects.get(pk=self.create().data['id'])
        session = start_exam(exam, self.staff)
        self.student.is_staff = True
        self.student.save()
        self.client.force_authenticate(self.student)
        self.assertEqual(self.client.delete(f'/api/exams/{exam.pk}/').status_code, 404)
        self.staff.is_staff = False
        self.staff.save()
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.client.delete(f'/api/exams/{exam.pk}/').status_code, 403)
        self.staff.is_staff = True
        self.staff.save()
        self.assertEqual(self.client.delete(f'/api/exams/{exam.pk}/').status_code, 204)
        self.assertFalse(SavedExam.objects.filter(pk=exam.pk).exists())
        self.assertFalse(TestSession.objects.filter(pk=session.pk).exists())
