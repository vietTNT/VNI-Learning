import json
import os

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from api.models import Card, DistractorGenerationJob

from api.services.distractor_generation import (
    process_next_deck_distractor_rebuild_job,
    process_next_distractor_generation_job,
)
from api.services.distractor_pool_audit import (
    audit_distractor_pools,
    repair_distractor_pools,
)


class Command(BaseCommand):
    help = (
        'Audit Japanese distractor pools and LearnQuestion snapshots. Default is read-only; '
        '--repair only queues existing workers.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--repair', action='store_true', help='Mark invalid/stale retryable pools and enqueue workers.')
        parser.add_argument('--process', action='store_true', help='Process queued jobs after --repair.')
        parser.add_argument('--max-jobs', type=int, default=100)
        parser.add_argument('--confirm-production', action='store_true')
        parser.add_argument(
            '--pipeline',
            choices=[
                'all',
                DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
                DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
            ],
            default='all',
            help='Read-only audit scope. Default audits both Japanese pipelines.',
        )
        parser.add_argument(
            '--card-id',
            action='append',
            type=int,
            dest='card_ids',
            help='Deep-audit one card; repeat this option for multiple cards.',
        )
        parser.add_argument(
            '--limit',
            type=int,
            help='Audit at most this many eligible cards in deterministic ID order.',
        )
        parser.add_argument(
            '--summary-only',
            action='store_true',
            help='Use aggregate counts only; skip per-candidate deep validation.',
        )

    def handle(self, *args, **options):
        if options['process'] and not options['repair']:
            raise CommandError('--process requires --repair.')
        if options['max_jobs'] < 1:
            raise CommandError('--max-jobs must be at least 1.')
        if options['limit'] is not None and options['limit'] < 1:
            raise CommandError('--limit must be at least 1.')
        scoped = (
            options['pipeline'] != 'all'
            or options['card_ids'] is not None
            or options['limit'] is not None
            or options['summary_only']
        )
        if options['repair'] and scoped:
            raise CommandError(
                'Scoped audit options are read-only and cannot be combined with --repair.'
            )
        card_ids = None
        if options['card_ids'] is not None:
            card_ids = sorted(set(options['card_ids']))
            existing = set(
                Card.objects.filter(pk__in=card_ids).values_list('pk', flat=True)
            )
            missing = [card_id for card_id in card_ids if card_id not in existing]
            if missing:
                raise CommandError(f'Card does not exist: {missing[0]}')
        if options['repair']:
            self._check_database_safety(options)
        audit_options = {
            'pipeline': options['pipeline'],
            'card_ids': card_ids,
            'limit': options['limit'],
            'summary_only': options['summary_only'],
        }
        before = audit_distractor_pools(**audit_options)
        repair = {'requested': bool(options['repair']), 'changes': {}, 'processed_jobs': 0}
        if options['repair']:
            repair['changes'] = repair_distractor_pools()
            if options['process']:
                for _ in range(options['max_jobs']):
                    processed = process_next_deck_distractor_rebuild_job()
                    if not processed:
                        processed = process_next_distractor_generation_job()
                    if not processed:
                        break
                    repair['processed_jobs'] += 1
            after = audit_distractor_pools(**audit_options)
        else:
            after = before
        self.stdout.write(json.dumps({
            'before': before,
            'after': after,
            'repair': repair,
        }, ensure_ascii=True, sort_keys=True))

    def _check_database_safety(self, options):
        database = settings.DATABASES['default']
        engine = str(database.get('ENGINE') or '')
        host = str(database.get('HOST') or '')
        environment = str(
            getattr(settings, 'READING_DISTRACTOR_ENV', '')
            or os.getenv('DJANGO_ENV', '')
            or 'unknown'
        )
        is_remote = 'sqlite' not in engine and host.strip().casefold() not in {'', '127.0.0.1', 'localhost', '::1'}
        is_production = environment.strip().casefold() in {'prod', 'production'}
        if (is_remote or is_production) and not options['confirm_production']:
            raise CommandError(
                'Refusing to repair a production/remote database without --confirm-production.'
            )
