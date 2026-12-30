from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings

from api.models import (
    Card,
    Deck,
    LexiconEntry,
    LexiconReading,
    LexiconSnapshot,
    LexiconWrittenForm,
    ReadingDistractorAssignment,
    User,
)

from api.services.reading_distractors import (
    MAX_PURE_SYNTHETIC_ASSIGNMENTS,
    MIN_EVIDENCE_BACKED_ASSIGNMENTS,
    READING_IMPLEMENTED_VERSION,
    READING_VALIDATION_VERSION,
    _safe_rule_based_reading_specs,
    find_same_deck_reading_candidates,
    get_prepared_reading_choices,
    precompute_card,
    safe_rule_based_reading_candidates,
    validate_reading_distractor,
)


class SafeRuleBasedReadingDistractorTests(SimpleTestCase):
    def test_quality_policy_is_versioned_and_limits_synthetic_pool_share(self):
        self.assertEqual(READING_VALIDATION_VERSION, '8')
        self.assertEqual(READING_IMPLEMENTED_VERSION, '9')
        self.assertEqual(MAX_PURE_SYNTHETIC_ASSIGNMENTS, 3)
        self.assertEqual(MIN_EVIDENCE_BACKED_ASSIGNMENTS, 0)

    def test_dakuten_and_sokuon_confusions_are_validated(self):
        candidates = safe_rule_based_reading_candidates('がっこう')

        self.assertIn('かっこう', candidates)
        self.assertIn('がこう', candidates)
        self.assertTrue(all(
            validate_reading_distractor(
                candidate,
                correct_reading='がっこう',
            ) is not None
            for candidate in candidates
        ))

    def test_handakuten_and_yoon_confusions_are_supported(self):
        self.assertTrue({'ばく', 'ぱく'}.issubset(
            safe_rule_based_reading_candidates('はく')
        ))
        yoon_candidates = safe_rule_based_reading_candidates(
            'きょう',
            limit=20,
        )
        self.assertIn('ぎょう', yoon_candidates)
        self.assertIn('しょう', yoon_candidates)
        self.assertIn('ちょう', yoon_candidates)
        self.assertTrue(all(
            validate_reading_distractor(
                candidate,
                correct_reading='きょう',
            ) is not None
            for candidate in yoon_candidates
        ))

    def test_does_not_insert_sokuon_into_readings_that_do_not_have_one(self):
        examples = {
            'まく': 'まっく',
            'かじる': 'かっじる',
            'ほうき': 'ほうっき',
            'おうふく': 'おうっふく',
            'たつ': 'たっつ',
        }

        for correct, artificial in examples.items():
            with self.subTest(correct=correct):
                self.assertNotIn(
                    artificial,
                    safe_rule_based_reading_candidates(correct, limit=50),
                )

    def test_sokuon_omission_remains_a_supported_teaching_error(self):
        self.assertIn(
            'がこう',
            safe_rule_based_reading_candidates('がっこう', limit=20),
        )

    def test_single_mora_uses_same_vowel_onset_confusions(self):
        candidates = safe_rule_based_reading_candidates('ば', limit=20)

        self.assertGreaterEqual(len(candidates), 3)
        self.assertTrue({'は', 'ぱ', 'ま'}.issubset(set(candidates)))
        self.assertTrue(all(
            validate_reading_distractor(
                candidate,
                correct_reading='ば',
            ) is not None
            for candidate in candidates
        ))

    def test_long_readings_require_the_exact_final_two_morae(self):
        self.assertIsNotNone(
            validate_reading_distractor(
                'よごれる',
                correct_reading='おぼれる',
            )
        )
        self.assertIsNone(
            validate_reading_distractor(
                'ほどける',
                correct_reading='おぼれる',
            )
        )
        self.assertIsNone(
            validate_reading_distractor(
                'おぼえる',
                correct_reading='おぼれる',
            )
        )

    def test_rule_candidates_preserve_the_required_suffix(self):
        candidates = safe_rule_based_reading_candidates('おぼれる', limit=50)

        self.assertGreaterEqual(len(candidates), 3)
        self.assertTrue(all(candidate.endswith('れる') for candidate in candidates))

    def test_accepted_readings_and_invalid_or_duplicate_values_are_excluded(self):
        candidates = safe_rule_based_reading_candidates(
            'はく',
            accepted_readings={'ばく'},
            seen={'ぱく'},
        )

        self.assertNotIn('はく', candidates)
        self.assertNotIn('ばく', candidates)
        self.assertNotIn('ぱく', candidates)
        self.assertIsNone(validate_reading_distractor('ハク', correct_reading='はく'))
        self.assertIsNone(validate_reading_distractor('白く', correct_reading='はく'))


