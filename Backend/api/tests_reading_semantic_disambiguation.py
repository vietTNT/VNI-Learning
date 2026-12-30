import json
import random
from unittest.mock import patch

from django.test import TestCase

from api.models import (
    Card,
    Deck,
    LearnQuestion,
    LearnSession,
    LearnSessionCard,
    LexiconEntry,
    LexiconReading,
    LexiconSense,
    LexiconSnapshot,
    LexiconWrittenForm,
    ReadingDistractorSet,
    User,
)
from api.serializers import LearnQuestionSerializer
from api.services.learn import build_question
from api.services.lexicon import _cached_candidate_pool, mora_count
from api.services.reading_distractors import (
    MEANING_DISAMBIGUATED,
    READING_VALIDATION_VERSION,
    READING_UNIQUE,
    get_prepared_reading_choices,
    precompute_card,
    reading_pool_fingerprint,
    resolve_card_reading_target,
)
from api.services.vnext_execution import (
    AIProviderBudget,
    CanaryExecutionContext,
    KANJI_TO_HIRAGANA,
)


INSUFFICIENT_DISAMBIGUATION_EVIDENCE = 'insufficient_disambiguation_evidence'
PRONUNCIATION_VARIANT_AMBIGUOUS = 'pronunciation_variant_ambiguous'
SOURCE_INVALID = 'source_invalid'


class ReadingSemanticDisambiguationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='semantic-owner')
        self.deck = Deck.objects.create(
            user=self.user,
            title='Semantic disambiguation',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        self.snapshot = LexiconSnapshot.objects.create(
            source_dictionary=LexiconSnapshot.Source.JMDICT,
            source_version='semantic-fixture-v1',
            source_url='https://example.test/jmdict.xml',
            checksum_sha256='1' * 64,
            license_name='CC BY-SA 4.0',
            license_url='https://creativecommons.org/licenses/by-sa/4.0/',
            status=LexiconSnapshot.Status.READY,
            is_active=True,
            downloaded_at='2026-08-15T00:00:00Z',
        )

    def _entry(
        self,
        entry_id,
        written,
        readings,
        senses,
        *,
        reading_restrictions=None,
    ):
        entry = LexiconEntry.objects.create(
            snapshot=self.snapshot,
            entry_id=entry_id,
            part_of_speech=['n'],
            priority_score=1,
        )
        written_row = LexiconWrittenForm.objects.create(
            entry=entry,
            written_form=written,
            normalized_written_form=written,
        )
        reading_rows = []
        for reading in readings:
            reading_rows.append(LexiconReading.objects.create(
                entry=entry,
                reading=reading,
                normalized_reading=reading,
                reading_restrictions=(reading_restrictions or {}).get(reading, []),
                mora_count=mora_count(reading),
                is_hiragana=True,
                is_eligible_distractor=True,
                priority_score=1,
            ))
        sense_rows = []
        for index, sense in enumerate(senses):
            sense_rows.append(LexiconSense.objects.create(
                entry=entry,
                sense_index=index,
                glosses=sense['glosses'],
                part_of_speech=sense.get('part_of_speech', ['n']),
                usage_labels=sense.get('usage_labels', []),
                restricted_written_forms=sense.get('written', []),
                restricted_readings=sense.get('readings', []),
            ))
        return entry, written_row, reading_rows, sense_rows

    def _card(self, written, reading, hint):
        return Card.objects.create(
            deck=self.deck,
            front_content=written,
            front_reading=reading,
            back_content=hint,
        )

    def _session(self, card):
        session = LearnSession.objects.create(
            user=self.user,
            deck=self.deck,
            scope=LearnSession.Scope.ALL,
            direction=LearnSession.Direction.FRONT_TO_BACK,
            enabled_question_types=[
                LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
            ],
            total_cards=1,
        )
        LearnSessionCard.objects.create(
            session=session,
            card=card,
            queue_position=0,
        )
        return session

    def _shared_variant_card(self, *, hint='điều trị'):
        self._entry(
            8101,
            '治療',
            ['じりょう', 'ちりょう'],
            [{'glosses': ['medical treatment']}],
        )
        return self._card('治療', 'ちりょう', hint)

    def _qualified_card(self, *, hint='target interpretation'):
        self._entry(
            8201,
            '仮語',
            ['かご', 'けご'],
            [
                {'glosses': ['target interpretation'], 'readings': ['かご']},
                {'glosses': ['alternate interpretation'], 'readings': ['けご']},
            ],
        )
        return self._card('仮語', 'かご', hint)

    def _candidate_entries(self):
        for entry_id, written, reading in (
            (8301, '候補甲', 'たご'),
            (8302, '候補乙', 'さご'),
            (8303, '候補丙', 'まご'),
        ):
            self._entry(
                entry_id,
                written,
                [reading],
                [{'glosses': [f'candidate {entry_id}']}],
            )
        _cached_candidate_pool.cache_clear()

    def test_t1_hint_presence_is_not_semantic_disambiguation(self):
        resolution = resolve_card_reading_target(self._shared_variant_card())

        self.assertTrue(resolution.hint_present)
        self.assertFalse(resolution.hint_qualified)
        self.assertNotEqual(resolution.ambiguity_mode, MEANING_DISAMBIGUATED)

    def test_t2_shared_lexeme_and_sense_is_pronunciation_variant_ambiguous(self):
        resolution = resolve_card_reading_target(self._shared_variant_card())

        self.assertEqual(
            resolution.ambiguity_mode,
            PRONUNCIATION_VARIANT_AMBIGUOUS,
        )
        supports = {item.normalized_reading: item for item in resolution.reading_support}
        self.assertTrue(
            set(supports['じりょう'].entry_ids)
            & set(supports['ちりょう'].entry_ids)
        )
        self.assertTrue(
            set(supports['じりょう'].sense_ids)
            & set(supports['ちりょう'].sense_ids)
        )

    def test_t3_weak_multi_reading_uses_card_reading_typing(self):
        card = self._shared_variant_card()
        context = CanaryExecutionContext.canary(
            run_id=f'v9-semantic-test-{card.pk}',
            allowed_targets={(card.pk, KANJI_TO_HIRAGANA)},
            version_overrides={KANJI_TO_HIRAGANA: '9'},
            ai_enabled=False,
            ai_budget=AIProviderBudget(max_calls=0),
            dry_run=True,
        )
        with patch(
            'api.services.vnext_execution.configured_routing_context',
            return_value=context,
        ):
            question = build_question(self._session(card), rng=random.Random(4))

        self.assertEqual(question.question_type, LearnQuestion.QuestionType.READING)
        self.assertEqual(question.prompt_snapshot, card.front_content)
        self.assertEqual(question.correct_answer_snapshot, card.front_reading)

    def test_t4_disjoint_restricted_senses_and_exact_context_are_disambiguated(self):
        resolution = resolve_card_reading_target(self._qualified_card())

        self.assertEqual(resolution.ambiguity_mode, MEANING_DISAMBIGUATED)
        self.assertTrue(resolution.hint_qualified)
        self.assertEqual(resolution.hint_source, 'back_content')
        self.assertEqual(
            resolution.qualification_reason,
            'exact_back_content_gloss_target_only',
        )

    def test_t5_to_t8_qualified_mcq_preserves_all_choice_invariants(self):
        card = self._qualified_card()
        self._candidate_entries()

        result = precompute_card(card, force=True)
        question = build_question(self._session(card), rng=random.Random(4))

        self.assertTrue(result.ready, result.error)
        self.assertEqual(
            question.question_type,
            LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
        )
        valid = {'かご', 'けご'}
        distractors = {
            choice['text'] for choice in question.choices
            if choice['card_id'] != card.pk
        }
        final_readings = {choice['text'] for choice in question.choices}
        self.assertFalse(distractors & valid)  # T6
        self.assertEqual(len(final_readings & valid), 1)  # T7
        self.assertEqual(question.correct_answer_snapshot, card.front_reading)  # T8

    def test_t9_unlinked_context_is_insufficient_evidence(self):
        resolution = resolve_card_reading_target(
            self._qualified_card(hint='generic unlinked meaning')
        )

        self.assertEqual(
            resolution.ambiguity_mode,
            INSUFFICIENT_DISAMBIGUATION_EVIDENCE,
        )
        self.assertTrue(resolution.hint_present)
        self.assertFalse(resolution.hint_qualified)

    def test_context_sources_are_qualified_separately_without_sentence_inference(self):
        translation_card = self._qualified_card(hint='generic meaning')
        translation_card.example_translation = 'target interpretation'
        translation_card.save(update_fields=['example_translation'])

        qualified = resolve_card_reading_target(translation_card)

        self.assertEqual(qualified.ambiguity_mode, MEANING_DISAMBIGUATED)
        self.assertEqual(qualified.hint_source, 'example_translation')

        sentence_card = self._card('仮語', 'かご', '')
        sentence_card.example_sentence = 'target interpretation'
        sentence_card.save(update_fields=['example_sentence'])

        unqualified = resolve_card_reading_target(sentence_card)

        self.assertEqual(
            unqualified.ambiguity_mode,
            INSUFFICIENT_DISAMBIGUATION_EVIDENCE,
        )
        self.assertEqual(unqualified.hint_source, 'example_sentence')
        self.assertFalse(unqualified.hint_qualified)

    def test_t10_unique_reading_regression(self):
        self._entry(8401, '単語', ['たんご'], [{'glosses': ['word']}])
        resolution = resolve_card_reading_target(self._card('単語', 'たんご', 'từ'))

        self.assertEqual(resolution.ambiguity_mode, READING_UNIQUE)
        self.assertFalse(resolution.error)

    def test_t11_source_invalid_is_not_silently_corrected(self):
        self._entry(8501, '無効語', ['むこうご'], [{'glosses': ['invalid word']}])
        card = self._card('無効語', 'まちがい', 'invalid word')

        resolution = resolve_card_reading_target(card)
        result = precompute_card(card, force=True)
        question = build_question(self._session(card), rng=random.Random(4))

        self.assertEqual(resolution.ambiguity_mode, SOURCE_INVALID)
        self.assertEqual(result.error, 'source_reading_not_in_jmdict')
        self.assertEqual(question.question_type, LearnQuestion.QuestionType.WRITTEN)
        self.assertNotEqual(question.correct_answer_snapshot, 'むこうご')

    def test_t12_support_and_answer_metadata_are_not_serialized_pre_submit(self):
        card = self._qualified_card()
        self._candidate_entries()
        precompute_card(card, force=True)
        question = build_question(self._session(card), rng=random.Random(4))

        payload = LearnQuestionSerializer(question).data
        serialized = json.dumps(payload, ensure_ascii=False)

        for field in (
            'accepted_orthographies',
            'correct_answer_snapshot',
            'reading_support',
            'entry_ids',
            'sense_ids',
            'valid_target_readings',
        ):
            self.assertNotIn(field, serialized)

    def test_t13_same_evidence_has_deterministic_classification(self):
        card = self._qualified_card()

        first = resolve_card_reading_target(card)
        second = resolve_card_reading_target(card)

        self.assertEqual(first.ambiguity_mode, second.ambiguity_mode)
        self.assertEqual(first.qualification_reason, second.qualification_reason)
        self.assertEqual(first.reading_support, second.reading_support)

    def test_t14_database_row_order_cannot_change_support_order(self):
        self._entry(
            8602,
            '順序語',
            ['よむ'],
            [{'glosses': ['alternate']}],
        )
        self._entry(
            8601,
            '順序語',
            ['じゅん'],
            [{'glosses': ['target']}],
        )
        card = self._card('順序語', 'じゅん', 'target')

        resolution = resolve_card_reading_target(card)

        self.assertEqual(
            [item.normalized_reading for item in resolution.reading_support],
            sorted(item.normalized_reading for item in resolution.reading_support),
        )
        for support in resolution.reading_support:
            self.assertEqual(list(support.entry_ids), sorted(support.entry_ids))

    def test_jmdict_variant_regression_keeps_alternate_blacklisted(self):
        self._entry(
            8701,
            '注ぐ',
            ['つぐ', 'そそぐ'],
            [{'glosses': ['to pour']}],
        )
        card = self._card('注ぐ', 'つぐ', 'rót')
        self._candidate_entries()

        result = precompute_card(card, force=True)
        resolution = resolve_card_reading_target(card)

        self.assertFalse(result.ready)
        self.assertEqual(
            resolution.ambiguity_mode,
            PRONUNCIATION_VARIANT_AMBIGUOUS,
        )
        prepared = ReadingDistractorSet.objects.get(card=card)
        self.assertIn('そそぐ', prepared.valid_readings)
        self.assertNotIn(
            'そそぐ',
            set(prepared.assignments.values_list('normalized_reading', flat=True)),
        )

    def test_plan_14l4_manual_variant_shapes_do_not_qualify_from_generic_meaning(self):
        cases = (
            ('治療', 'ちりょう', 'じりょう'),
            ('避ける', 'さける', 'よける'),
            ('選択', 'せんたく', 'せんだく'),
            ('国境', 'こっきょう', 'くにざかい'),
            ('気配', 'けはい', 'きはい'),
            ('消耗', 'しょうもう', 'しょうこう'),
            ('酔う', 'よう', 'えう'),
            ('頂戴する', 'ちょうだいする', 'ちょーだいする'),
        )
        for offset, (written, target, alternate) in enumerate(cases):
            with self.subTest(written=written):
                self._entry(
                    8800 + offset,
                    written,
                    [target, alternate],
                    [{'glosses': [f'generic meaning {offset}']}],
                )
                card = self._card(written, target, f'nghĩa chung {offset}')

                resolution = resolve_card_reading_target(card)

                self.assertEqual(
                    resolution.ambiguity_mode,
                    PRONUNCIATION_VARIANT_AMBIGUOUS,
                )
                self.assertFalse(resolution.hint_qualified)

    def test_v7_weak_hint_pool_is_stale_under_v9_policy(self):
        card = self._qualified_card()
        self._candidate_entries()
        result = precompute_card(card, force=True)
        self.assertTrue(result.ready, result.error)
        prepared = ReadingDistractorSet.objects.get(card=card)
        prepared.validation_version = '7'
        prepared.save(update_fields=['validation_version'])

        choices = get_prepared_reading_choices(card, increment_usage=False)

        self.assertEqual(READING_VALIDATION_VERSION, '8')
        self.assertEqual(choices, [])

    def test_semantic_policy_version_participates_in_pool_fingerprint(self):
        card = self._qualified_card()
        baseline = reading_pool_fingerprint(
            card,
            self.snapshot,
            validation_version='8',
        )
        changed = reading_pool_fingerprint(
            card,
            self.snapshot,
            validation_version='9',
        )

        self.assertNotEqual(baseline, changed)
