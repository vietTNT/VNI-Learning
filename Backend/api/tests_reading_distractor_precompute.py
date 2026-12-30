import hashlib
import json
import random
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command, CommandError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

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
    ReadingDistractorAssignment,
    ReadingDistractorSet,
    User,
)
from api.services.learn import build_question, validate_final_question_choices
from api.services.lexicon import (
    _cached_candidate_pool,
    confirmed_readings_for_written_form,
    is_valid_hiragana_reading,
    mora_count,
    normalize_reading,
)
from api.services.reading_distractors import (
    READING_VALIDATION_VERSION,
    get_prepared_reading_choices,
    persist_runtime_reading_candidates,
    precompute_card,
    resolve_card_reading_target,
    resolve_valid_readings_for_written_form,
    validate_reading_distractor,
)
from api.services.vnext_execution import (
    AIProviderBudget,
    CanaryExecutionContext,
    KANJI_TO_HIRAGANA,
)


def _v9_context(card_id):
    return CanaryExecutionContext.canary(
        run_id=f'v9-reading-test-{card_id}',
        allowed_targets={(card_id, KANJI_TO_HIRAGANA)},
        version_overrides={KANJI_TO_HIRAGANA: '9'},
        ai_enabled=False,
        ai_budget=AIProviderBudget(max_calls=0),
        dry_run=True,
    )


FIXTURE = Path(__file__).parent / 'testdata' / 'jmdict_tiny.xml'


def import_fixture():
    call_command('import_jmdict', str(FIXTURE), verbosity=0)
    return LexiconSnapshot.objects.get(is_active=True)


class HiraganaAndMoraRuleTests(TestCase):
    def test_handling_correct_reading_and_leading_small_kana(self):
        self.assertTrue(is_valid_hiragana_reading('あつかう'))
        self.assertIsNone(
            validate_reading_distractor(
                'ぁつかう',
                correct_reading='あつかう',
            )
        )

    def test_valid_small_kana_combinations_are_allowed(self):
        for reading in ('きゃ', 'しゅ', 'ちょ', 'がっこう'):
            with self.subTest(reading=reading):
                self.assertTrue(is_valid_hiragana_reading(reading))

    def test_invalid_small_kana_positions_are_rejected(self):
        for reading in ('ゃく', 'っこう', 'かゃ', 'がっ'):
            with self.subTest(reading=reading):
                self.assertFalse(is_valid_hiragana_reading(reading))

    def test_mora_count_is_not_unicode_codepoint_count(self):
        self.assertEqual(mora_count('きゃく'), 2)
        self.assertEqual(mora_count('しゅくだい'), 4)
        self.assertEqual(mora_count('がっこう'), 4)


class JMdictImportAndRelationshipTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.snapshot = import_fixture()

    def test_snapshot_has_version_checksum_and_license(self):
        expected_hash = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
        self.assertEqual(self.snapshot.source_version, 'JMdict-2026-07-29')
        self.assertEqual(self.snapshot.checksum_sha256, expected_hash)
        self.assertEqual(
            self.snapshot.license_name,
            'Creative Commons Attribution-ShareAlike 4.0',
        )

    def test_correct_pair_is_confirmed_with_evidence(self):
        confirmed = confirmed_readings_for_written_form('扱う')
        self.assertEqual(
            [item.reading.reading for item in confirmed],
            ['あつかう'],
        )
        self.assertEqual(confirmed[0].reading.entry.entry_id, 1001)
        self.assertEqual(confirmed[0].evidence_written_form, '扱う')

    def test_reading_restrictions_are_not_cross_joined(self):
        self.assertEqual(
            {item.reading.reading for item in confirmed_readings_for_written_form('表')},
            {'おもて'},
        )
        self.assertEqual(
            {item.reading.reading for item in confirmed_readings_for_written_form('表す')},
            {'あらわす'},
        )

    def test_valid_reading_resolver_is_exact_restricted_normalized_and_versioned(self):
        ambiguous = resolve_valid_readings_for_written_form('注ぐ')
        restricted = resolve_valid_readings_for_written_form('表')

        self.assertEqual(ambiguous.written_form, '注ぐ')
        self.assertEqual(set(ambiguous.valid_readings), {'つぐ', 'そそぐ'})
        self.assertEqual(ambiguous.dictionary_version, self.snapshot.source_version)
        self.assertEqual(restricted.valid_readings, ('おもて',))

    def test_no_kanji_reading_does_not_confirm_written_form(self):
        self.assertEqual(confirmed_readings_for_written_form('仮名'), [])
        reading = LexiconReading.objects.get(entry__entry_id=1004)
        self.assertTrue(reading.no_kanji_reading)
        self.assertFalse(reading.is_eligible_distractor)

    def test_archaic_rare_name_and_dialect_entries_are_filtered(self):
        for entry_id, flag in (
            (3001, 'is_archaic'),
            (3002, 'is_rare'),
            (3003, 'is_name_only'),
            (3004, 'is_dialect'),
        ):
            with self.subTest(entry_id=entry_id):
                entry = LexiconEntry.objects.get(entry_id=entry_id)
                self.assertTrue(getattr(entry, flag))
                self.assertFalse(entry.readings.get().is_eligible_distractor)

    def test_same_snapshot_import_is_idempotent(self):
        counts = (
            LexiconSnapshot.objects.count(),
            LexiconEntry.objects.count(),
            LexiconReading.objects.count(),
        )
        import_fixture()
        self.assertEqual(
            counts,
            (
                LexiconSnapshot.objects.count(),
                LexiconEntry.objects.count(),
                LexiconReading.objects.count(),
            ),
        )