@override_settings(DISTRACTOR_PRECOMPUTE_ENABLED=False)
class ReadingCandidateSourceOrderTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('import_jmdict', 'api/testdata/jmdict_tiny.xml', verbosity=0)
        snapshot = LexiconSnapshot.objects.get(is_active=True)
        cls.user = User.objects.create_user(username='rule-source-order')
        cls.deck = Deck.objects.create(
            user=cls.user,
            title='Rules',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        cls.card = Card.objects.create(
            deck=cls.deck,
            front_content='学校',
            front_reading='がっこう',
            back_content='school',
        )
        cls.same_deck = Card.objects.create(
            deck=cls.deck,
            front_content='候補',
            front_reading='らっこう',
            back_content='candidate',
        )
        entry = LexiconEntry.objects.create(
            snapshot=snapshot,
            entry_id=990001,
            part_of_speech=['n'],
            commonness_priority=['ichi1'],
            priority_score=1,
        )
        LexiconWrittenForm.objects.create(
            entry=entry,
            written_form='架校',
            normalized_written_form='架校',
            commonness_priority=['ichi1'],
        )
        LexiconReading.objects.create(
            entry=entry,
            reading='かっこう',
            normalized_reading='かっこう',
            commonness_priority=['ichi1'],
            mora_count=4,
            is_hiragana=True,
            is_eligible_distractor=True,
            priority_score=1,
        )

    def add_lexical_evidence(self, *, entry_id, reading, written_form):
        snapshot = LexiconSnapshot.objects.get(is_active=True)
        entry = LexiconEntry.objects.create(
            snapshot=snapshot,
            entry_id=entry_id,
            part_of_speech=['n'],
            commonness_priority=['ichi1'],
            priority_score=1,
        )
        LexiconWrittenForm.objects.create(
            entry=entry,
            written_form=written_form,
            normalized_written_form=written_form,
            commonness_priority=['ichi1'],
        )
        return LexiconReading.objects.create(
            entry=entry,
            reading=reading,
            normalized_reading=reading,
            commonness_priority=['ichi1'],
            mora_count=len(reading),
            is_hiragana=True,
            is_eligible_distractor=True,
            priority_score=1,
        )

    def test_persists_jmdict_then_same_deck_then_rule_based_candidates(self):
        result = precompute_card(self.card, force=True)
        assignments = list(
            ReadingDistractorAssignment.objects.filter(
                distractor_set__card=self.card,
            ).order_by('position')
        )

        self.assertTrue(result.ready)
        self.assertEqual(
            [row.source for row in assignments],
            [
                ReadingDistractorAssignment.Source.JMDICT,
                ReadingDistractorAssignment.Source.SAME_DECK,
                ReadingDistractorAssignment.Source.CODEX_BACKFILL,
            ],
        )
        self.assertEqual(assignments[1].source_card_id, self.same_deck.pk)
        self.assertEqual(
            sum(
                row.source == ReadingDistractorAssignment.Source.CODEX_BACKFILL
                for row in assignments
            ),
            1,
        )
        self.assertEqual(assignments[2].distractor_reading, 'あっこう')
        self.assertEqual(len(get_prepared_reading_choices(self.card)), 3)

    def test_fills_pool_with_multiple_validated_rule_based_candidates(self):
        self.same_deck.delete()

        result = precompute_card(self.card, force=True)

        self.assertTrue(result.ready, result.error)
        self.assertEqual(len(get_prepared_reading_choices(self.card)), 3)

    @patch('api.services.reading_distractors._lexical_rule_evidence', return_value={})
    @patch('api.services.reading_distractors.find_verified_shape_reading_candidates', return_value=[])
    @patch('api.services.reading_distractors.find_same_deck_reading_candidates', return_value=[])
    @patch('api.services.reading_distractors.ranked_distractor_candidates', return_value=[])
    def test_zero_evidence_forms_a_validator_safe_synthetic_pool(
        self,
        _ranked,
        _same_deck,
        _verified_shape,
        _lexical_evidence,
    ):
        result = precompute_card(self.card, force=True)

        self.assertTrue(result.ready, result.error)
        assignments = list(
            ReadingDistractorAssignment.objects.filter(
                distractor_set__card=self.card,
            )
        )
        self.assertEqual(len(assignments), 3)
        self.assertTrue(all(
            row.source == ReadingDistractorAssignment.Source.CODEX_BACKFILL
            and row.evidence_lexicon_reading_id is None
            for row in assignments
        ))

    def test_pure_sokuon_and_yoon_rules_are_not_pool_candidates(self):
        sokuon_specs = _safe_rule_based_reading_specs(
            self.card,
            limit=20,
        )
        yoon_specs = _safe_rule_based_reading_specs(
            SimpleNamespace(front_reading='きょう'),
            limit=20,
        )

        self.assertNotIn(
            'rule:sokuon_omission',
            {spec['transformation_signature'] for spec in sokuon_specs},
        )
        self.assertNotIn(
            'rule:yoon_confusion',
            {spec['transformation_signature'] for spec in yoon_specs},
        )

    def test_rule_candidate_with_jmdict_evidence_keeps_evidence_metadata(self):
        evidence = self.add_lexical_evidence(
            entry_id=990010,
            reading='がこう',
            written_form='画工',
        )

        specs = _safe_rule_based_reading_specs(self.card, limit=20)
        candidate = next(spec for spec in specs if spec['text'] == 'がこう')

        self.assertEqual(candidate['evidence'], evidence)
        self.assertEqual(candidate['evidence_entry_id'], evidence.entry.entry_id)
        self.assertEqual(candidate['evidence_written_form'], '画工')
        self.assertEqual(candidate['source_dictionary'], 'jmdict')

    def test_same_deck_and_rule_sources_exclude_alternate_target_readings(self):
        target_entry = LexiconWrittenForm.objects.get(
            entry__snapshot__is_active=True,
            normalized_written_form=self.card.front_content,
        ).entry
        LexiconReading.objects.create(
            entry=target_entry,
            reading=self.same_deck.front_reading,
            normalized_reading=self.same_deck.front_reading,
            mora_count=4,
            is_hiragana=True,
            is_eligible_distractor=True,
            priority_score=1,
        )
        self.add_lexical_evidence(
            entry_id=990011,
            reading='かっこう',
            written_form='滑行',
        )
        LexiconReading.objects.create(
            entry=target_entry,
            reading='かっこう',
            normalized_reading='かっこう',
            mora_count=4,
            is_hiragana=True,
            is_eligible_distractor=True,
            priority_score=1,
        )

        same_deck = find_same_deck_reading_candidates(self.card, limit=20)
        rule_specs = _safe_rule_based_reading_specs(self.card, limit=20)

        self.assertNotIn(
            self.same_deck.front_reading,
            {spec['text'] for spec in same_deck},
        )
        self.assertNotIn('かっこう', {spec['text'] for spec in rule_specs})

    @patch('api.services.reading_distractors.find_verified_shape_reading_candidates', return_value=[])
    @patch('api.services.reading_distractors.find_same_deck_reading_candidates', return_value=[])
    @patch('api.services.reading_distractors.ranked_distractor_candidates', return_value=[])
    def test_three_lexically_backed_rule_candidates_can_form_ready_pool(
        self,
        _ranked,
        _same_deck,
        _verified_shape,
    ):
        for offset, (reading, written) in enumerate((
            ('かっこう', '滑降'),
            ('がこう', '画工'),
            ('あっこう', '圧項'),
        )):
            self.add_lexical_evidence(
                entry_id=990020 + offset,
                reading=reading,
                written_form=written,
            )

        result = precompute_card(self.card, force=True)
        assignments = list(
            ReadingDistractorAssignment.objects.filter(
                distractor_set__card=self.card,
            ).order_by('position')
        )

        self.assertTrue(result.ready)
        self.assertEqual(len(assignments), 3)
        self.assertTrue(all(row.evidence_lexicon_reading_id for row in assignments))
        self.assertTrue(all(
            row.source == ReadingDistractorAssignment.Source.CODEX_BACKFILL
            for row in assignments
        ))
        self.assertEqual(len(get_prepared_reading_choices(self.card)), 3)
