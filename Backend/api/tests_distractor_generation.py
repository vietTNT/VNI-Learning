from datetime import timedelta
from unittest.mock import patch

from django.db import OperationalError
from django.test import TestCase, override_settings
from django.utils import timezone

from api.management.commands.process_distractor_jobs import Command
from api.models import Card, Deck, DeckDistractorRebuildJob, DistractorGenerationJob, User
from api.services.distractor_generation import (
    _claim_next_job,
    _requeue_expired_jobs,
    card_fingerprint,
    enqueue_card_distractor_generation,
    enqueue_deck_distractor_generation,
    process_next_deck_distractor_rebuild_job,
    process_next_distractor_generation_job,
)
from api.services.hiragana_kanji_distractors import (
    ALGORITHM_VERSION as HIRAGANA_KANJI_ALGORITHM_VERSION,
    INSUFFICIENT_DISTINCT_LEXEMES_ERROR,
)
from api.services.hiragana_kanji_distractors import PrecomputeResult as ReverseResult
from api.services.reading_distractors import READING_VALIDATION_VERSION
from api.services.reading_distractors import PrecomputeResult as ReadingResult
from api.services.reading_distractors import request_deck_rebuild


@override_settings(
    DISTRACTOR_PRECOMPUTE_ENABLED=False,
    DISTRACTOR_LEXICON_PRECOMPUTE_ENABLED=True,
)
class DistractorGenerationQueueTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='queue-owner', password='test-password')
        self.deck = Deck.objects.create(
            user=self.user,
            title='Queued deck',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        self.card = Card.objects.create(
            deck=self.deck,
            front_content='\u732b',
            front_reading='\u306d\u3053',
            back_content='cat',
        )
        DeckDistractorRebuildJob.objects.filter(deck=self.deck).delete()

    def _job(self, pipeline, **overrides):
        algorithm_version = overrides.pop(
            'algorithm_version',
            {
                DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA:
                    READING_VALIDATION_VERSION,
                DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI:
                    HIRAGANA_KANJI_ALGORITHM_VERSION,
            }.get(pipeline, '1'),
        )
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

    def test_enqueue_card_creates_one_job_for_each_jmdict_direction(self):
        DistractorGenerationJob.objects.filter(card=self.card).delete()

        enqueue_card_distractor_generation(self.card)

        self.assertEqual(
            set(DistractorGenerationJob.objects.filter(card=self.card).values_list('pipeline', flat=True)),
            {
                DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
                DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
            },
        )

    def test_enqueue_does_not_duplicate_an_active_card_pipeline_version_job(self):
        DistractorGenerationJob.objects.filter(card=self.card).delete()

        enqueue_card_distractor_generation(self.card)
        enqueue_card_distractor_generation(self.card)

        self.assertEqual(DistractorGenerationJob.objects.filter(card=self.card).count(), 2)

    def test_deck_worker_enqueues_both_directions_for_every_eligible_card(self):
        second_card = Card.objects.create(
            deck=self.deck,
            front_content='\u72ac',
            front_reading='\u3044\u306c',
            back_content='dog',
        )
        DistractorGenerationJob.objects.all().delete()

        enqueue_deck_distractor_generation(self.deck.pk)

        self.assertEqual(
            set(DistractorGenerationJob.objects.values_list('card_id', 'pipeline')),
            {
                (self.card.pk, DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA),
                (self.card.pk, DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI),
                (second_card.pk, DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA),
                (second_card.pk, DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI),
            },
        )

    @patch('api.services.distractor_generation.precompute_reading_distractors')
    def test_worker_processes_kanji_to_hiragana_job_only(self, precompute_reading):
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        self._job(DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA)
        precompute_reading.return_value = ReadingResult(
            card_id=self.card.pk,
            ready=True,
            status='completed',
        )

        self.assertTrue(process_next_distractor_generation_job())

        precompute_reading.assert_called_once_with(
            self.card,
            force=True,
            allow_ai=False,
        )
        self.assertEqual(
            DistractorGenerationJob.objects.get(card=self.card).status,
            DistractorGenerationJob.Status.SUCCEEDED,
        )

    @patch('api.services.distractor_generation.precompute_hiragana_kanji_distractors')
    def test_worker_processes_hiragana_to_kanji_job_only(self, precompute_reverse):
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        self._job(DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI)
        precompute_reverse.return_value = ReverseResult(
            card_id=self.card.pk,
            ready=True,
            status='completed',
        )

        with patch('api.services.distractor_generation.get_provider') as get_provider:
            self.assertTrue(process_next_distractor_generation_job())

        precompute_reverse.assert_called_once_with(
            self.card,
            force=True,
            allow_ai=False,
        )
        get_provider.assert_not_called()
        self.assertEqual(
            DistractorGenerationJob.objects.get(card=self.card).status,
            DistractorGenerationJob.Status.SUCCEEDED,
        )

    @override_settings(DISTRACTOR_JOB_MAX_ATTEMPTS=1)
    @patch('api.services.distractor_generation.precompute_reading_distractors')
    def test_worker_exception_records_reason_and_stops_at_retry_limit(self, precompute_reading):
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        job = self._job(DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA)
        precompute_reading.side_effect = RuntimeError('database dropped')

        self.assertTrue(process_next_distractor_generation_job())

        job.refresh_from_db()
        self.assertEqual(job.status, DistractorGenerationJob.Status.FAILED)
        self.assertEqual(job.reason_code, DistractorGenerationJob.ReasonCode.UNEXPECTED_ERROR)
        self.assertEqual(job.error_message, 'database dropped')

    @patch('api.services.distractor_generation.precompute_reading_distractors')
    def test_insufficient_evidence_is_terminal_success_with_explicit_reason(self, precompute_reading):
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        job = self._job(DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA)
        precompute_reading.return_value = ReadingResult(
            card_id=self.card.pk,
            ready=False,
            status='paused',
            error='insufficient_verified_distractors',
        )

        self.assertTrue(process_next_distractor_generation_job())

        job.refresh_from_db()
        self.assertEqual(job.status, DistractorGenerationJob.Status.SUCCEEDED)
        self.assertEqual(job.reason_code, DistractorGenerationJob.ReasonCode.INSUFFICIENT_EVIDENCE)

    @patch('api.services.distractor_generation.precompute_hiragana_kanji_distractors')
    def test_insufficient_distinct_lexemes_is_terminal_typing_fallback(
        self,
        precompute_reverse,
    ):
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        job = self._job(DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI)
        precompute_reverse.return_value = ReverseResult(
            card_id=self.card.pk,
            ready=False,
            status='failed',
            candidate_count=3,
            error=INSUFFICIENT_DISTINCT_LEXEMES_ERROR,
        )

        self.assertTrue(process_next_distractor_generation_job())

        job.refresh_from_db()
        self.assertEqual(job.status, DistractorGenerationJob.Status.SUCCEEDED)
        self.assertEqual(
            job.reason_code,
            DistractorGenerationJob.ReasonCode.NO_VALID_KANJI_CANDIDATES,
        )
        self.assertEqual(job.error_message, INSUFFICIENT_DISTINCT_LEXEMES_ERROR)

    @override_settings(DISTRACTOR_JOB_LEASE_SECONDS=1)
    @patch('api.services.distractor_generation.precompute_hiragana_kanji_distractors')
    def test_abandoned_running_job_is_reclaimed_for_its_own_direction(self, precompute_reverse):
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        job = self._job(
            DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
            algorithm_version=HIRAGANA_KANJI_ALGORITHM_VERSION,
            status=DistractorGenerationJob.Status.RUNNING,
            attempt_count=1,
            started_at=timezone.now() - timedelta(seconds=2),
        )
        precompute_reverse.return_value = ReverseResult(
            card_id=self.card.pk,
            ready=True,
            status='completed',
        )

        self.assertTrue(process_next_distractor_generation_job())

        job.refresh_from_db()
        self.assertEqual(job.status, DistractorGenerationJob.Status.SUCCEEDED)
        self.assertEqual(job.attempt_count, 2)
        self.assertEqual(job.reason_code, '')

    @override_settings(DISTRACTOR_JOB_LEASE_SECONDS=1)
    def test_current_version_expired_job_keeps_normal_retry_contract(self):
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        job = self._job(
            DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            algorithm_version=READING_VALIDATION_VERSION,
            status=DistractorGenerationJob.Status.RUNNING,
            attempt_count=1,
            started_at=timezone.now() - timedelta(seconds=2),
        )

        _requeue_expired_jobs(DistractorGenerationJob)

        job.refresh_from_db()
        self.assertEqual(job.status, DistractorGenerationJob.Status.QUEUED)
        self.assertEqual(job.attempt_count, 1)
        self.assertEqual(job.reason_code, DistractorGenerationJob.ReasonCode.RETRY_BACKOFF)
        self.assertEqual(job.error_message, 'lease_expired')

    @override_settings(DISTRACTOR_JOB_LEASE_SECONDS=1)
    def test_legacy_expired_job_is_superseded_by_exactly_one_current_job(self):
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        legacy = self._job(
            DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            algorithm_version='1',
            status=DistractorGenerationJob.Status.RUNNING,
            attempt_count=1,
            started_at=timezone.now() - timedelta(seconds=2),
        )

        _requeue_expired_jobs(DistractorGenerationJob)

        legacy.refresh_from_db()
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.FAILED)
        self.assertEqual(legacy.reason_code, 'LEGACY_VERSION_SUPERSEDED')
        self.assertEqual(legacy.algorithm_version, '1')
        replacements = DistractorGenerationJob.objects.filter(
            card=self.card,
            pipeline=DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            algorithm_version=READING_VALIDATION_VERSION,
        )
        self.assertEqual(replacements.count(), 1)
        self.assertEqual(replacements.get().status, DistractorGenerationJob.Status.QUEUED)

    @override_settings(DISTRACTOR_JOB_LEASE_SECONDS=1)
    def test_legacy_expired_job_does_not_duplicate_existing_current_job(self):
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        legacy = self._job(
            DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            algorithm_version='1',
            status=DistractorGenerationJob.Status.RUNNING,
            started_at=timezone.now() - timedelta(seconds=2),
        )
        current = self._job(
            DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            algorithm_version=READING_VALIDATION_VERSION,
        )

        _requeue_expired_jobs(DistractorGenerationJob)

        legacy.refresh_from_db()
        current.refresh_from_db()
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.FAILED)
        self.assertEqual(legacy.reason_code, 'CURRENT_VERSION_JOB_EXISTS')
        self.assertEqual(current.status, DistractorGenerationJob.Status.QUEUED)
        self.assertEqual(
            DistractorGenerationJob.objects.filter(
                card=self.card,
                pipeline=DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
                algorithm_version=READING_VALIDATION_VERSION,
            ).count(),
            1,
        )

    @override_settings(DISTRACTOR_JOB_LEASE_SECONDS=1)
    def test_legacy_expired_job_for_deleted_card_creates_no_replacement(self):
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        self._job(
            DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            algorithm_version='1',
            status=DistractorGenerationJob.Status.RUNNING,
            started_at=timezone.now() - timedelta(seconds=2),
        )
        card_id = self.card.pk
        self.card.delete()

        _requeue_expired_jobs(DistractorGenerationJob)

        self.assertFalse(DistractorGenerationJob.objects.filter(card_id=card_id).exists())

    @override_settings(DISTRACTOR_JOB_LEASE_SECONDS=1)
    def test_legacy_expired_job_for_ineligible_card_has_no_replacement(self):
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        legacy = self._job(
            DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            algorithm_version='1',
            status=DistractorGenerationJob.Status.RUNNING,
            started_at=timezone.now() - timedelta(seconds=2),
        )
        Card.objects.filter(pk=self.card.pk).update(front_content='ねこ')
        self.card.refresh_from_db()

        _requeue_expired_jobs(DistractorGenerationJob)

        legacy.refresh_from_db()
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.FAILED)
        self.assertEqual(legacy.reason_code, 'CARD_NOT_ELIGIBLE')
        self.assertFalse(
            DistractorGenerationJob.objects.filter(
                card=self.card,
                pipeline=DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
                algorithm_version=READING_VALIDATION_VERSION,
            ).exists()
        )

    @override_settings(DISTRACTOR_JOB_LEASE_SECONDS=1, DISTRACTOR_JOB_MAX_ATTEMPTS=2)
    def test_current_version_expired_job_stops_at_retry_limit(self):
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        job = self._job(
            DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            algorithm_version=READING_VALIDATION_VERSION,
            status=DistractorGenerationJob.Status.RUNNING,
            attempt_count=2,
            started_at=timezone.now() - timedelta(seconds=2),
        )

        _requeue_expired_jobs(DistractorGenerationJob)

        job.refresh_from_db()
        self.assertEqual(job.status, DistractorGenerationJob.Status.FAILED)
        self.assertEqual(
            job.reason_code,
            DistractorGenerationJob.ReasonCode.RETRY_LIMIT_EXCEEDED,
        )
        self.assertEqual(job.error_message, 'lease_expired_retry_limit')

    @override_settings(DISTRACTOR_JOB_LEASE_SECONDS=1)
    def test_legacy_recovery_is_idempotent_and_enqueue_remains_unique(self):
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        legacy = self._job(
            DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            algorithm_version='1',
            status=DistractorGenerationJob.Status.RUNNING,
            started_at=timezone.now() - timedelta(seconds=2),
        )

        _requeue_expired_jobs(DistractorGenerationJob)
        first_completed_at = DistractorGenerationJob.objects.get(pk=legacy.pk).completed_at
        _requeue_expired_jobs(DistractorGenerationJob)
        enqueue_card_distractor_generation(self.card)
        enqueue_card_distractor_generation(self.card)

        legacy.refresh_from_db()
        self.assertEqual(legacy.completed_at, first_completed_at)
        self.assertEqual(legacy.algorithm_version, '1')
        self.assertEqual(
            DistractorGenerationJob.objects.filter(
                card=self.card,
                pipeline=DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
                algorithm_version=READING_VALIDATION_VERSION,
            ).count(),
            1,
        )

    @override_settings(DISTRACTOR_JOB_LEASE_SECONDS=1)
    def test_recovery_uses_stored_hiragana_to_kanji_pipeline(self):
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        legacy = self._job(
            DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
            algorithm_version='1',
            status=DistractorGenerationJob.Status.RUNNING,
            started_at=timezone.now() - timedelta(seconds=2),
        )

        _requeue_expired_jobs(DistractorGenerationJob)

        legacy.refresh_from_db()
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.FAILED)
        self.assertEqual(legacy.reason_code, 'LEGACY_VERSION_SUPERSEDED')
        replacement = DistractorGenerationJob.objects.get(
            card=self.card,
            pipeline=DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
            algorithm_version=HIRAGANA_KANJI_ALGORITHM_VERSION,
        )
        self.assertEqual(replacement.status, DistractorGenerationJob.Status.QUEUED)

    @override_settings(DISTRACTOR_JOB_LEASE_SECONDS=1)
    def test_unsupported_legacy_pipeline_is_terminal_without_replacement(self):
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        legacy = self._job(
            'future_pipeline',
            algorithm_version='1',
            status=DistractorGenerationJob.Status.RUNNING,
            started_at=timezone.now() - timedelta(seconds=2),
        )

        _requeue_expired_jobs(DistractorGenerationJob)

        legacy.refresh_from_db()
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.FAILED)
        self.assertEqual(legacy.reason_code, 'UNSUPPORTED_PIPELINE')
        self.assertEqual(DistractorGenerationJob.objects.filter(card=self.card).count(), 1)

    @override_settings(DISTRACTOR_JOB_LEASE_SECONDS=1)
    def test_claim_never_returns_expired_legacy_job(self):
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        legacy = self._job(
            DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            algorithm_version='1',
            status=DistractorGenerationJob.Status.RUNNING,
            started_at=timezone.now() - timedelta(seconds=2),
        )

        claimed = _claim_next_job()

        legacy.refresh_from_db()
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.FAILED)
        self.assertIsNotNone(claimed)
        self.assertNotEqual(claimed.pk, legacy.pk)
        self.assertEqual(claimed.pipeline, legacy.pipeline)
        self.assertEqual(claimed.algorithm_version, READING_VALIDATION_VERSION)

    def test_second_worker_cannot_claim_an_already_running_job(self):
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        self._job(DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA)

        first = _claim_next_job()
        second = _claim_next_job()

        self.assertIsNotNone(first)
        self.assertIsNone(second)

    def test_card_update_marks_active_jobs_for_requeue_without_cross_direction_duplicates(self):
        DistractorGenerationJob.objects.filter(card=self.card).delete()
        enqueue_card_distractor_generation(self.card)
        running = DistractorGenerationJob.objects.get(
            card=self.card,
            pipeline=DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
        )
        running.status = DistractorGenerationJob.Status.RUNNING
        running.started_at = timezone.now()
        running.save(update_fields=['status', 'started_at'])

        self.card.front_content = '\u72ac'
        self.card.save(update_fields=['front_content'])
        enqueue_card_distractor_generation(self.card)

        running.refresh_from_db()
        self.assertTrue(running.requeue_requested)
        self.assertEqual(DistractorGenerationJob.objects.filter(card=self.card).count(), 2)


