from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from api.models import (
    Card,
    Deck,
    DistractorGenerationJob,
    HiraganaKanjiDistractorSet,
    LexiconEntry,
    LexiconReading,
    LexiconSnapshot,
    LexiconWrittenForm,
    ReadingDistractorAssignment,
    ReadingDistractorSet,
    User,
)
from api.services import distractor_generation, reading_distractors
from api.services.distractor_generation import (
    _claim_next_job,
    card_fingerprint,
    enqueue_card_distractor_generation,
    process_next_distractor_generation_job,
)
from api.services.hiragana_kanji_distractors import (
    ALGORITHM_VERSION as HIRAGANA_KANJI_ALGORITHM_VERSION,
    VALIDATION_VERSION as HIRAGANA_KANJI_VALIDATION_VERSION,
    prompt_fingerprint,
)
from api.services.lexicon import normalize_reading
from api.services.reading_distractors import (
    READING_VALIDATION_VERSION,
    PrecomputeResult as ReadingResult,
    get_prepared_reading_choices,
    normalized_reading_hash,
    reading_fingerprint,
    reading_pool_fingerprint,
)


@override_settings(
    DISTRACTOR_PRECOMPUTE_ENABLED=False,
    DISTRACTOR_LEXICON_PRECOMPUTE_ENABLED=True,
)
class DistractorQueueReconciliationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='reconciliation-owner',
            password='test-password',
        )
        self.deck = Deck.objects.create(
            user=self.user,
            title='Reconciliation deck',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        self.card = Card.objects.create(
            deck=self.deck,
            front_content='引く',
            front_reading='ひく',
            back_content='pull',
        )
        DistractorGenerationJob.objects.filter(card=self.card).delete()

    def _job(self, pipeline, *, algorithm_version=None, **overrides):
        algorithm_version = algorithm_version or {
            DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA:
                READING_VALIDATION_VERSION,
            DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI:
                HIRAGANA_KANJI_ALGORITHM_VERSION,
        }.get(pipeline, '1')
        values = {
            'card': self.card,
            'pipeline': pipeline,
            'algorithm_version': algorithm_version,
            'fingerprint': card_fingerprint(
                self.card,
                pipeline=pipeline,
                algorithm_version=algorithm_version,
            ),
        }
        values.update(overrides)
        return DistractorGenerationJob.objects.create(**values)

    def _current_reading_fallback(self, error='insufficient_verified_distractors'):
        prepared, _ = ReadingDistractorSet.objects.update_or_create(
            card=self.card,
            defaults={
                'correct_answer_fingerprint': reading_pool_fingerprint(self.card),
                'valid_readings': [normalize_reading(self.card.front_reading)],
                'source_dictionary_version': '',
                'validation_version': READING_VALIDATION_VERSION,
                'status': ReadingDistractorSet.Status.QUEUED,
                'last_error': error,
                'completed_at': None,
            },
        )
        prepared.assignments.all().delete()
        return prepared

    def _current_reading_ready(self):
        snapshot = LexiconSnapshot.objects.create(
            source_dictionary=LexiconSnapshot.Source.JMDICT,
            source_version='JMdict-queue-test',
            generated_on=date(2026, 7, 29),
            source_url='https://example.invalid/JMdict',
            checksum_sha256='b' * 64,
            license_name='CC BY-SA 4.0',
            license_url='https://www.edrdg.org/edrdg/licence.html',
            status=LexiconSnapshot.Status.READY,
            is_active=True,
            downloaded_at=timezone.now(),
            imported_at=timezone.now(),
        )
        entry = LexiconEntry.objects.create(
            snapshot=snapshot,
            entry_id=990100,
            part_of_speech=['v5k'],
            priority_score=1,
        )
        LexiconWrittenForm.objects.create(
            entry=entry,
            written_form=self.card.front_content,
            normalized_written_form=self.card.front_content,
        )
        LexiconReading.objects.create(
            entry=entry,
            reading=self.card.front_reading,
            normalized_reading=self.card.front_reading,
            mora_count=2,
            is_hiragana=True,
            is_eligible_distractor=True,
            priority_score=1,
        )
        trusted_cards = [
            Card.objects.create(
                deck=self.deck,
                front_content=written,
                front_reading=reading,
                back_content='trusted distractor',
            )
            for written, reading in (('敷く', 'しく'), ('靡く', 'びく'))
        ]
        prepared, _ = ReadingDistractorSet.objects.update_or_create(
            card=self.card,
            defaults={
                'correct_answer_fingerprint': reading_pool_fingerprint(self.card),
                'valid_readings': [normalize_reading(self.card.front_reading)],
                'source_dictionary_version': '',
                'validation_version': READING_VALIDATION_VERSION,
                'status': ReadingDistractorSet.Status.COMPLETED,
                'last_error': '',
            },
        )
        prepared.assignments.all().delete()
        rows = (
            ('しく', ReadingDistractorAssignment.Source.SAME_DECK, trusted_cards[0]),
            ('びく', ReadingDistractorAssignment.Source.SAME_DECK, trusted_cards[1]),
            ('ぴく', ReadingDistractorAssignment.Source.CODEX_BACKFILL, None),
        )
        for position, (value, source, source_card) in enumerate(rows):
            ReadingDistractorAssignment.objects.create(
                distractor_set=prepared,
                source_flashcard=self.card,
                position=position,
                source=source,
                source_card=source_card,
                distractor_reading=value,
                normalized_reading=normalize_reading(value),
                normalized_reading_hash=normalized_reading_hash(value),
                difficulty_band=ReadingDistractorAssignment.DifficultyBand.NEAR,
                transformation_signature='rule:voicing_confusion',
                validation_status=(
                    ReadingDistractorAssignment.ValidationStatus.ACCEPTED
                ),
                validation_rule_version=READING_VALIDATION_VERSION,
                source_fingerprint=reading_fingerprint(value),
                validation_version=READING_VALIDATION_VERSION,
            )
        self.assertEqual(
            len(get_prepared_reading_choices(self.card, increment_usage=False)),
            3,
        )
        return prepared

    @patch('api.services.distractor_generation.precompute_reading_distractors')
    def test_current_queued_job_with_current_ready_pool_is_terminal_noop(
        self,
        precompute_reading,
    ):
        self._current_reading_ready()
        job = self._job(DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA)

        self.assertTrue(process_next_distractor_generation_job())

        precompute_reading.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, DistractorGenerationJob.Status.SUCCEEDED)
        self.assertEqual(job.reason_code, '')

    @patch('api.services.distractor_generation.precompute_reading_distractors')
    def test_current_queued_job_with_current_fallback_is_terminal_noop(
        self,
        precompute_reading,
    ):
        self._current_reading_fallback()
        job = self._job(DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA)

        self.assertTrue(process_next_distractor_generation_job())

        precompute_reading.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, DistractorGenerationJob.Status.SUCCEEDED)
        self.assertEqual(
            job.reason_code,
            DistractorGenerationJob.ReasonCode.INSUFFICIENT_EVIDENCE,
        )
        self.assertEqual(job.error_message, 'insufficient_verified_distractors')

        enqueue_card_distractor_generation(self.card)

        job.refresh_from_db()
        self.assertEqual(job.status, DistractorGenerationJob.Status.SUCCEEDED)
        self.assertEqual(job.attempt_count, 1)

    @patch('api.services.distractor_generation.precompute_reading_distractors')
    def test_current_queued_job_with_stale_pool_executes_normally(
        self,
        precompute_reading,
    ):
        prepared = self._current_reading_fallback()
        prepared.correct_answer_fingerprint = 'stale'
        prepared.save(update_fields=['correct_answer_fingerprint'])
        job = self._job(DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA)
        precompute_reading.return_value = ReadingResult(
            card_id=self.card.pk,
            ready=True,
            status=ReadingDistractorSet.Status.COMPLETED,
        )

        self.assertTrue(process_next_distractor_generation_job())

        precompute_reading.assert_called_once_with(
            self.card,
            force=True,
            allow_ai=False,
        )
        job.refresh_from_db()
        self.assertEqual(job.status, DistractorGenerationJob.Status.SUCCEEDED)

    @patch('api.services.distractor_generation.precompute_hiragana_kanji_distractors')
    def test_hiragana_to_kanji_current_fallback_is_terminal_noop(
        self,
        precompute_reverse,
    ):
        HiraganaKanjiDistractorSet.objects.update_or_create(
            card=self.card,
            defaults={
                'prompt_fingerprint': prompt_fingerprint(self.card, None),
                'validation_version': HIRAGANA_KANJI_VALIDATION_VERSION,
                'status': HiraganaKanjiDistractorSet.Status.FAILED,
                'last_error': 'insufficient_structural_pool',
            },
        )
        job = self._job(DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI)

        self.assertTrue(process_next_distractor_generation_job())

        precompute_reverse.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, DistractorGenerationJob.Status.SUCCEEDED)
        self.assertEqual(
            job.reason_code,
            DistractorGenerationJob.ReasonCode.NO_VALID_KANJI_CANDIDATES,
        )

    def test_queued_legacy_job_is_superseded_before_claim_and_replaced_once(self):
        legacy = self._job(
            DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            algorithm_version='1',
        )

        claimed = _claim_next_job()

        legacy.refresh_from_db()
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.FAILED)
        self.assertEqual(legacy.reason_code, 'LEGACY_VERSION_SUPERSEDED')
        self.assertEqual(legacy.algorithm_version, '1')
        self.assertIsNotNone(claimed)
        self.assertNotEqual(claimed.pk, legacy.pk)
        self.assertEqual(claimed.algorithm_version, READING_VALIDATION_VERSION)
        self.assertEqual(
            DistractorGenerationJob.objects.filter(
                card=self.card,
                pipeline=DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
                algorithm_version=READING_VALIDATION_VERSION,
            ).count(),
            1,
        )

    def test_queued_legacy_job_with_current_ready_result_has_no_replacement(self):
        self._current_reading_ready()
        legacy = self._job(
            DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            algorithm_version='6',
            attempt_count=0,
        )

        claimed = _claim_next_job()

        legacy.refresh_from_db()
        self.assertIsNone(claimed)
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.FAILED)
        self.assertEqual(
            legacy.reason_code,
            'CURRENT_RESULT_ALREADY_DETERMINATE',
        )
        self.assertEqual(legacy.algorithm_version, '6')
        self.assertEqual(legacy.attempt_count, 0)
        self.assertFalse(
            DistractorGenerationJob.objects.filter(
                card=self.card,
                pipeline=DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
                algorithm_version=READING_VALIDATION_VERSION,
            ).exists()
        )

    def test_queued_legacy_job_with_current_fallback_has_no_replacement(self):
        prepared = self._current_reading_fallback()
        legacy = self._job(
            DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            algorithm_version='6',
            attempt_count=0,
        )
        pool_before = {
            'status': prepared.status,
            'last_error': prepared.last_error,
            'fingerprint': prepared.correct_answer_fingerprint,
            'updated_at': prepared.updated_at,
        }

        claimed = _claim_next_job()

        legacy.refresh_from_db()
        prepared.refresh_from_db()
        self.assertIsNone(claimed)
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.FAILED)
        self.assertEqual(
            legacy.reason_code,
            'CURRENT_RESULT_ALREADY_DETERMINATE',
        )
        self.assertEqual(legacy.algorithm_version, '6')
        self.assertEqual(legacy.attempt_count, 0)
        self.assertEqual(
            {
                'status': prepared.status,
                'last_error': prepared.last_error,
                'fingerprint': prepared.correct_answer_fingerprint,
                'updated_at': prepared.updated_at,
            },
            pool_before,
        )
        self.assertFalse(
            DistractorGenerationJob.objects.filter(
                card=self.card,
                pipeline=DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
                algorithm_version=READING_VALIDATION_VERSION,
            ).exists()
        )

    def test_queued_legacy_reverse_job_with_current_result_has_no_replacement(self):
        HiraganaKanjiDistractorSet.objects.update_or_create(
            card=self.card,
            defaults={
                'prompt_fingerprint': prompt_fingerprint(self.card, None),
                'validation_version': HIRAGANA_KANJI_VALIDATION_VERSION,
                'status': HiraganaKanjiDistractorSet.Status.FAILED,
                'last_error': 'insufficient_structural_pool',
            },
        )
        legacy = self._job(
            DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
            algorithm_version='1',
            attempt_count=0,
        )

        claimed = _claim_next_job()

        legacy.refresh_from_db()
        self.assertIsNone(claimed)
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.FAILED)
        self.assertEqual(
            legacy.reason_code,
            'CURRENT_RESULT_ALREADY_DETERMINATE',
        )
        self.assertEqual(legacy.algorithm_version, '1')
        self.assertEqual(legacy.attempt_count, 0)
        self.assertFalse(
            DistractorGenerationJob.objects.filter(
                card=self.card,
                pipeline=DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
                algorithm_version=HIRAGANA_KANJI_ALGORITHM_VERSION,
            ).exists()
        )

    def test_queued_legacy_job_does_not_duplicate_existing_current_job(self):
        legacy = self._job(
            DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            algorithm_version='1',
        )
        current = self._job(DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA)

        claimed = _claim_next_job()

        legacy.refresh_from_db()
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.FAILED)
        self.assertEqual(legacy.reason_code, 'CURRENT_VERSION_JOB_EXISTS')
        self.assertEqual(claimed.pk, current.pk)
        self.assertEqual(
            DistractorGenerationJob.objects.filter(
                card=self.card,
                pipeline=DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
                algorithm_version=READING_VALIDATION_VERSION,
            ).count(),
            1,
        )

    def test_queued_legacy_job_for_ineligible_card_has_no_replacement(self):
        Card.objects.filter(pk=self.card.pk).update(
            front_content='ねこ',
            front_reading='ねこ',
        )
        self.card.refresh_from_db()
        legacy = self._job(
            DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            algorithm_version='1',
        )

        claimed = _claim_next_job()

        legacy.refresh_from_db()
        self.assertIsNone(claimed)
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.FAILED)
        self.assertEqual(legacy.reason_code, 'CARD_NOT_ELIGIBLE')
        self.assertFalse(
            DistractorGenerationJob.objects.filter(
                card=self.card,
                pipeline=DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
                algorithm_version=READING_VALIDATION_VERSION,
            ).exists()
        )

    def test_queued_legacy_hiragana_to_kanji_job_uses_pipeline_version(self):
        legacy = self._job(
            DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
            algorithm_version='3',
        )

        claimed = _claim_next_job()

        legacy.refresh_from_db()
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.FAILED)
        self.assertEqual(legacy.reason_code, 'LEGACY_VERSION_SUPERSEDED')
        self.assertEqual(
            claimed.algorithm_version,
            HIRAGANA_KANJI_ALGORITHM_VERSION,
        )
        self.assertEqual(
            claimed.pipeline,
            DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
        )

    def test_queued_unsupported_pipeline_is_terminal_without_execution(self):
        legacy = self._job('future_pipeline', algorithm_version='1')

        claimed = _claim_next_job()

        legacy.refresh_from_db()
        self.assertIsNone(claimed)
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.FAILED)
        self.assertEqual(legacy.reason_code, 'UNSUPPORTED_PIPELINE')

    def test_legacy_supersede_path_is_idempotent(self):
        legacy = self._job(
            DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            algorithm_version='1',
        )

        claimed = _claim_next_job()
        first_completed_at = DistractorGenerationJob.objects.get(
            pk=legacy.pk,
        ).completed_at
        self.assertIsNone(_claim_next_job())

        legacy.refresh_from_db()
        self.assertEqual(legacy.completed_at, first_completed_at)
        self.assertEqual(claimed.algorithm_version, READING_VALIDATION_VERSION)
        self.assertEqual(
            DistractorGenerationJob.objects.filter(
                card=self.card,
                pipeline=DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
                algorithm_version=READING_VALIDATION_VERSION,
            ).count(),
            1,
        )

    def test_targeted_precompute_reconciles_matching_current_queue_job(self):
        job = self._job(DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA)
        snapshot = SimpleNamespace(source_version='test-jmdict')

        with (
            patch(
                'api.services.reading_distractors.active_jmdict_snapshot',
                return_value=snapshot,
            ),
            patch(
                'api.services.reading_distractors._confirmed_readings_with_suffix',
                return_value=([], ''),
            ),
        ):
            result = reading_distractors.precompute_card(self.card, force=True)

        self.assertEqual(result.error, 'source_reading_not_in_jmdict')
        job.refresh_from_db()
        self.assertEqual(job.status, DistractorGenerationJob.Status.SUCCEEDED)
        self.assertEqual(
            job.reason_code,
            DistractorGenerationJob.ReasonCode.NO_JMDICT_ENTRY,
        )
        self.assertEqual(job.attempt_count, 0)

    def test_reconciliation_is_idempotent_and_leaves_unrelated_job_unchanged(self):
        other_card = Card.objects.create(
            deck=self.deck,
            front_content='書く',
            front_reading='かく',
            back_content='write',
        )
        DistractorGenerationJob.objects.filter(card=other_card).delete()
        other = DistractorGenerationJob.objects.create(
            card=other_card,
            pipeline=DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            algorithm_version=READING_VALIDATION_VERSION,
            fingerprint=card_fingerprint(
                other_card,
                pipeline=DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
                algorithm_version=READING_VALIDATION_VERSION,
            ),
        )
        self._current_reading_fallback()
        job = self._job(DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA)
        reconcile = getattr(
            distractor_generation,
            'reconcile_current_job_result',
            None,
        )
        self.assertTrue(callable(reconcile))
        result = ReadingResult(
            card_id=self.card.pk,
            ready=False,
            status=ReadingDistractorSet.Status.QUEUED,
            error='insufficient_verified_distractors',
        )

        self.assertTrue(reconcile(
            self.card,
            pipeline=DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            result=result,
        ))
        job.refresh_from_db()
        first_completed_at = job.completed_at
        self.assertFalse(reconcile(
            self.card,
            pipeline=DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            result=result,
        ))

        job.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(job.completed_at, first_completed_at)
        self.assertEqual(other.status, DistractorGenerationJob.Status.QUEUED)
        self.assertEqual(other.attempt_count, 0)
