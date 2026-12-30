from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from api.models import Card, Deck, LearnQuestion, LearnSession, LearnSessionCard, User
from api.serializers import LearnQuestionSerializer
from api.services.learn import build_question, validate_final_question_choices


class FinalQuestionChoiceValidatorTests(SimpleTestCase):
    def setUp(self):
        self.card = SimpleNamespace(
            pk=11,
            front_content='椅子',
            front_reading='いす',
        )

    def test_rejects_invalid_kanji_to_hiragana_snapshots(self):
        valid = [
            {'card_id': -1, 'text': 'きす'},
            {'card_id': -2, 'text': 'みす'},
            {'card_id': -3, 'text': 'にす'},
            {'card_id': 11, 'text': 'いす'},
        ]
        for choices in (
            valid[:3],
            valid + [{'card_id': -4, 'text': 'りす'}],
            valid[1:] + [{'card_id': 11, 'text': 'いす'}],
            valid[:-1] + [{'card_id': -4, 'text': 'イス'}],
            valid[:-1] + [{'card_id': -4, 'text': '椅子'}],
        ):
            with self.subTest(choices=choices):
                self.assertFalse(validate_final_question_choices(
                    LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
                    card=self.card,
                    correct_answer='いす',
                    choices=choices,
                    valid_target_readings=['いす'],
                ))

    def test_accepts_only_one_correct_unique_hiragana_snapshot(self):
        self.assertTrue(validate_final_question_choices(
            LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
            card=self.card,
            correct_answer='いす',
            choices=[
                {'card_id': -1, 'text': 'きす'},
                {'card_id': -2, 'text': 'みす'},
                {'card_id': -3, 'text': 'にす'},
                {'card_id': 11, 'text': 'いす'},
            ],
            valid_target_readings=['いす'],
        ))

    def test_rejects_invalid_hiragana_to_kanji_snapshot_shapes(self):
        valid = [
            {'choice_id': 'a', 'text': '机', '_candidate_id': 1},
            {'choice_id': 'b', 'text': '学校', '_candidate_id': 2},
            {'choice_id': 'c', 'text': '勉強', '_candidate_id': 3},
            {'choice_id': 'correct', 'text': '椅子'},
        ]
        for choices, correct_ids in (
            (valid[:3], ['correct']),
            (valid + [{'choice_id': 'e', 'text': '食べる', '_candidate_id': 4}], ['correct']),
            (valid[1:] + [{'choice_id': 'd', 'text': '椅子', '_candidate_id': 4}], ['correct']),
            (valid[:-1] + [{'choice_id': 'correct', 'text': '椅子'}], ['correct', 'a']),
            (valid[:2] + [{'choice_id': 'x', 'text': 'かな', '_candidate_id': 3}, valid[-1]], ['correct']),
            (valid[:-1] + [{'choice_id': 'correct', 'text': 'かな', '_candidate_id': 4}], ['correct']),
        ):
            with self.subTest(choices=choices, correct_ids=correct_ids):
                self.assertFalse(validate_final_question_choices(
                    LearnQuestion.QuestionType.READING_TO_KANJI,
                    card=self.card,
                    correct_answer='椅子',
                    choices=choices,
                    correct_choice_id='correct',
                    accepted_choice_ids=correct_ids,
                    choice_schema_version=2,
                ))


class FinalChoiceFallbackTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(username='final-choice-owner')
        deck = Deck.objects.create(
            user=user,
            title='Japanese',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        self.card = Card.objects.create(
            deck=deck,
            front_content='椅子',
            front_reading='いす',
            back_content='chair',
        )
        self.session = LearnSession.objects.create(
            user=user,
            deck=deck,
            scope=LearnSession.Scope.ALL,
            direction=LearnSession.Direction.FRONT_TO_BACK,
            enabled_question_types=[LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE],
            total_cards=1,
        )
        LearnSessionCard.objects.create(
            session=self.session,
            card=self.card,
            queue_position=0,
        )

    @patch('api.services.learn.resolve_card_reading_target')
    @patch('api.services.learn._reading_choice_distractors')
    def test_invalid_final_kanji_to_hiragana_choices_fall_back_to_typing(
        self,
        distractors,
        resolve_target,
    ):
        resolve_target.return_value = SimpleNamespace(
            error='',
            valid_readings=('いす',),
            hint='',
            hint_required=False,
            ambiguity_mode='reading_unique',
        )
        distractors.return_value = [
            {'card_id': -1, 'text': 'イス'},
            {'card_id': -2, 'text': 'みす'},
            {'card_id': -3, 'text': 'にす'},
        ]

        question = build_question(self.session)

        self.assertEqual(question.question_type, LearnQuestion.QuestionType.READING)
        self.assertEqual(question.choices, [])

    @patch('api.services.learn._reading_to_kanji_choices')
    def test_invalid_final_hiragana_to_kanji_choices_fall_back_to_typing(self, resolver):
        self.session.enabled_question_types = [
            LearnQuestion.QuestionType.READING_TO_KANJI,
        ]
        self.session.save(update_fields=['enabled_question_types'])
        resolver.return_value = {
            'choices': [
                {'choice_id': 'a', 'text': '机', '_candidate_id': 1},
                {'choice_id': 'b', 'text': '学校', '_candidate_id': 2},
                {'choice_id': 'c', 'text': '勉強', '_candidate_id': 3},
                {'choice_id': 'correct', 'text': '椅子'},
            ],
            'correct_choice_id': 'correct',
            'accepted_choice_ids': ['correct', 'a'],
            'choice_schema_version': 2,
        }

        question = build_question(self.session)

        self.assertEqual(question.question_type, LearnQuestion.QuestionType.WRITTEN)
        self.assertEqual(question.direction, LearnSession.Direction.BACK_TO_FRONT)
        self.assertEqual(question.correct_answer_snapshot, '椅子')
        self.assertEqual(question.choices, [])

    def test_serializer_hides_correct_and_candidate_internal_fields(self):
        question = LearnQuestion.objects.create(
            session=self.session,
            card=self.card,
            question_type=LearnQuestion.QuestionType.READING_TO_KANJI,
            direction=LearnSession.Direction.BACK_TO_FRONT,
            prompt_snapshot='いす',
            correct_answer_snapshot='椅子',
            choices=[
                {'choice_id': 'a', 'text': '机', '_candidate_id': 1},
                {'choice_id': 'correct', 'text': '椅子'},
            ],
            correct_choice_id='correct',
            accepted_choice_ids=['correct'],
        )

        payload = LearnQuestionSerializer(question).data

        self.assertNotIn('correct_answer_snapshot', payload)
        self.assertNotIn('correct_choice_id', payload)
        self.assertNotIn('accepted_choice_ids', payload)
        self.assertNotIn('_candidate_id', payload['choices'][0])
