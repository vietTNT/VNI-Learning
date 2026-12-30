import random

from django.test import TestCase, override_settings

from api.models import (
    Card,
    Deck,
    LearnQuestion,
    LearnSession,
    LearnSessionCard,
    ReadingDistractorAssignment,
    User,
)
from api.services.distractor_resolver import resolve_reading_choices
from api.services.learn import build_question


@override_settings(
    DISTRACTOR_PRECOMPUTE_ENABLED=False,
    LEARN_AI_READING_DISTRACTORS_ENABLED=True,
    DISTRACTOR_SOURCE='hybrid',
)
class ReadingDistractorResolverTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='resolver-owner',
            password='test-password',
        )
        self.deck = Deck.objects.create(
            user=self.user,
            title='Resolver deck',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        self.source = Card.objects.create(
            deck=self.deck,
            front_content='\u4e8b\u524d\u306b',
            front_reading='\u3058\u305c\u3093\u306b',
            back_content='beforehand',
        )

    def _session(self):
        session = LearnSession.objects.create(
            user=self.user,
            deck=self.deck,
            scope=LearnSession.Scope.ALL,
            direction=LearnSession.Direction.FRONT_TO_BACK,
            enabled_question_types=[LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE],
            total_cards=1,
        )
        LearnSessionCard.objects.create(
            session=session,
            card=self.source,
            queue_position=0,
        )
        return session

    def test_same_deck_values_are_not_promoted_without_jmdict_evidence(self):
        for index, reading in enumerate(('\u3057\u305b\u3093\u306b', '\u307f\u3066\u3093\u306b', '\u306b\u3081\u3093\u306b')):
            Card.objects.create(
                deck=self.deck,
                front_content=f'\u5019\u88dc{index}',
                front_reading=reading,
                back_content=f'candidate {index}',
            )

        question = build_question(self._session(), rng=random.Random(4))

        self.assertEqual(question.question_type, LearnQuestion.QuestionType.WRITTEN)
        self.assertEqual(question.correct_answer_snapshot, 'beforehand')
        self.assertEqual(question.choices, [])
        self.assertEqual(resolve_reading_choices(self.source, allow_ai=True), [])
        self.assertEqual(
            ReadingDistractorAssignment.objects.filter(
                distractor_set__card=self.source,
                validation_status=ReadingDistractorAssignment.ValidationStatus.ACCEPTED,
            ).count(),
            0,
        )

    def test_non_japanese_deck_is_not_repaired(self):
        self.deck.front_lang = 'English'
        self.deck.save(update_fields=['front_lang'])

        self.assertEqual(resolve_reading_choices(self.source), [])