class ProcessDistractorJobsCommandTests(TestCase):
    @patch('api.management.commands.process_distractor_jobs.time.sleep', side_effect=KeyboardInterrupt)
    @patch('api.management.commands.process_distractor_jobs.connections.close_all')
    @patch(
        'api.management.commands.process_distractor_jobs.process_next_distractor_generation_job',
        side_effect=OperationalError('database unavailable'),
    )
    def test_daemon_retries_after_a_database_disconnect(self, process_next, close_all, sleep):
        with self.assertRaises(KeyboardInterrupt):
            Command().handle(once=False, poll_seconds=0.1, enqueue_all=False)

        process_next.assert_called_once()
        close_all.assert_called_once()
        sleep.assert_called_once_with(0.1)


class DeckDistractorRecoveryTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='deck-job-owner', password='test-password')
        self.deck = Deck.objects.create(
            user=self.user,
            title='Deck recovery',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )

    @override_settings(DISTRACTOR_JOB_LEASE_SECONDS=1)
    def test_deck_worker_reclaims_an_expired_running_job(self):
        job = DeckDistractorRebuildJob.objects.create(
            deck=self.deck,
            status=DeckDistractorRebuildJob.Status.RUNNING,
            attempt_count=1,
            started_at=timezone.now() - timedelta(seconds=2),
        )

        self.assertTrue(process_next_deck_distractor_rebuild_job())

        job.refresh_from_db()
        self.assertEqual(job.status, DeckDistractorRebuildJob.Status.SUCCEEDED)
        self.assertEqual(job.attempt_count, 2)
