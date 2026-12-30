import json
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from api.models import (
    Card,
    Deck,
    DistractorGenerationJob,
    ReadingDistractorSet,
    User,
)
from api.services.distractor_generation import card_fingerprint
from api.services.lexicon import normalize_reading
from api.services.reading_distractors import (
    READING_VALIDATION_VERSION,
    reading_pool_fingerprint,
)


@override_settings(
    DISTRACTOR_PRECOMPUTE_ENABLED=False,
    DISTRACTOR_LEXICON_PRECOMPUTE_ENABLED=True,
)
class ReconcileDistractorJobsCommandTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='targeted-reconciliation-owner',
            password='test-password',
        )
        self.deck = Deck.objects.create(
            user=self.user,
            title='Targeted reconciliation deck',
            front_lang='Japanese',
            back_lang='Vietnamese',
        )
        self.card = self._card('簡略', 'かんりゃく')
        self.other_card = self._card('占い', 'うらない')
        DistractorGenerationJob.objects.all().delete()

    def _card(self, written, reading):
        return Card.objects.create(
            deck=self.deck,
            front_content=written,
            front_reading=reading,
            back_content='meaning',
        )

    def _legacy_job(self, card):
        return DistractorGenerationJob.objects.create(
            card=card,
            pipeline=DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
            algorithm_version='5',
            fingerprint=card_fingerprint(
                card,
                pipeline=DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
                algorithm_version='5',
            ),
        )

    def _current_fallback(self, card):
        return ReadingDistractorSet.objects.create(
            card=card,
            correct_answer_fingerprint=reading_pool_fingerprint(card),
            valid_readings=[normalize_reading(card.front_reading)],
            validation_version=READING_VALIDATION_VERSION,
            status=ReadingDistractorSet.Status.QUEUED,
            last_error='insufficient_verified_distractors',
        )

    def test_dry_run_predicts_action_without_mutating_any_job_or_pool(self):
        pool = self._current_fallback(self.card)
        legacy = self._legacy_job(self.card)
        before = {
            'status': legacy.status,
            'attempt_count': legacy.attempt_count,
            'algorithm_version': legacy.algorithm_version,
            'reason_code': legacy.reason_code,
            'updated_at': legacy.updated_at,
            'pool_updated_at': pool.updated_at,
            'job_count': DistractorGenerationJob.objects.count(),
        }
        output = StringIO()

        call_command(
            'reconcile_distractor_jobs',
            '--job-id',
            str(legacy.pk),
            '--dry-run',
            stdout=output,
        )

        legacy.refresh_from_db()
        pool.refresh_from_db()
        self.assertEqual(
            {
                'status': legacy.status,
                'attempt_count': legacy.attempt_count,
                'algorithm_version': legacy.algorithm_version,
                'reason_code': legacy.reason_code,
                'updated_at': legacy.updated_at,
                'pool_updated_at': pool.updated_at,
                'job_count': DistractorGenerationJob.objects.count(),
            },
            before,
        )
        report = json.loads(output.getvalue())
        self.assertTrue(report['dry_run'])
        self.assertEqual(report['results'][0]['action'], 'TERMINALIZE_LEGACY')
        self.assertEqual(report['results'][0]['replacement'], 'NONE')
        self.assertTrue(report['results'][0]['current_result_determinate'])

    def test_repeated_job_ids_are_bounded_and_reconciliation_is_idempotent(self):
        unrelated_card = self._card('道路', 'どうろ')
        first = self._legacy_job(self.card)
        second = self._legacy_job(self.other_card)
        unrelated = self._legacy_job(unrelated_card)
        self._current_fallback(self.card)
        self._current_fallback(self.other_card)

        call_command(
            'reconcile_distractor_jobs',
            '--job-id', str(first.pk),
            '--job-id', str(second.pk),
        )

        first.refresh_from_db()
        second.refresh_from_db()
        unrelated.refresh_from_db()
        first_completed_at = first.completed_at
        second_completed_at = second.completed_at
        self.assertEqual(first.status, DistractorGenerationJob.Status.FAILED)
        self.assertEqual(second.status, DistractorGenerationJob.Status.FAILED)
        self.assertEqual(unrelated.status, DistractorGenerationJob.Status.QUEUED)
        self.assertEqual(first.attempt_count, 0)
        self.assertEqual(second.attempt_count, 0)
        self.assertFalse(
            DistractorGenerationJob.objects.filter(
                algorithm_version=READING_VALIDATION_VERSION,
            ).exists()
        )

        output = StringIO()
        call_command(
            'reconcile_distractor_jobs',
            '--job-id', str(first.pk),
            '--job-id', str(second.pk),
            stdout=output,
        )

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.completed_at, first_completed_at)
        self.assertEqual(second.completed_at, second_completed_at)
        self.assertTrue(all(
            result['action'] == 'NOOP_TERMINAL'
            for result in json.loads(output.getvalue())['results']
        ))

    def test_missing_or_invalid_job_ids_fail_before_any_mutation(self):
        legacy = self._legacy_job(self.card)
        self._current_fallback(self.card)

        with self.assertRaises(CommandError):
            call_command('reconcile_distractor_jobs')
        with self.assertRaises(CommandError):
            call_command(
                'reconcile_distractor_jobs',
                '--job-id', str(legacy.pk),
                '--job-id', '999999',
            )

        legacy.refresh_from_db()
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.QUEUED)
        self.assertEqual(legacy.attempt_count, 0)

    @override_settings(READING_DISTRACTOR_ENV='production')
    def test_production_write_requires_confirmation_but_dry_run_does_not(self):
        legacy = self._legacy_job(self.card)
        self._current_fallback(self.card)

        with self.assertRaises(CommandError):
            call_command(
                'reconcile_distractor_jobs',
                '--job-id', str(legacy.pk),
            )

        legacy.refresh_from_db()
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.QUEUED)

        call_command(
            'reconcile_distractor_jobs',
            '--job-id', str(legacy.pk),
            '--dry-run',
        )
        legacy.refresh_from_db()
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.QUEUED)

        call_command(
            'reconcile_distractor_jobs',
            '--job-id', str(legacy.pk),
            '--confirm-production',
        )
        legacy.refresh_from_db()
        self.assertEqual(legacy.status, DistractorGenerationJob.Status.FAILED)
