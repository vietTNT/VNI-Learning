import json
import random
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from api.models import (
    Card,
    Deck,
    DistractorGenerationJob,
    HiraganaKanjiDistractorSet,
    LearnQuestion,
    LearnSession,
    LearnSessionCard,
    ReadingDistractorSet,
    User,
)
from api.services.distractor_generation import enqueue_card_distractor_generation
from api.services.hiragana_kanji_distractors import PrecomputeResult as ReversePrecomputeResult
from api.services.learn import build_question, create_learn_session
from api.services.lexicon import (
    contains_kanji,
    contains_katakana,
    is_kanji_reading_eligible,
)
from api.services.query_batches import queryset_batches
from api.services.reading_distractors import precompute_card


class KanjiReadingEligibilityTests(SimpleTestCase):
    def test_unicode_han_terms_are_eligible(self):
        for written, reading in [
            ('引く', 'ひく'),
            ('食べる', 'たべる'),
            ('お土産', 'おみやげ'),
            ('時々', 'ときどき'),
            ('  日本語  ', 'にほんご'),
            ('㐀う', 'きゅう'),
        ]:
            with self.subTest(written=written):
                card = SimpleNamespace(front_content=written, front_reading=reading)
                self.assertTrue(contains_kanji(written))
                self.assertTrue(is_kanji_reading_eligible(card))

    def test_non_han_terms_are_ineligible(self):
        for written in [
            'たまに',
            'ありがとう',
            'カタカナ',
            'hello',
            '123！？ー',
            '',
            '   ',
            '々',
            'ー・、。',
        ]:
            with self.subTest(written=written):
                card = SimpleNamespace(front_content=written, front_reading='たまに')
                self.assertFalse(contains_kanji(written))
                self.assertFalse(is_kanji_reading_eligible(card))

    def test_kanji_without_a_valid_hiragana_reading_is_ineligible(self):
        for reading in ['', '   ', 'latin', '123', 'カナ']:
            with self.subTest(reading=reading):
                card = SimpleNamespace(front_content='引く', front_reading=reading)
                self.assertFalse(is_kanji_reading_eligible(card))
    def test_mixed_kanji_katakana_terms_are_ineligible_for_both_reading_directions(self):
        card = SimpleNamespace(
            front_content='\u6f22\u5b57\u30ab\u30ca',
            front_reading='\u304b\u3093\u3058\u304b\u306a',
        )

        self.assertTrue(contains_kanji(card.front_content))
        self.assertTrue(contains_katakana(card.front_content))
        self.assertFalse(is_kanji_reading_eligible(card))

    def test_middle_dot_between_kanji_spellings_is_not_katakana(self):
        card = SimpleNamespace(
            front_content='測る・計る・量る',
            front_reading='はかる',
        )

        self.assertFalse(contains_katakana(card.front_content))
        self.assertTrue(is_kanji_reading_eligible(card))


