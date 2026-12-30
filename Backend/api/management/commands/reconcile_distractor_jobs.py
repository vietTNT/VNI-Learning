import json
import os

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from api.models import DistractorGenerationJob
from api.services.distractor_generation import reconcile_distractor_job


class Command(BaseCommand):
    help = 'Safely reconcile explicitly selected legacy distractor queue jobs.'

    def add_arguments(self, parser):
        parser.add_argument('--job-id', action='append', type=int, dest='job_ids')
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--confirm-production', action='store_true')

    def handle(self, *args, **options):
        job_ids = list(dict.fromkeys(options.get('job_ids') or ()))
        if not job_ids:
            raise CommandError('At least one --job-id is required.')
        if any(job_id <= 0 for job_id in job_ids):
            raise CommandError('--job-id values must be positive integers.')

        existing_ids = set(
            DistractorGenerationJob.objects.filter(pk__in=job_ids)
            .values_list('pk', flat=True)
        )
        missing_ids = [job_id for job_id in job_ids if job_id not in existing_ids]
        if missing_ids:
            raise CommandError(
                'Distractor job IDs not found: '
                + ', '.join(str(job_id) for job_id in missing_ids)
            )

        self._check_database_safety(options)
        with transaction.atomic():
            results = [
                reconcile_distractor_job(
                    job_id,
                    dry_run=options['dry_run'],
                    context='targeted',
                )
                for job_id in job_ids
            ]
        self.stdout.write(json.dumps({
            'dry_run': options['dry_run'],
            'requested_job_ids': job_ids,
            'results': results,
        }, ensure_ascii=True, sort_keys=True))

    @staticmethod
    def _check_database_safety(options):
        if options['dry_run']:
            return
        database = settings.DATABASES['default']
        engine = str(database.get('ENGINE') or '')
        host = str(database.get('HOST') or '')
        environment = str(
            getattr(settings, 'READING_DISTRACTOR_ENV', '')
            or os.getenv('DJANGO_ENV', '')
            or 'unknown'
        )
        local_hosts = {'', '127.0.0.1', 'localhost', '::1'}
        is_remote = (
            'sqlite' not in engine
            and host.strip().casefold() not in local_hosts
        )
        is_production = environment.strip().casefold() in {
            'prod',
            'production',
        }
        if (is_remote or is_production) and not options['confirm_production']:
            raise CommandError(
                'Refusing to reconcile jobs on a production/remote database '
                'without --confirm-production.'
            )
