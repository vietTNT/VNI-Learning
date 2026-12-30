from types import SimpleNamespace

from django.test import SimpleTestCase, TestCase

from api.models import Card, Deck, HiraganaKanjiDistractorSet, ReadingDistractorSet, User
from api.services.distractor_generation import card_fingerprint
from api.services.hiragana_kanji_distractors import (
    _rank_candidate as rank_kanji_choice,
    prompt_fingerprint,
)
from api.services.jlpt_ranking import candidate_jlpt_level, level_rank_adjustment
from api.services.lexicon import _rank_candidate as rank_reading_choice


class JLPTLevelRankingTests(SimpleTestCase):
    def test_n5_prefers_n5_then_nearby_levels_without_filtering(self):
        self.assertGreater(
            level_rank_adjustment(Deck.Level.N5, Deck.Level.N5),
            level_rank_adjustment(Deck.Level.N5, Deck.Level.N4),
        )
        self.assertGreater(
            level_rank_adjustment(Deck.Level.N5, Deck.Level.N4),
            level_rank_adjustment(Deck.Level.N5, Deck.Level.N3),
        )
        self.assertLess(
            level_rank_adjustment(Deck.Level.N5, Deck.Level.N1),
            0,
        )

    def test_n3_prefers_n3_but_keeps_easier_and_harder_candidates(self):
        self.assertGreater(
            level_rank_adjustment(Deck.Level.N3, Deck.Level.N3),
            level_rank_adjustment(Deck.Level.N3, Deck.Level.N4),
        )
        self.assertGreater(
            level_rank_adjustment(Deck.Level.N3, Deck.Level.N4),
            level_rank_adjustment(Deck.Level.N3, Deck.Level.N5),
        )
        self.assertGreaterEqual(
            level_rank_adjustment(Deck.Level.N3, Deck.Level.N2),
            0,
        )
        self.assertLess(
            level_rank_adjustment(Deck.Level.N3, Deck.Level.N1),
            0,
        )

    def test_n1_never_empties_the_pool_by_penalizing_easier_candidates(self):
        self.assertGreater(
            level_rank_adjustment(Deck.Level.N1, Deck.Level.N1),
            level_rank_adjustment(Deck.Level.N1, Deck.Level.N2),
        )
        self.assertGreaterEqual(
            level_rank_adjustment(Deck.Level.N1, Deck.Level.N5),
            0,
        )

    def test_unknown_metadata_is_neutral_and_no_level_is_inferred(self):
        entry = SimpleNamespace(
            usage_labels=['common'],
            commonness_priority=['ichi1'],
        )
        self.assertEqual(candidate_jlpt_level(entry), '')
        self.assertEqual(level_rank_adjustment(Deck.Level.N3, ''), 0.0)
        self.assertEqual(
            candidate_jlpt_level(SimpleNamespace(
                usage_labels=['JLPT-N3'],
                commonness_priority=[],
            )),
            Deck.Level.N3,
        )

    def test_alphabet_penalizes_explicit_vocabulary_levels_but_keeps_unknown_neutral(self):
        self.assertGreater(
            level_rank_adjustment(Deck.Level.ALPHABET, Deck.Level.ALPHABET),
            0,
        )
        self.assertLess(
            level_rank_adjustment(Deck.Level.ALPHABET, Deck.Level.N5),
            0,
        )
        self.assertEqual(level_rank_adjustment(Deck.Level.ALPHABET, ''), 0.0)

    def test_both_distractor_rankers_apply_the_same_level_signal(self):
        source_entry = SimpleNamespace(part_of_speech=['n'], priority_score=1)
        correct_reading = SimpleNamespace(reading='いす', entry=source_entry)
        n3_entry = SimpleNamespace(
            part_of_speech=['n'],
            priority_score=1,
            usage_labels=['jlpt-n3'],
            commonness_priority=[],
        )
        n1_entry = SimpleNamespace(
            part_of_speech=['n'],
            priority_score=1,
            usage_labels=['jlpt-n1'],
            commonness_priority=[],
        )
        n3_reading = SimpleNamespace(reading='きす', entry=n3_entry)
        n1_reading = SimpleNamespace(reading='きす', entry=n1_entry)

        reading_n3, _, _ = rank_reading_choice(
            correct_reading,
            n3_reading,
            source_entry,
            deck_level=Deck.Level.N3,
        )
        reading_n1, _, _ = rank_reading_choice(
            correct_reading,
            n1_reading,
            source_entry,
            deck_level=Deck.Level.N3,
        )

        target = SimpleNamespace(
            entry=source_entry,
            target_orthography='椅子',
            reading=correct_reading,
            ambiguity_mode='reading_unique',
        )
        written_n3 = SimpleNamespace(written_form='机', entry=n3_entry)
        written_n1 = SimpleNamespace(written_form='机', entry=n1_entry)
        kanji_n3, _, features_n3 = rank_kanji_choice(
            target,
            written_n3,
            [n3_reading],
            same_deck=False,
            deck_level=Deck.Level.N3,
        )
        kanji_n1, _, features_n1 = rank_kanji_choice(
            target,
            written_n1,
            [n1_reading],
            same_deck=False,
            deck_level=Deck.Level.N3,
        )

        self.assertGreater(reading_n3, reading_n1)
        self.assertGreater(kanji_n3, kanji_n1)
        self.assertEqual(features_n3['candidate_jlpt_level'], Deck.Level.N3)
        self.assertEqual(features_n1['jlpt_adjustment'], -12.0)


class DeckLevelRebuildTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(username='jlpt-ranking-owner')
        self.deck = Deck.objects.create(
            user=user,
            title='JLPT ranking',
            level=Deck.Level.N5,
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        self.card = Card.objects.create(
            deck=self.deck,
            front_content='椅子',
            front_reading='いす',
            back_content='chair',
        )
        ReadingDistractorSet.objects.create(
            card=self.card,
            status=ReadingDistractorSet.Status.COMPLETED,
        )
        HiraganaKanjiDistractorSet.objects.filter(card=self.card).update(
            status=HiraganaKanjiDistractorSet.Status.COMPLETED,
        )

    def test_deck_level_change_stales_both_pools_and_changes_fingerprints(self):
        before_job = card_fingerprint(
            self.card,
            pipeline='kanji_to_hiragana',
            algorithm_version='test',
        )
        before_pool = prompt_fingerprint(self.card, SimpleNamespace(source_version='test'))

        self.deck.level = Deck.Level.N3
        self.deck.save(update_fields=['level'])

        self.card.refresh_from_db()
        reading_set = ReadingDistractorSet.objects.get(card=self.card)
        reverse_set = HiraganaKanjiDistractorSet.objects.get(card=self.card)
        self.assertEqual(reading_set.status, ReadingDistractorSet.Status.QUEUED)
        self.assertEqual(reverse_set.status, HiraganaKanjiDistractorSet.Status.STALE)
        self.assertNotEqual(
            before_job,
            card_fingerprint(
                self.card,
                pipeline='kanji_to_hiragana',
                algorithm_version='test',
            ),
        )
        self.assertNotEqual(
            before_pool,
            prompt_fingerprint(self.card, SimpleNamespace(source_version='test')),
        )