@override_settings(
    DISTRACTOR_PRECOMPUTE_ENABLED=False,
    LEARN_AI_READING_DISTRACTORS_ENABLED=True,
)
class KanjiReadingRuntimeTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='kanji-eligibility-owner',
            password='test-password',
        )
        self.deck = Deck.objects.create(
            user=self.user,
            title='Eligibility deck',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        self.kana_card = Card.objects.create(
            deck=self.deck,
            front_content='たまに',
            front_reading='たまに',
            back_content='thỉnh thoảng',
        )

    def _direct_session(self, question_types, cards=None):
        cards = cards or [self.kana_card]
        session = LearnSession.objects.create(
            user=self.user,
            deck=self.deck,
            scope=LearnSession.Scope.ALL,
            direction=LearnSession.Direction.FRONT_TO_BACK,
            enabled_question_types=question_types,
            total_cards=len(cards),
        )
        LearnSessionCard.objects.bulk_create(
            LearnSessionCard(session=session, card=card, queue_position=index)
            for index, card in enumerate(cards)
        )
        return session

    @patch('api.ai.ollama_provider.OllamaProvider.generate_distractors')
    @patch('api.ai.openai_compatible_provider.OpenAICompatibleProvider.generate_distractors')
    def test_hiragana_only_card_creates_no_reading_question_or_ai_call(
        self,
        openai_generate,
        ollama_generate,
    ):
        session = self._direct_session([
            LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
        ])

        self.assertIsNone(build_question(session, rng=random.Random(1)))
        openai_generate.assert_not_called()
        ollama_generate.assert_not_called()
        self.assertFalse(LearnQuestion.objects.filter(session=session).exists())

    def test_hiragana_only_card_still_supports_japanese_to_meaning(self):
        question = build_question(
            self._direct_session([LearnQuestion.QuestionType.WRITTEN]),
            rng=random.Random(1),
        )

        self.assertEqual(question.question_type, LearnQuestion.QuestionType.WRITTEN)
        self.assertEqual(question.prompt_snapshot, 'たまに')
        self.assertEqual(question.correct_answer_snapshot, 'thỉnh thoảng')

    def test_reading_only_session_selects_only_cards_with_kanji(self):
        kanji_card = Card.objects.create(
            deck=self.deck,
            front_content='引く',
            front_reading='ひく',
            back_content='kéo',
        )

        session = create_learn_session(
            user=self.user,
            deck=self.deck,
            options={
                'scope': LearnSession.Scope.ALL,
                'direction': LearnSession.Direction.FRONT_TO_BACK,
                'question_types': [LearnQuestion.QuestionType.READING],
                'limit': 'all',
            },
        )

        self.assertIsNotNone(session)
        self.assertEqual(session.total_cards, 1)
        self.assertEqual(
            list(session.session_cards.values_list('card_id', flat=True)),
            [kanji_card.pk],
        )

    def test_invalid_pending_reading_question_is_not_reused(self):
        session = self._direct_session([LearnQuestion.QuestionType.READING])
        pending = LearnQuestion.objects.create(
            session=session,
            card=self.kana_card,
            question_type=LearnQuestion.QuestionType.READING,
            direction=LearnSession.Direction.FRONT_TO_BACK,
            prompt_snapshot='たまに',
            correct_answer_snapshot='たまに',
        )

        self.assertIsNone(build_question(session, rng=random.Random(1)))
        self.assertFalse(LearnQuestion.objects.filter(pk=pending.pk).exists())

    def test_reading_eligibility_selection_does_not_add_per_card_queries(self):
        cards = [self.kana_card]
        for index in range(12):
            cards.append(Card.objects.create(
                deck=self.deck,
                front_content=f'日本語{index}',
                front_reading='にほんご',
                back_content=f'tiếng Nhật {index}',
            ))
        session = self._direct_session([LearnQuestion.QuestionType.READING], cards=cards)

        with CaptureQueriesContext(connection) as queries:
            question = build_question(session, rng=random.Random(1))

        self.assertEqual(question.card_id, cards[1].pk)
        self.assertLessEqual(len(queries), 4)

    def test_api_rejects_reading_only_session_when_deck_has_no_eligible_card(self):
        client = APIClient()
        client.force_authenticate(self.user)

        response = client.post(
            f'/api/decks/{self.deck.pk}/learn-sessions/',
            {
                'scope': LearnSession.Scope.ALL,
                'direction': LearnSession.Direction.FRONT_TO_BACK,
                'question_types': [LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE],
                'limit': 'all',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['detail'], 'No cards match the selected scope.')

    def test_precompute_removes_invalid_reading_relationship_idempotently(self):
        ReadingDistractorSet.objects.create(card=self.kana_card)

        first = precompute_card(self.kana_card, force=True)
        second = precompute_card(self.kana_card, force=True)

        self.assertEqual(first.error, 'skipped_no_kanji')
        self.assertEqual(second.error, 'skipped_no_kanji')
        self.assertFalse(ReadingDistractorSet.objects.filter(card=self.kana_card).exists())

    def test_create_and_rebuild_do_not_queue_hiragana_only_card(self):
        self.assertFalse(
            HiraganaKanjiDistractorSet.objects.filter(card=self.kana_card).exists()
        )

        job = enqueue_card_distractor_generation(self.kana_card)

        self.assertIsNone(job)
        self.assertFalse(
            DistractorGenerationJob.objects.filter(card=self.kana_card).exists()
        )

    def test_editing_a_kanji_card_to_hiragana_cleans_card_owned_precompute(self):
        card = Card.objects.create(
            deck=self.deck,
            front_content='引く',
            front_reading='ひく',
            back_content='kéo',
        )
        ReadingDistractorSet.objects.create(card=card)
        self.assertTrue(HiraganaKanjiDistractorSet.objects.filter(card=card).exists())

        card.front_content = 'たまに'
        card.front_reading = 'たまに'
        card.save(update_fields=['front_content', 'front_reading'])

        self.assertFalse(ReadingDistractorSet.objects.filter(card=card).exists())
        self.assertFalse(HiraganaKanjiDistractorSet.objects.filter(card=card).exists())
        self.assertIsNone(enqueue_card_distractor_generation(card))


class KanjiReadingExportTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='kanji-export-owner',
            password='test-password',
        )
        self.deck = Deck.objects.create(
            user=self.user,
            title='Export deck',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        self.kana_card = Card.objects.create(
            deck=self.deck,
            front_content='たまに',
            front_reading='たまに',
            back_content='thỉnh thoảng',
        )
        self.kanji_card = Card.objects.create(
            deck=self.deck,
            front_content='引く',
            front_reading='ひく',
            back_content='kéo',
        )

    def test_missing_jsonl_excludes_cards_without_kanji(self):
        snapshot = SimpleNamespace(source_version='test-v1', checksum_sha256='a' * 64)

        def fake_precompute(card, **_kwargs):
            return ReversePrecomputeResult(
                card_id=card.pk,
                ready=False,
                status=HiraganaKanjiDistractorSet.Status.FAILED,
                error=(
                    'skipped_no_kanji'
                    if card.pk == self.kana_card.pk
                    else 'insufficient_structural_pool'
                ),
            )

        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / 'missing.jsonl'
            with (
                patch(
                    'api.management.commands.precompute_hiragana_kanji_distractors.active_jmdict_snapshot',
                    return_value=snapshot,
                ),
                patch(
                    'api.management.commands.precompute_hiragana_kanji_distractors.precompute_card',
                    side_effect=fake_precompute,
                ),
            ):
                call_command(
                    'precompute_hiragana_kanji_distractors',
                    '--all',
                    '--dry-run',
                    '--pool-target',
                    '3',
                    '--export-missing',
                    str(export_path),
                )

            rows = [json.loads(line) for line in export_path.read_text(encoding='utf-8').splitlines()]

        self.assertEqual(rows, [{
            'source_card_id': self.kanji_card.pk,
            'reason': 'insufficient_structural_pool',
        }])


class QuerysetBatchingTests(TestCase):
    def test_batches_are_materialized_without_mysql_streaming_iterator(self):
        user = User.objects.create_user(
            username='batch-owner',
            password='test-password',
        )
        deck = Deck.objects.create(
            user=user,
            title='Batch deck',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        cards = [
            Card.objects.create(
                deck=deck,
                front_content=f'日本語{index}',
                front_reading='にほんご',
                back_content=str(index),
            )
            for index in range(5)
        ]

        with patch(
            'django.db.models.query.QuerySet.iterator',
            side_effect=AssertionError('streaming iterator must not be used'),
        ):
            batches = list(queryset_batches(
                Card.objects.filter(deck=deck),
                batch_size=2,
            ))

        self.assertEqual([len(batch) for batch in batches], [2, 2, 1])
        self.assertEqual(
            [card.pk for batch in batches for card in batch],
            [card.pk for card in cards],
        )
