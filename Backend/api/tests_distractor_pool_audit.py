import io
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from api.models import (
    Card,
    Deck,
    DeckDistractorRebuildJob,
    DistractorGenerationJob,
    HiraganaKanjiDistractorSet,
    LearnQuestion,
    LearnSession,
    ReadingDistractorAssignment,
    ReadingDistractorSet,
    User,
)
from api.services.lexicon import normalize_reading
from api.services.reading_distractors import (
    normalized_reading_hash,
    reading_fingerprint,
)
class DistractorPoolAuditCommandTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='pool-audit-owner')
        self.deck = Deck.objects.create(
            user=self.user,
            title='Pool audit',
            front_lang='Japanese',
            back_lang='Vietnamese',
            level=Deck.Level.N3,
        )
        self.card = Card.objects.create(
            deck=self.deck,
            front_content='学校',
            front_reading='がっこう',
            back_content='school',
        )
        DeckDistractorRebuildJob.objects.filter(deck=self.deck).delete()

    def _create_card(self, suffix):
        return Card.objects.create(
            deck=self.deck,
            front_content=f'学校{suffix}',
            front_reading='がっこう',
            back_content=f'school {suffix}',
        )

    @staticmethod
    def _run(*args):
        output = io.StringIO()
        call_command('audit_distractor_pools', *args, stdout=output)
        return json.loads(output.getvalue())['before']

    def test_audit_reports_invalid_pools_failure_reasons_and_bad_mcq_without_writing(self):
        ReadingDistractorSet.objects.create(
            card=self.card,
            status=ReadingDistractorSet.Status.COMPLETED,
            last_error='insufficient_verified_distractors',
        )
        HiraganaKanjiDistractorSet.objects.filter(card=self.card).update(
            status=HiraganaKanjiDistractorSet.Status.FAILED,
            last_error='insufficient_structural_pool',
        )
        session = LearnSession.objects.create(
            user=self.user,
            deck=self.deck,
            scope=LearnSession.Scope.ALL,
            direction=LearnSession.Direction.FRONT_TO_BACK,
            enabled_question_types=[LearnQuestion.QuestionType.READING_TO_KANJI],
            total_cards=1,
        )
        LearnQuestion.objects.create(
            session=session,
            card=self.card,
            question_type=LearnQuestion.QuestionType.READING_TO_KANJI,
            direction=LearnSession.Direction.BACK_TO_FRONT,
            prompt_snapshot='がっこう',
            correct_answer_snapshot='学校',
            choices=[{'choice_id': 'only', 'text': '学校'}],
            correct_choice_id='only',
            accepted_choice_ids=['only'],
            choice_schema_version=2,
        )

        output = io.StringIO()
        call_command('audit_distractor_pools', stdout=output)
        payload = json.loads(output.getvalue())
        report = payload['before']

        self.assertEqual(report['kanji_to_hiragana']['eligible'], 1)
        self.assertEqual(report['kanji_to_hiragana']['ready'], 0)
        self.assertEqual(report['kanji_to_hiragana']['insufficient_candidates'], 1)
        self.assertEqual(report['hiragana_to_kanji']['failed'], 1)
        self.assertEqual(report['hiragana_to_kanji']['insufficient_candidates'], 1)
        self.assertEqual(report['learn_questions']['invalid_snapshots'], 1)
        self.assertEqual(
            report['failure_reasons']['kanji_to_hiragana']['insufficient_verified_distractors'],
            1,
        )
        self.assertFalse(payload['repair']['requested'])
        self.assertFalse(DeckDistractorRebuildJob.objects.filter(deck=self.deck).exists())

    def test_repair_marks_invalid_pool_for_queue_and_enqueues_both_pipelines(self):
        ReadingDistractorSet.objects.create(
            card=self.card,
            status=ReadingDistractorSet.Status.COMPLETED,
        )
        HiraganaKanjiDistractorSet.objects.filter(card=self.card).update(
            status=HiraganaKanjiDistractorSet.Status.STALE,
            last_error='stale_after_card_or_deck_change',
        )

        output = io.StringIO()
        call_command('audit_distractor_pools', '--repair', stdout=output)
        report = json.loads(output.getvalue())

        self.assertTrue(report['repair']['requested'])
        self.assertEqual(
            ReadingDistractorSet.objects.get(card=self.card).status,
            ReadingDistractorSet.Status.QUEUED,
        )
        self.assertEqual(
            HiraganaKanjiDistractorSet.objects.get(card=self.card).status,
            HiraganaKanjiDistractorSet.Status.STALE,
        )
        self.assertTrue(
            {
                DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
                DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
            }.issubset(
                set(DistractorGenerationJob.objects.filter(card=self.card).values_list('pipeline', flat=True))
            )
        )
        self.assertEqual(
            DeckDistractorRebuildJob.objects.get(deck=self.deck).status,
            DeckDistractorRebuildJob.Status.QUEUED,
        )

    @patch('api.services.distractor_pool_audit._reverse_violations')
    @patch('api.services.distractor_pool_audit._reading_violations')
    def test_summary_only_is_read_only_and_skips_deep_validation(
        self,
        reading_violations,
        reverse_violations,
    ):
        ReadingDistractorSet.objects.create(
            card=self.card,
            status=ReadingDistractorSet.Status.QUEUED,
            last_error='insufficient_verified_distractors',
        )
        before = {
            'sets': ReadingDistractorSet.objects.count(),
            'jobs': DistractorGenerationJob.objects.count(),
            'deck_jobs': DeckDistractorRebuildJob.objects.count(),
        }

        report = self._run(
            '--pipeline', 'kanji_to_hiragana', '--summary-only',
        )

        self.assertEqual(report['scope']['pipeline'], 'kanji_to_hiragana')
        self.assertTrue(report['scope']['summary_only'])
        self.assertEqual(report['kanji_to_hiragana']['eligible'], 1)
        self.assertEqual(report['kanji_to_hiragana']['queued'], 1)
        self.assertEqual(report['kanji_to_hiragana']['fallback_only'], 1)
        self.assertNotIn('hiragana_to_kanji', report)
        self.assertEqual(
            before,
            {
                'sets': ReadingDistractorSet.objects.count(),
                'jobs': DistractorGenerationJob.objects.count(),
                'deck_jobs': DeckDistractorRebuildJob.objects.count(),
            },
        )
        reading_violations.assert_not_called()
        reverse_violations.assert_not_called()

    @patch('api.services.distractor_pool_audit.resolve_required_version', return_value='9')
    @patch(
        'api.services.distractor_pool_audit.active_jmdict_snapshot',
        return_value=SimpleNamespace(source_version='dict-v1'),
    )
    def test_summary_counts_an_activated_v9_pool_as_ready(
        self,
        _snapshot,
        _required_version,
    ):
        prepared = ReadingDistractorSet.objects.create(
            card=self.card,
            status=ReadingDistractorSet.Status.COMPLETED,
            validation_version='9',
            source_dictionary_version='dict-v1',
        )
        for position, reading in enumerate(('かっこう', 'がこう', 'がっごう')):
            ReadingDistractorAssignment.objects.create(
                distractor_set=prepared,
                source_flashcard=self.card,
                position=position,
                source=ReadingDistractorAssignment.Source.CODEX_BACKFILL,
                distractor_reading=reading,
                normalized_reading=reading,
                normalized_reading_hash=normalized_reading_hash(reading),
                transformation_signature='rule:test',
                validation_status=(
                    ReadingDistractorAssignment.ValidationStatus.ACCEPTED
                ),
                validation_rule_version='9',
                source_fingerprint=reading_fingerprint(reading),
                validation_version='9',
            )

        report = self._run(
            '--pipeline', 'kanji_to_hiragana', '--summary-only',
        )

        self.assertEqual(report['kanji_to_hiragana']['ready'], 1)
        self.assertEqual(report['kanji_to_hiragana']['stale'], 0)
        self.assertEqual(report['kanji_to_hiragana']['fallback_only'], 0)

    def test_deep_audit_rejects_a_two_mora_suffix_mismatch(self):
        prepared = ReadingDistractorSet.objects.create(
            card=self.card,
            status=ReadingDistractorSet.Status.COMPLETED,
            valid_readings=['がっこう'],
        )
        for position, reading in enumerate(('かっこう', 'がこう', 'がっごう')):
            ReadingDistractorAssignment.objects.create(
                distractor_set=prepared,
                source_flashcard=self.card,
                position=position,
                source=ReadingDistractorAssignment.Source.CODEX_BACKFILL,
                distractor_reading=reading,
                normalized_reading=reading,
                normalized_reading_hash=normalized_reading_hash(reading),
                transformation_signature='rule:test',
                validation_status=(
                    ReadingDistractorAssignment.ValidationStatus.ACCEPTED
                ),
                validation_rule_version='9',
                source_fingerprint=reading_fingerprint(reading),
                validation_version='9',
            )

        report = self._run(
            '--pipeline', 'kanji_to_hiragana',
            '--card-id', str(self.card.pk),
        )

        self.assertEqual(report['kanji_to_hiragana']['ready'], 0)
        self.assertIn(
            'invalid_distractor_suffix_mismatch',
            report['invalid_records']['kanji_to_hiragana'][0]['violations'],
        )

    def test_deep_audit_rejects_pending_question_suffix_mismatch(self):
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
        question = LearnQuestion.objects.create(
            session=session,
            card=self.card,
            question_type=LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE,
            direction=LearnSession.Direction.FRONT_TO_BACK,
            prompt_snapshot='学校',
            correct_answer_snapshot='がっこう',
            choices=[
                {'card_id': self.card.pk, 'text': 'がっこう'},
                {'card_id': 1001, 'text': 'かっこう'},
                {'card_id': 1002, 'text': 'がこう'},
                {'card_id': 1003, 'text': 'がっごう'},
            ],
            accepted_orthographies=['がっこう'],
        )

        report = self._run(
            '--pipeline', 'kanji_to_hiragana',
            '--card-id', str(self.card.pk),
        )

        self.assertEqual(report['learn_questions']['invalid_snapshots'], 1)
        record = next(
            row for row in report['invalid_records']['learn_questions']
            if row['question_id'] == question.pk
        )
        self.assertIn('invalid_distractor_suffix_mismatch', record['violations'])

    @patch(
        'api.services.distractor_pool_audit._reverse_violations',
        side_effect=AssertionError('Hiragana to Kanji must not be audited'),
    )
    def test_pipeline_filter_does_not_audit_other_pipeline(self, _reverse):
        report = self._run('--pipeline', 'kanji_to_hiragana')

        self.assertIn('kanji_to_hiragana', report)
        self.assertNotIn('hiragana_to_kanji', report)
        self.assertEqual(
            report['learn_questions']['question_types'],
            [LearnQuestion.QuestionType.READING_MULTIPLE_CHOICE],
        )

    def test_repeated_card_id_deep_audits_exact_selected_cards(self):
        second = self._create_card('二')
        third = self._create_card('三')

        report = self._run(
            '--pipeline', 'kanji_to_hiragana',
            '--card-id', str(third.pk),
            '--card-id', str(self.card.pk),
        )

        self.assertEqual(
            report['scope']['selected_card_ids'],
            [self.card.pk, third.pk],
        )
        self.assertEqual(report['kanji_to_hiragana']['eligible'], 2)
        self.assertNotIn(second.pk, report['scope']['selected_card_ids'])

    def test_limit_selects_a_deterministic_bounded_sample(self):
        self._create_card('二')
        self._create_card('三')

        first = self._run('--pipeline', 'kanji_to_hiragana', '--limit', '2')
        second = self._run('--pipeline', 'kanji_to_hiragana', '--limit', '2')

        expected = list(Card.objects.order_by('id').values_list('id', flat=True)[:2])
        self.assertEqual(first['scope']['selected_card_ids'], expected)
        self.assertEqual(second['scope']['selected_card_ids'], expected)
        self.assertEqual(first, second)

    def test_invalid_card_id_is_rejected(self):
        with self.assertRaisesMessage(CommandError, 'Card does not exist: 999999'):
            self._run(
                '--pipeline', 'kanji_to_hiragana',
                '--card-id', '999999',
            )

    def test_scoped_options_cannot_be_combined_with_repair(self):
        with self.assertRaisesMessage(
            CommandError,
            'Scoped audit options are read-only and cannot be combined with --repair.',
        ):
            self._run('--repair', '--pipeline', 'kanji_to_hiragana')

    def test_deep_kanji_to_hiragana_query_count_is_bounded(self):
        for index in range(5):
            card = self._create_card(str(index))
            ReadingDistractorSet.objects.create(
                card=card,
                status=ReadingDistractorSet.Status.QUEUED,
            )

        with CaptureQueriesContext(connection) as captured:
            report = self._run('--pipeline', 'kanji_to_hiragana')

        self.assertEqual(report['kanji_to_hiragana']['eligible'], 6)
        self.assertLessEqual(len(captured), 12)

    def test_deep_audit_reports_reading_evidence_and_rule_quality_metrics(self):
        first = self._create_card('source-one')
        second = self._create_card('source-two')
        prepared = ReadingDistractorSet.objects.create(
            card=self.card,
            status=ReadingDistractorSet.Status.COMPLETED,
            valid_readings=[self.card.front_reading],
        )
        rows = (
            ('かっこう', ReadingDistractorAssignment.Source.SAME_DECK, first, ''),
            ('らっこう', ReadingDistractorAssignment.Source.SAME_DECK, second, ''),
            ('がっごう', ReadingDistractorAssignment.Source.CODEX_BACKFILL, None, 'rule:voicing_confusion'),
        )
        for position, (reading, source, source_card, signature) in enumerate(rows):
            normalized = normalize_reading(reading)
            ReadingDistractorAssignment.objects.create(
                distractor_set=prepared,
                source_flashcard=self.card,
                position=position,
                source=source,
                source_card=source_card,
                distractor_reading=reading,
                normalized_reading=normalized,
                normalized_reading_hash=normalized_reading_hash(normalized),
                transformation_signature=signature,
                validation_status=ReadingDistractorAssignment.ValidationStatus.ACCEPTED,
                source_fingerprint=reading_fingerprint(reading),
            )

        report = self._run(
            '--pipeline', 'kanji_to_hiragana',
            '--card-id', str(self.card.pk),
        )
        quality = report['kanji_to_hiragana_quality']

        self.assertEqual(quality['evidence_backed_distractors'], 2)
        self.assertEqual(quality['pure_synthetic_distractors'], 1)
        self.assertEqual(
            quality['source_distribution'],
            {'codex_backfill': 1, 'same_deck': 2},
        )
        self.assertEqual(
            quality['transformation_families'],
            {'voicing_confusion': 1},
        )

    @patch('api.services.distractor_pool_audit.resolve_card_reading_target')
    def test_deep_audit_reports_multi_reading_safety_metrics(self, resolve_target):
        self.card.front_content = '注ぐ'
        self.card.front_reading = 'つぐ'
        self.card.back_content = 'Rót'
        self.card.save(update_fields=[
            'front_content', 'front_reading', 'back_content',
        ])
        resolve_target.return_value = SimpleNamespace(
            valid_readings=('つぐ', 'そそぐ'),
            card_correct_reading='つぐ',
            ambiguity_mode='meaning_disambiguated',
            hint_required=True,
            hint_source='back_content',
            hint_present=True,
            hint_qualified=True,
            qualification_reason='exact_back_content_gloss_target_only',
            reading_support=(
                SimpleNamespace(
                    normalized_reading='つぐ',
                    entry_ids=(1002,),
                    sense_ids=(2001,),
                ),
                SimpleNamespace(
                    normalized_reading='そそぐ',
                    entry_ids=(1002,),
                    sense_ids=(2002,),
                ),
            ),
            error='',
        )
        sources = [self._create_card(f'source-{index}') for index in range(3)]
        prepared = ReadingDistractorSet.objects.create(
            card=self.card,
            status=ReadingDistractorSet.Status.COMPLETED,
            valid_readings=['つぐ', 'そそぐ'],
        )
        for position, (reading, source) in enumerate(
            zip(('ぬぐ', 'すぐ', 'ふぐ'), sources)
        ):
            ReadingDistractorAssignment.objects.create(
                distractor_set=prepared,
                source_flashcard=self.card,
                position=position,
                source=ReadingDistractorAssignment.Source.SAME_DECK,
                source_card=source,
                distractor_reading=reading,
                normalized_reading=reading,
                normalized_reading_hash=normalized_reading_hash(reading),
                validation_status=ReadingDistractorAssignment.ValidationStatus.ACCEPTED,
                source_fingerprint=reading_fingerprint(reading),
            )

        report = self._run(
            '--pipeline', 'kanji_to_hiragana',
            '--card-id', str(self.card.pk),
        )
        quality = report['kanji_to_hiragana_quality']
        target = report['kanji_to_hiragana_target_metrics'][0]

        self.assertEqual(quality['multi_reading_targets'], 1)
        self.assertEqual(quality['multi_reading_ready'], 1)
        self.assertEqual(quality['multi_reading_fallback'], 0)
        self.assertEqual(quality['multi_reading_with_hint'], 1)
        self.assertEqual(quality['multi_reading_semantically_disambiguable'], 1)
        self.assertEqual(quality['hint_present_count'], 1)
        self.assertEqual(quality['hint_disambiguation_qualified_count'], 1)
        self.assertEqual(quality['hint_present_but_not_disambiguating_count'], 0)
        self.assertEqual(quality['ambiguous_typing_blocked_count'], 0)
        self.assertEqual(quality['multi_reading_MCQs'], 1)
        self.assertEqual(quality['multi_reading_skipped'], 0)
        self.assertEqual(quality['double_correct_collision_count'], 0)
        self.assertEqual(quality['alternate_valid_reading_collision_count'], 0)
        self.assertEqual(target['card_id'], self.card.pk)
        self.assertEqual(target['valid_target_reading_count'], 2)
        self.assertEqual(target['ambiguity_mode'], 'meaning_disambiguated')
        self.assertEqual(target['target_reading_support_entry_ids'], [1002])
        self.assertEqual(target['target_reading_support_sense_ids'], [2001])
        self.assertTrue(target['shared_support'])
        self.assertEqual(target['shared_entry_ids'], [1002])
        self.assertEqual(target['shared_sense_ids'], [])
        self.assertEqual(target['hint_source'], 'back_content')
        self.assertTrue(target['hint_present'])
        self.assertTrue(target['hint_qualified'])
        self.assertEqual(
            target['qualification_reason'],
            'exact_back_content_gloss_target_only',
        )
        self.assertEqual(target['final_action'], 'multi_reading_mcq')
        self.assertEqual(target['alternate_valid_reading_collision_count'], 0)
        self.assertEqual(target['final_valid_target_reading_choice_count'], 1)

    @patch('api.services.distractor_pool_audit.resolve_card_reading_target')
    def test_deep_audit_reports_weak_hint_skip_and_typing_block(self, resolve_target):
        self.card.front_content = '治療'
        self.card.front_reading = 'ちりょう'
        self.card.back_content = 'điều trị'
        self.card.save(update_fields=[
            'front_content', 'front_reading', 'back_content',
        ])
        resolve_target.return_value = SimpleNamespace(
            valid_readings=('じりょう', 'ちりょう'),
            card_correct_reading='ちりょう',
            ambiguity_mode='pronunciation_variant_ambiguous',
            hint_required=False,
            hint_source='back_content',
            hint_present=True,
            hint_qualified=False,
            qualification_reason='shared_applicable_lexical_sense_support',
            reading_support=(
                SimpleNamespace(
                    normalized_reading='ちりょう',
                    entry_ids=(1316890,),
                    sense_ids=(9001,),
                ),
                SimpleNamespace(
                    normalized_reading='じりょう',
                    entry_ids=(1316890,),
                    sense_ids=(9001,),
                ),
            ),
            error='pronunciation_variant_ambiguous',
        )
        ReadingDistractorSet.objects.create(
            card=self.card,
            status=ReadingDistractorSet.Status.PAUSED,
            valid_readings=['じりょう', 'ちりょう'],
            last_error='pronunciation_variant_ambiguous',
        )

        report = self._run(
            '--pipeline', 'kanji_to_hiragana',
            '--card-id', str(self.card.pk),
        )
        quality = report['kanji_to_hiragana_quality']
        target = report['kanji_to_hiragana_target_metrics'][0]

        self.assertEqual(quality['multi_reading_pronunciation_variant_ambiguous'], 1)
        self.assertEqual(quality['hint_present_count'], 1)
        self.assertEqual(quality['hint_disambiguation_qualified_count'], 0)
        self.assertEqual(quality['hint_present_but_not_disambiguating_count'], 1)
        self.assertEqual(quality['ambiguous_typing_blocked_count'], 1)
        self.assertEqual(quality['multi_reading_MCQs'], 0)
        self.assertEqual(quality['multi_reading_skipped'], 1)
        self.assertEqual(quality['double_correct_collision_count'], 0)
        self.assertTrue(target['shared_support'])
        self.assertEqual(target['shared_entry_ids'], [1316890])
        self.assertEqual(target['shared_sense_ids'], [9001])
        self.assertEqual(target['final_action'], 'skip_pronunciation_unusable')