class VerifiedReadingDistractorPipelineTests(TestCase):
    def setUp(self):
        self.snapshot = import_fixture()
        for entry_id, written, reading, part_of_speech in (
            (5001, '引く', 'ひく', ['v5k']),
            (5002, '敷く', 'しく', ['v5k']),
            (5003, '聞く', 'きく', ['v5k']),
            (5004, '肉', 'にく', ['n']),
        ):
            entry = LexiconEntry.objects.create(
                snapshot=self.snapshot,
                entry_id=entry_id,
                part_of_speech=part_of_speech,
                priority_score=1,
            )
            LexiconWrittenForm.objects.create(
                entry=entry,
                written_form=written,
                normalized_written_form=written,
            )
            LexiconReading.objects.create(
                entry=entry,
                reading=reading,
                normalized_reading=reading,
                mora_count=mora_count(reading),
                is_hiragana=True,
                is_eligible_distractor=True,
                priority_score=1,
            )
        _cached_candidate_pool.cache_clear()
        self.user = User.objects.create_user(
            username='verified-reading-owner',
            password='test-password',
        )
        self.deck = Deck.objects.create(
            user=self.user,
            title='Japanese',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        self.card = Card.objects.create(
            deck=self.deck,
            front_content='引く',
            front_reading='ひく',
            back_content='kéo',
        )

    def make_session(self, card):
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
            card=card,
            queue_position=0,
        )
        return session

    def make_same_deck_sources(self, readings=('ぬぐ', 'すぐ', 'ふぐ')):
        return [
            Card.objects.create(
                deck=self.deck,
                front_content=f'候補{index}',
                front_reading=reading,
                back_content=f'candidate {index}',
            )
            for index, reading in enumerate(readings, start=1)
        ]

    def qualify_tsugu_with_restricted_local_sense(self):
        sense = LexiconSense.objects.get(entry__entry_id=1002)
        sense.restricted_readings = ['つぐ']
        sense.save(update_fields=['restricted_readings'])

    def test_precompute_stores_three_evidence_backed_distinct_candidates(self):
        result = precompute_card(self.card, force=True)

        self.assertTrue(result.ready)
        prepared = ReadingDistractorSet.objects.get(card=self.card)
        rows = list(prepared.assignments.order_by('position'))
        self.assertEqual(prepared.valid_readings, ['ひく'])
        self.assertEqual(len(rows), 3)
        self.assertEqual({row.validation_status for row in rows}, {'accepted'})
        self.assertEqual({row.source_dictionary for row in rows}, {'jmdict'})
        self.assertEqual(
            {row.source_dictionary_version for row in rows},
            {self.snapshot.source_version},
        )
        self.assertTrue(all(row.evidence_lexicon_entry_id for row in rows))
        self.assertTrue(all(row.evidence_written_form for row in rows))
        self.assertEqual(len({row.normalized_reading for row in rows}), 3)
        self.assertEqual(
            {row.distractor_reading for row in rows},
            {'しく', 'きく', 'にく'},
        )

    def test_particle_suffix_uses_lemma_evidence_and_persists_display_readings(self):
        entries = (
            (6001, '事前', 'じぜん'),
            (6002, '自然', 'しぜん'),
            (6003, '時点', 'じてん'),
            (6004, '視線', 'しせん'),
            (6005, '期限', 'きげん'),
            (6006, '試験', 'しけん'),
            (6007, '危険', 'きけん'),
        )
        for entry_id, written, reading in entries:
            entry = LexiconEntry.objects.create(
                snapshot=self.snapshot,
                entry_id=entry_id,
                part_of_speech=['n'],
                priority_score=1,
            )
            LexiconWrittenForm.objects.create(
                entry=entry,
                written_form=written,
                normalized_written_form=written,
            )
            LexiconReading.objects.create(
                entry=entry,
                reading=reading,
                normalized_reading=reading,
                mora_count=mora_count(reading),
                is_hiragana=True,
                is_eligible_distractor=True,
                priority_score=1,
            )
        _cached_candidate_pool.cache_clear()
        particle_card = Card.objects.create(
            deck=self.deck,
            front_content='事前に',
            front_reading='じぜんに',
            back_content='trước',
        )

        result = precompute_card(particle_card, force=True)

        self.assertTrue(result.ready)
        rows = list(
            ReadingDistractorAssignment.objects.filter(
                distractor_set__card=particle_card,
            ).select_related('evidence_lexicon_reading')
        )
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(row.distractor_reading.endswith('に') for row in rows))
        self.assertTrue(
            all(
                not row.evidence_lexicon_reading.reading.endswith('に')
                for row in rows
            )
        )
        self.assertEqual(
            len(get_prepared_reading_choices(particle_card, increment_usage=False)),
            3,
        )

    def test_runtime_rejects_non_dictionary_or_mismatched_evidence(self):
        precompute_card(self.card, force=True)
        row = ReadingDistractorAssignment.objects.filter(
            distractor_set__card=self.card,
        ).first()
        row.distractor_reading = 'でたらめ'
        row.normalized_reading = normalize_reading('でたらめ')
        row.save(update_fields=['distractor_reading', 'normalized_reading'])

        self.assertEqual(get_prepared_reading_choices(self.card), [])

    def test_accepted_status_requires_evidence_id_and_metadata(self):
        prepared = ReadingDistractorSet.objects.create(card=self.card)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ReadingDistractorAssignment.objects.create(
                distractor_set=prepared,
                source_flashcard=self.card,
                position=0,
                source=ReadingDistractorAssignment.Source.JMDICT,
                distractor_reading='つかう',
                normalized_reading='つかう',
                validation_status=ReadingDistractorAssignment.ValidationStatus.ACCEPTED,
            )

    def test_generic_multi_reading_uses_card_authoritative_pronunciation_mcq(self):
        ambiguous = Card.objects.create(
            deck=self.deck,
            front_content='注ぐ',
            front_reading='つぐ',
            back_content='rót',
        )
        self.make_same_deck_sources()
        context = _v9_context(ambiguous.pk)
        result = precompute_card(
            ambiguous,
            force=True,
            validation_version='9',
            execution_context=context,
        )

        self.assertTrue(result.ready, result.error)
        prepared = ReadingDistractorSet.objects.get(card=ambiguous)
        self.assertEqual(set(prepared.valid_readings), {'つぐ', 'そそぐ'})
        distractors = set(
            prepared.assignments.values_list('normalized_reading', flat=True)
        )
        self.assertEqual(len(distractors), 3)
        self.assertFalse(distractors & set(prepared.valid_readings))

        resolution = resolve_card_reading_target(
            ambiguous,
            validation_version='9',
        )
        self.assertEqual(resolution.ambiguity_mode, 'pronunciation_variant_ambiguous')
        self.assertEqual(resolution.hint, 'rót')
        self.assertFalse(resolution.hint_required)

        with patch(
            'api.services.vnext_execution.configured_routing_context',
            return_value=context,
        ):
            question = build_question(
                self.make_session(ambiguous),
                rng=random.Random(2),
            )
        self.assertEqual(
            question.question_type,
            LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
        )
        self.assertEqual(question.correct_answer_snapshot, 'つぐ')
        self.assertEqual(question.ambiguity_mode, 'pronunciation_variant_ambiguous')

    @patch(
        'api.services.reading_distractors.find_same_deck_reading_candidates',
        return_value=[],
    )
    @patch(
        'api.services.reading_distractors.ranked_distractor_candidates',
        return_value=[],
    )
    def test_rare_multi_reading_uses_verified_shape_fallback_before_synthetic(
        self,
        _ranked,
        _same_deck,
    ):
        for entry_id, written, readings in (
            (990100, '凹む', ('へこむ',)),
            (990101, '凹む', ('くぼむ',)),
            (990102, '寝込む', ('ねこむ',)),
            (990103, '蹴込む', ('けこむ',)),
        ):
            entry = LexiconEntry.objects.create(
                snapshot=self.snapshot,
                entry_id=entry_id,
                part_of_speech=['v5m'],
                priority_score=999,
            )
            LexiconWrittenForm.objects.create(
                entry=entry,
                written_form=written,
                normalized_written_form=written,
            )
            for reading in readings:
                LexiconReading.objects.create(
                    entry=entry,
                    reading=reading,
                    normalized_reading=reading,
                    mora_count=mora_count(reading),
                    is_hiragana=True,
                    is_eligible_distractor=True,
                    priority_score=999,
                )
        rare = Card.objects.create(
            deck=self.deck,
            front_content='凹む',
            front_reading='へこむ',
            back_content='lõm, buồn, suy sụp',
        )

        result = precompute_card(
            rare,
            force=True,
            validation_version='9',
            execution_context=_v9_context(rare.pk),
        )

        self.assertTrue(result.ready, result.error)
        readings = set(
            ReadingDistractorAssignment.objects.filter(
                distractor_set__card=rare,
            ).values_list('distractor_reading', flat=True)
        )
        self.assertEqual(readings & {'ねこむ', 'けこむ'}, {'ねこむ', 'けこむ'})
        self.assertNotIn('くぼむ', readings)
        self.assertEqual(len(readings), 3)

    def test_affix_placeholder_resolves_against_its_jmdict_lexeme(self):
        entry = LexiconEntry.objects.create(
            snapshot=self.snapshot,
            entry_id=990110,
            part_of_speech=['suf'],
            priority_score=1,
        )
        LexiconWrittenForm.objects.create(
            entry=entry,
            written_form='界',
            normalized_written_form='界',
        )
        LexiconReading.objects.create(
            entry=entry,
            reading='かい',
            normalized_reading='かい',
            mora_count=2,
            is_hiragana=True,
            is_eligible_distractor=True,
            priority_score=1,
        )
        card = Card.objects.create(
            deck=self.deck,
            front_content='〜界',
            front_reading='かい',
            back_content='lĩnh vực',
        )

        resolution = resolve_card_reading_target(card, validation_version='9')

        self.assertEqual(resolution.error, '')
        self.assertIn('かい', resolution.valid_readings)

    def test_compound_resolves_when_each_jmdict_segment_matches(self):
        for entry_id, written, reading in (
            (990120, '異', 'い'),
            (990121, '分野', 'ぶんや'),
            (990122, '誘い', 'さそい'),
            (990123, '合わせる', 'あわせる'),
        ):
            entry = LexiconEntry.objects.create(
                snapshot=self.snapshot,
                entry_id=entry_id,
                priority_score=1,
            )
            LexiconWrittenForm.objects.create(
                entry=entry,
                written_form=written,
                normalized_written_form=written,
            )
            LexiconReading.objects.create(
                entry=entry,
                reading=reading,
                normalized_reading=reading,
                mora_count=mora_count(reading),
                is_hiragana=True,
                is_eligible_distractor=True,
                priority_score=1,
            )
        cases = (
            ('異分野', 'いぶんや'),
            ('誘い合わせる', 'さそいあわせる'),
        )

        for written, reading in cases:
            with self.subTest(written=written):
                card = Card.objects.create(
                    deck=self.deck,
                    front_content=written,
                    front_reading=reading,
                    back_content='meaning',
                )
                resolution = resolve_card_reading_target(
                    card,
                    validation_version='9',
                )
                self.assertEqual(resolution.error, '')
                self.assertIn(reading, resolution.valid_readings)

    def test_middle_dot_alternate_spellings_share_one_reading(self):
        for entry_id, written in (
            (990130, '測る'),
            (990131, '計る'),
            (990132, '量る'),
        ):
            entry = LexiconEntry.objects.create(
                snapshot=self.snapshot,
                entry_id=entry_id,
                priority_score=1,
            )
            LexiconWrittenForm.objects.create(
                entry=entry,
                written_form=written,
                normalized_written_form=written,
            )
            LexiconReading.objects.create(
                entry=entry,
                reading='はかる',
                normalized_reading='はかる',
                mora_count=3,
                is_hiragana=True,
                is_eligible_distractor=True,
                priority_score=1,
            )
        card = Card.objects.create(
            deck=self.deck,
            front_content='測る・計る・量る',
            front_reading='はかる',
            back_content='đo',
        )

        resolution = resolve_card_reading_target(card, validation_version='9')

        self.assertEqual(resolution.error, '')
        self.assertEqual(resolution.valid_readings, ('はかる',))

    def test_multi_reading_without_hint_remains_a_pronunciation_question(self):
        ambiguous = Card.objects.create(
            deck=self.deck,
            front_content='注ぐ',
            front_reading='つぐ',
            back_content='',
        )
        self.make_same_deck_sources()
        context = _v9_context(ambiguous.pk)
        precompute_card(
            ambiguous,
            force=True,
            validation_version='9',
            execution_context=context,
        )
        with patch(
            'api.services.vnext_execution.configured_routing_context',
            return_value=context,
        ):
            question = build_question(
                self.make_session(ambiguous),
                rng=random.Random(2),
            )

        prepared = ReadingDistractorSet.objects.get(card=ambiguous)
        self.assertEqual(prepared.last_error, '')
        self.assertEqual(
            question.question_type,
            LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
        )
        self.assertEqual(len(question.choices), 4)
        self.assertEqual(question.ambiguity_mode, 'pronunciation_variant_ambiguous')
        self.assertFalse(question.hint_available)

    @patch('api.services.learn._reading_choice_distractors', return_value=[])
    def test_multi_reading_weak_hint_falls_back_to_card_reading_typing(self, _resolve):
        ambiguous = Card.objects.create(
            deck=self.deck,
            front_content='注ぐ',
            front_reading='つぐ',
            back_content='rót',
        )

        with patch(
            'api.services.vnext_execution.configured_routing_context',
            return_value=_v9_context(ambiguous.pk),
        ):
            question = build_question(
                self.make_session(ambiguous),
                rng=random.Random(2),
            )

        self.assertEqual(question.question_type, LearnQuestion.QuestionType.READING)
        self.assertEqual(question.choices, [])
        self.assertEqual(question.hint_snapshot, 'rót')
        self.assertTrue(question.hint_available)
        self.assertFalse(question.hint_required)
        self.assertEqual(question.ambiguity_mode, 'pronunciation_variant_ambiguous')

    def test_final_validator_rejects_an_alternate_valid_target_reading(self):
        ambiguous = Card.objects.create(
            deck=self.deck,
            front_content='注ぐ',
            front_reading='つぐ',
            back_content='rót',
        )
        choices = [
            {'card_id': ambiguous.pk, 'text': 'つぐ'},
            {'card_id': -1, 'text': 'そそぐ'},
            {'card_id': -2, 'text': 'ぬぐ'},
            {'card_id': -3, 'text': 'すぐ'},
        ]

        self.assertFalse(validate_final_question_choices(
            LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
            card=ambiguous,
            correct_answer='つぐ',
            choices=choices,
        ))

    def test_runtime_rejects_a_legacy_persisted_alternate_valid_reading(self):
        self.qualify_tsugu_with_restricted_local_sense()
        ambiguous = Card.objects.create(
            deck=self.deck,
            front_content='注ぐ',
            front_reading='つぐ',
            back_content='to pour',
        )
        self.make_same_deck_sources()
        result = precompute_card(ambiguous, force=True)
        self.assertTrue(result.ready, result.error)
        prepared = ReadingDistractorSet.objects.get(card=ambiguous)
        row = prepared.assignments.order_by('position').first()
        row.distractor_reading = 'そそぐ'
        row.normalized_reading = 'そそぐ'
        row.normalized_reading_hash = hashlib.sha256('そそぐ'.encode()).hexdigest()
        row.save(update_fields=[
            'distractor_reading', 'normalized_reading', 'normalized_reading_hash',
        ])

        self.assertEqual(
            get_prepared_reading_choices(ambiguous, increment_usage=False),
            [],
        )

    def test_runtime_import_filters_alternate_before_persisting_safe_sources(self):
        self.qualify_tsugu_with_restricted_local_sense()
        ambiguous = Card.objects.create(
            deck=self.deck,
            front_content='注ぐ',
            front_reading='つぐ',
            back_content='to pour',
        )
        alternate = Card.objects.create(
            deck=self.deck,
            front_content='別注',
            front_reading='そそぐ',
            back_content='alternate',
        )
        safe_sources = self.make_same_deck_sources()
        specs = [
            {
                'text': source.front_reading,
                'source': ReadingDistractorAssignment.Source.SAME_DECK,
                'source_card': source,
            }
            for source in (alternate, *safe_sources)
        ]

        choices = persist_runtime_reading_candidates(ambiguous, specs)

        prepared = ReadingDistractorSet.objects.get(card=ambiguous)
        self.assertEqual(set(prepared.valid_readings), {'つぐ', 'そそぐ'})
        self.assertEqual(len(choices), 3)
        self.assertNotIn('そそぐ', {choice['text'] for choice in choices})

    def test_unconfirmed_source_falls_back_safely(self):
        unknown = Card.objects.create(
            deck=self.deck,
            front_content='未収録語',
            front_reading='みしゅうろくご',
            back_content='không có',
        )
        result = precompute_card(unknown, force=True)
        question = build_question(self.make_session(unknown), rng=random.Random(2))

        self.assertEqual(result.error, 'source_reading_not_in_jmdict')
        self.assertEqual(question.question_type, LearnQuestion.QuestionType.WRITTEN)

    def test_unconfirmed_source_dry_run_returns_a_safe_result(self):
        unknown = Card.objects.create(
            deck=self.deck,
            front_content='未収録語',
            front_reading='みしゅうろくご',
            back_content='không có',
        )

        result = precompute_card(unknown, force=True, dry_run=True)

        self.assertFalse(result.ready)
        self.assertEqual(result.status, ReadingDistractorSet.Status.PAUSED)
        self.assertEqual(result.error, 'source_reading_not_in_jmdict')

    def test_precompute_is_idempotent(self):
        precompute_card(self.card, force=True)
        first = list(
            ReadingDistractorAssignment.objects.filter(
                distractor_set__card=self.card,
            ).values_list('normalized_reading', flat=True)
        )
        precompute_card(self.card)
        second = list(
            ReadingDistractorAssignment.objects.filter(
                distractor_set__card=self.card,
            ).values_list('normalized_reading', flat=True)
        )
        self.assertEqual(first, second)
        self.assertEqual(len(second), 3)

    @patch('requests.sessions.Session.request')
    @patch('api.ai.ollama_provider.OllamaProvider.generate_distractors')
    def test_runtime_uses_only_database_and_calls_no_network_or_ai(
        self,
        ollama_generate,
        network_request,
    ):
        precompute_card(self.card, force=True)
        choices = get_prepared_reading_choices(self.card)

        self.assertEqual(len(choices), 3)
        network_request.assert_not_called()
        ollama_generate.assert_not_called()

    @override_settings(READING_DISTRACTOR_ENV='production')
    def test_backfill_requires_production_confirmation(self):
        with self.assertRaises(CommandError):
            call_command(
                'backfill_verified_reading_distractors',
                '--card-id',
                str(self.card.pk),
            )

    def test_backfill_report_and_rerun_do_not_duplicate_rows(self):
        with TemporaryDirectory() as directory:
            report_path = Path(directory) / 'qa.json'
            call_command(
                'backfill_verified_reading_distractors',
                '--card-id',
                str(self.card.pk),
                '--force',
                '--report',
                str(report_path),
            )
            first_count = ReadingDistractorAssignment.objects.count()
            call_command(
                'backfill_verified_reading_distractors',
                '--card-id',
                str(self.card.pk),
                '--force',
            )
            report = json.loads(report_path.read_text(encoding='utf-8'))

        self.assertEqual(first_count, 3)
        self.assertEqual(ReadingDistractorAssignment.objects.count(), 3)
        self.assertEqual(
            report['quality_gates']['accepted_with_dictionary_evidence_percent'],
            100.0,
        )
        self.assertEqual(report['runtime_ai_calls'], 0)

    def test_runtime_question_persists_exact_four_choices(self):
        precompute_card(self.card, force=True)
        question = build_question(self.make_session(self.card), rng=random.Random(4))

        self.assertEqual(
            question.question_type,
            LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
        )
        self.assertEqual(len(question.choices), 4)
        self.assertEqual(len({item['text'] for item in question.choices}), 4)
        self.assertEqual(
            sum(item['card_id'] == self.card.pk for item in question.choices),
            1,
        )


class SourcesApiTests(TestCase):
    def test_sources_endpoint_exposes_attribution_and_snapshot_checksum(self):
        snapshot = import_fixture()
        response = APIClient().get('/api/sources/')

        self.assertEqual(response.status_code, 200)
        source = response.data['dictionaries'][0]
        self.assertEqual(source['name'], 'JMdict')
        self.assertEqual(source['source_version'], snapshot.source_version)
        self.assertEqual(source['checksum_sha256'], snapshot.checksum_sha256)
        self.assertIn('creative commons', source['license_name'].casefold())
