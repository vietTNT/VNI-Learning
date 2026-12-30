import os
from unittest import skipUnless

from django.db import connection
from django.test import TestCase

from api.models import Card, Deck, LearnQuestion, LearnSession, User
from api.services.reading_distractors import (
    INSUFFICIENT_DISAMBIGUATION_EVIDENCE,
    MEANING_DISAMBIGUATED,
    PRONUNCIATION_VARIANT_AMBIGUOUS,
    READING_UNIQUE,
    SOURCE_INVALID,
)


PERSISTED_AMBIGUITY_MODES = (
    "",
    READING_UNIQUE,
    MEANING_DISAMBIGUATED,
    PRONUNCIATION_VARIANT_AMBIGUOUS,
    INSUFFICIENT_DISAMBIGUATION_EVIDENCE,
    SOURCE_INVALID,
    "meaning_required",
    "unique_reading",
    "homophone_with_meaning_hint",
    "context_disambiguated",
    "ambiguous_unusable",
    "fallback_written_kanji",
    "fallback_written_reading",
)
MAX_CURRENT_AMBIGUITY_MODE_LENGTH = max(map(len, PERSISTED_AMBIGUITY_MODES))


@skipUnless(
    os.getenv("RUN_MYSQL_SCHEMA_TESTS") == "1",
    "Set RUN_MYSQL_SCHEMA_TESTS=1 against the isolated MySQL test database.",
)
class MySQLAmbiguityModeSchemaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username="mysql-ambiguity")
        cls.deck = Deck.objects.create(user=cls.user, title="MySQL ambiguity")
        cls.card = Card.objects.create(
            deck=cls.deck,
            front_content="注ぐ",
            front_reading="つぐ",
            back_content="rót",
        )
        cls.session = LearnSession.objects.create(
            user=cls.user,
            deck=cls.deck,
            scope=LearnSession.Scope.ALL,
            direction=LearnSession.Direction.FRONT_TO_BACK,
            enabled_question_types=[LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE],
            total_cards=1,
        )

    def create_question(self, ambiguity_mode):
        return LearnQuestion.objects.create(
            session=self.session,
            card=self.card,
            question_type=LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
            direction=LearnSession.Direction.FRONT_TO_BACK,
            prompt_snapshot=self.card.front_content,
            correct_answer_snapshot=self.card.front_reading,
            ambiguity_mode=ambiguity_mode,
        )

    def test_original_v9_blocker_round_trips_exactly_on_mysql(self):
        question = self.create_question(INSUFFICIENT_DISAMBIGUATION_EVIDENCE)

        question.refresh_from_db()

        self.assertEqual(
            question.ambiguity_mode,
            INSUFFICIENT_DISAMBIGUATION_EVIDENCE,
        )

    def test_mysql_column_and_model_cover_every_known_persisted_value(self):
        field = LearnQuestion._meta.get_field("ambiguity_mode")
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT DATA_TYPE, CHARACTER_MAXIMUM_LENGTH
                FROM information_schema.columns
                WHERE table_schema = DATABASE()
                  AND table_name = %s
                  AND column_name = %s
                """,
                [LearnQuestion._meta.db_table, "ambiguity_mode"],
            )
            data_type, maximum_length = cursor.fetchone()

        self.assertEqual(data_type.casefold(), "varchar")
        self.assertGreaterEqual(field.max_length, MAX_CURRENT_AMBIGUITY_MODE_LENGTH)
        self.assertGreaterEqual(maximum_length, MAX_CURRENT_AMBIGUITY_MODE_LENGTH)
        self.assertEqual(field.max_length, maximum_length)

    def test_all_known_modes_round_trip_without_truncation(self):
        for value in PERSISTED_AMBIGUITY_MODES:
            with self.subTest(value=value, length=len(value)):
                question = self.create_question(value)
                question.refresh_from_db()
                self.assertEqual(question.ambiguity_mode, value)
