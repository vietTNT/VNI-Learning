import random
import re

from django.test import TestCase

from api.models import Card, Deck, LearnQuestion, LearnSession, LearnSessionCard, User
from api.serializers import LearnQuestionSerializer
from api.services.learn import QuestionAlreadyAnswered, grade_question


OPAQUE_CHOICE_ID = re.compile(r"^[0-9a-f]{64}$")


class LearnChoiceIdSecurityTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="choice-security")
        self.deck = Deck.objects.create(
            user=self.user,
            title="Choice security",
            front_lang="Japanese",
            back_lang="Vietnamese",
        )
        self.card = Card.objects.create(
            deck=self.deck,
            front_content="注ぐ",
            front_reading="つぐ",
            back_content="rót",
        )
        self.session = LearnSession.objects.create(
            user=self.user,
            deck=self.deck,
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

    def make_question(self, *, card_ids=None):
        ids = card_ids or [self.card.pk, -7, -800, -90000]
        return LearnQuestion.objects.create(
            session=self.session,
            card=self.card,
            question_type=LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
            direction=LearnSession.Direction.FRONT_TO_BACK,
            prompt_snapshot="注ぐ",
            correct_answer_snapshot="つぐ",
            choices=[
                {"card_id": ids[0], "text": "つぐ"},
                {"card_id": ids[1], "text": "すぐ"},
                {"card_id": ids[2], "text": "ぬぐ"},
                {"card_id": ids[3], "text": "ぶぐ"},
            ],
            accepted_orthographies=["つぐ", "そそぐ"],
        )

    def public_choices(self, question):
        return LearnQuestionSerializer(question).data["choices"]

    def test_pre_submit_choices_expose_only_uniform_opaque_ids(self):
        question = self.make_question()

        choices = self.public_choices(question)

        self.assertEqual(len(choices), 4)
        self.assertEqual(len({choice["choice_id"] for choice in choices}), 4)
        self.assertTrue(all(OPAQUE_CHOICE_ID.fullmatch(choice["choice_id"]) for choice in choices))
        self.assertTrue(all("card_id" not in choice for choice in choices))
        self.assertTrue(all(set(choice) == {"choice_id", "text"} for choice in choices))

    def test_internal_sign_and_length_do_not_change_public_id_shape(self):
        question = self.make_question(card_ids=[self.card.pk, -1, -123456789, -2**62])

        public_ids = [choice["choice_id"] for choice in self.public_choices(question)]

        self.assertEqual({len(value) for value in public_ids}, {64})
        self.assertEqual({value[:1].isdigit() for value in public_ids}, {True, False})
        self.assertTrue(all("-" not in value for value in public_ids))

    def test_correct_and_incorrect_opaque_submissions_are_graded_server_side(self):
        correct_question = self.make_question()
        correct_id = next(
            choice["choice_id"]
            for choice in self.public_choices(correct_question)
            if choice["text"] == "つぐ"
        )

        correct = grade_question(
            session=self.session,
            question_id=correct_question.pk,
            selected_choice_id=correct_id,
            rng=random.Random(1),
        )

        self.assertTrue(correct.is_correct)
        self.assertEqual(correct.selected_choice_id, correct_id)

        incorrect_question = self.make_question()
        wrong_id = next(
            choice["choice_id"]
            for choice in self.public_choices(incorrect_question)
            if choice["text"] == "ぬぐ"
        )
        incorrect = grade_question(
            session=self.session,
            question_id=incorrect_question.pk,
            selected_choice_id=wrong_id,
            rng=random.Random(1),
        )
        self.assertFalse(incorrect.is_correct)

    def test_unknown_cross_question_and_internal_ids_are_rejected(self):
        first = self.make_question()
        first_token = self.public_choices(first)[0]["choice_id"]
        second = self.make_question()

        with self.assertRaisesMessage(ValueError, "selected_choice_id"):
            grade_question(
                session=self.session,
                question_id=second.pk,
                selected_choice_id=first_token,
            )
        with self.assertRaisesMessage(ValueError, "selected_choice_id"):
            grade_question(
                session=self.session,
                question_id=second.pk,
                selected_choice_id="0" * 64,
            )
        with self.assertRaisesMessage(ValueError, "selected_choice_id"):
            grade_question(
                session=self.session,
                question_id=second.pk,
                selected_card_id=self.card.pk,
            )

    def test_replay_keeps_existing_conflict_contract(self):
        question = self.make_question()
        correct_id = next(
            choice["choice_id"]
            for choice in self.public_choices(question)
            if choice["text"] == "つぐ"
        )
        grade_question(
            session=self.session,
            question_id=question.pk,
            selected_choice_id=correct_id,
        )

        with self.assertRaises(QuestionAlreadyAnswered):
            grade_question(
                session=self.session,
                question_id=question.pk,
                selected_choice_id=correct_id,
            )

    def test_large_sample_has_no_public_id_role_marker(self):
        tokens_by_role = {"correct": [], "distractor": []}
        for index in range(100):
            question = self.make_question(
                card_ids=[self.card.pk, -(index + 1), -(index + 1001), -(index + 100001)],
            )
            for choice in self.public_choices(question):
                role = "correct" if choice["text"] == "つぐ" else "distractor"
                tokens_by_role[role].append(choice["choice_id"])

        for values in tokens_by_role.values():
            self.assertTrue(all(OPAQUE_CHOICE_ID.fullmatch(value) for value in values))
            self.assertEqual({len(value) for value in values}, {64})
        self.assertEqual(
            {value[:1].isdigit() for value in tokens_by_role["correct"]},
            {True, False},
        )
        self.assertEqual(
            {value[:1].isdigit() for value in tokens_by_role["distractor"]},
            {True, False},
        )
