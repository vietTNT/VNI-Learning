from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from api.models import (
    Card,
    Deck,
    DeckDistractorRebuildJob,
    HiraganaKanjiDistractorSet,
    LearnQuestion,
    LearnSession,
    LearnSessionCard,
    ReadingDistractorSet,
    User,
)
from api.services.distractor_generation import (
    card_fingerprint,
    enqueue_dictionary_distractor_rebuilds,
)
from api.services.hiragana_kanji_distractors import prompt_fingerprint
from api.services.learn import build_question, grade_question
from api.services.reading_distractors import reading_pool_fingerprint


class PoolFingerprintVersioningTests(SimpleTestCase):
    def setUp(self):
        self.card = SimpleNamespace(
            deck=SimpleNamespace(id=8, level='n3', front_lang='Japanese', back_lang='Vietnamese'),
            deck_id=8,
            front_content='椅子',
            front_reading='いす',
            back_content='chair',
            example_sentence='椅子です。',
        )

    def test_reading_pool_fingerprint_tracks_content_reading_level_dictionary_and_rules(self):
        snapshot_v1 = SimpleNamespace(source_dictionary='jmdict', source_version='v1')
        baseline = reading_pool_fingerprint(self.card, snapshot_v1)

        self.card.front_content = '机'
        self.assertNotEqual(baseline, reading_pool_fingerprint(self.card, snapshot_v1))
        self.card.front_content = '椅子'
        self.card.front_reading = 'つくえ'
        self.assertNotEqual(baseline, reading_pool_fingerprint(self.card, snapshot_v1))
        self.card.front_reading = 'いす'
        self.card.deck.level = 'n2'
        self.assertNotEqual(baseline, reading_pool_fingerprint(self.card, snapshot_v1))
        self.card.deck.level = 'n3'
        self.card.back_content = 'seat'
        self.assertNotEqual(baseline, reading_pool_fingerprint(self.card, snapshot_v1))
        self.card.back_content = 'chair'
        self.assertNotEqual(
            baseline,
            reading_pool_fingerprint(
                self.card,
                SimpleNamespace(source_dictionary='jmdict', source_version='v2'),
            ),
        )
        with patch('api.services.reading_distractors.HIRAGANA_RULE_VERSION', 'changed'):
            self.assertNotEqual(baseline, reading_pool_fingerprint(self.card, snapshot_v1))

    def test_reverse_pool_and_job_fingerprints_track_rule_and_dictionary_versions(self):
        snapshot = SimpleNamespace(source_version='v1')
        baseline_reverse = prompt_fingerprint(self.card, snapshot)
        with patch(
            'api.services.hiragana_kanji_distractors.HIRAGANA_RULE_VERSION',
            'changed',
            create=True,
        ):
            self.assertNotEqual(baseline_reverse, prompt_fingerprint(self.card, snapshot))

        with patch(
            'api.services.distractor_generation.active_jmdict_snapshot',
            return_value=SimpleNamespace(source_version='v1'),
            create=True,
        ):
            baseline_job = card_fingerprint(
                self.card,
                pipeline='kanji_to_hiragana',
                algorithm_version='test',
            )
        with patch(
            'api.services.distractor_generation.active_jmdict_snapshot',
            return_value=SimpleNamespace(source_version='v2'),
            create=True,
        ):
            self.assertNotEqual(
                baseline_job,
                card_fingerprint(
                    self.card,
                    pipeline='kanji_to_hiragana',
                    algorithm_version='test',
                ),
            )


class PoolInvalidationLifecycleTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(username='pool-version-owner')
        self.deck = Deck.objects.create(
            user=user,
            title='Pool versions',
            level=Deck.Level.N3,
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        self.card = Card.objects.create(
            deck=self.deck,
            front_content='椅子',
            front_reading='いす',
            back_content='chair',
        )

    def test_dictionary_invalidation_enqueues_a_durable_deck_rebuild(self):
        queued = enqueue_dictionary_distractor_rebuilds()

        self.assertEqual(queued, 1)
        self.assertEqual(
            DeckDistractorRebuildJob.objects.get(deck=self.deck).status,
            DeckDistractorRebuildJob.Status.QUEUED,
        )

    def test_card_content_and_reading_changes_stale_both_pools_and_enqueue(self):
        ReadingDistractorSet.objects.create(
            card=self.card,
            status=ReadingDistractorSet.Status.COMPLETED,
        )
        HiraganaKanjiDistractorSet.objects.filter(card=self.card).update(
            status=HiraganaKanjiDistractorSet.Status.COMPLETED,
        )

        with self.captureOnCommitCallbacks(execute=True):
            self.card.front_content = '机'
            self.card.save(update_fields=['front_content'])

        reading_set = ReadingDistractorSet.objects.get(card=self.card)
        reverse_set = HiraganaKanjiDistractorSet.objects.get(card=self.card)
        self.assertEqual(reading_set.status, ReadingDistractorSet.Status.QUEUED)
        self.assertEqual(reverse_set.status, HiraganaKanjiDistractorSet.Status.STALE)
        self.assertEqual(
            DeckDistractorRebuildJob.objects.get(deck=self.deck).status,
            DeckDistractorRebuildJob.Status.QUEUED,
        )

        ReadingDistractorSet.objects.filter(card=self.card).update(
            status=ReadingDistractorSet.Status.COMPLETED,
        )
        HiraganaKanjiDistractorSet.objects.filter(card=self.card).update(
            status=HiraganaKanjiDistractorSet.Status.COMPLETED,
        )
        with self.captureOnCommitCallbacks(execute=True):
            self.card.front_reading = 'つくえ'
            self.card.save(update_fields=['front_reading'])

        self.assertEqual(
            ReadingDistractorSet.objects.get(card=self.card).status,
            ReadingDistractorSet.Status.QUEUED,
        )
        self.assertEqual(
            HiraganaKanjiDistractorSet.objects.get(card=self.card).status,
            HiraganaKanjiDistractorSet.Status.STALE,
        )

    def test_issued_hiragana_to_kanji_snapshot_survives_a_stale_pool_and_grades_from_snapshot(self):
        session = LearnSession.objects.create(
            user=self.deck.user,
            deck=self.deck,
            scope=LearnSession.Scope.ALL,
            direction=LearnSession.Direction.FRONT_TO_BACK,
            enabled_question_types=[LearnQuestion.QuestionType.READING_TO_KANJI],
            total_cards=1,
        )
        LearnSessionCard.objects.create(session=session, card=self.card, queue_position=0)
        question = LearnQuestion.objects.create(
            session=session,
            card=self.card,
            question_type=LearnQuestion.QuestionType.READING_TO_KANJI,
            direction=LearnSession.Direction.BACK_TO_FRONT,
            prompt_snapshot='いす',
            correct_answer_snapshot='椅子',
            choices=[
                {'choice_id': 'a', 'text': '机', '_candidate_id': 1},
                {'choice_id': 'b', 'text': '学校', '_candidate_id': 2},
                {'choice_id': 'c', 'text': '勉強', '_candidate_id': 3},
                {'choice_id': 'correct', 'text': '椅子'},
            ],
            correct_choice_id='correct',
            accepted_choice_ids=['correct'],
            choice_schema_version=2,
        )
        original_choices = question.choices
        HiraganaKanjiDistractorSet.objects.filter(card=self.card).update(
            status=HiraganaKanjiDistractorSet.Status.STALE,
        )

        resumed = build_question(session)
        graded = grade_question(
            session=session,
            question_id=resumed.pk,
            selected_choice_id='correct',
        )

        self.assertEqual(resumed.pk, question.pk)
        self.assertEqual(resumed.choices, original_choices)
        self.assertTrue(graded.is_correct)
