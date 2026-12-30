import json
import os
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from api.services.k2h_corpus_activation import (
    CorpusValidationError,
    apply_manifest,
    audit_activated_manifest,
    snapshot_activation_state,
    subset_manifest,
)


def _write_json(path, payload):
    resolved = Path(path).resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, default=str) + '\n',
        encoding='utf-8',
    )
    return resolved


class Command(BaseCommand):
    help = 'Apply an exact locked K2H PROD-A1 manifest subset with rollback evidence.'

    def add_arguments(self, parser):
        parser.add_argument('--manifest', required=True)
        parser.add_argument('--card-id', action='append', type=int, dest='card_ids')
        parser.add_argument('--limit', type=int)
        parser.add_argument('--rollback-out', required=True)
        parser.add_argument('--baseline-out', required=True)
        parser.add_argument('--report-out', required=True)
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--confirm-production', action='store_true')

    def handle(self, *args, **options):
        try:
            manifest = json.loads(Path(options['manifest']).read_text(encoding='utf-8'))
            ids = options['card_ids'] or [row['card_id'] for row in manifest['rows']]
            if options['limit'] is not None:
                if options['limit'] < 1:
                    raise CorpusValidationError('--limit must be at least 1.')
                ids = ids[:options['limit']]
            selected = subset_manifest(manifest, ids)
        except (CorpusValidationError, OSError, ValueError, KeyError) as exc:
            raise CommandError(str(exc)) from exc

        baseline = snapshot_activation_state(ids)
        baseline_path = _write_json(options['baseline_out'], baseline)
        rollback_path = _write_json(options['rollback_out'], baseline)
        if not options['apply']:
            report = {
                'applied': False,
                'selected': len(ids),
                'manifest_sha256': selected['sha256'],
                'production_writes': 0,
            }
        else:
            self._check_production_confirmation(options)
            try:
                changes = apply_manifest(selected)
                audit = audit_activated_manifest(selected)
            except CorpusValidationError as exc:
                raise CommandError(str(exc)) from exc
            report = {
                'applied': True,
                'selected': len(ids),
                'manifest_sha256': selected['sha256'],
                'changes': changes,
                'audit': audit,
                'production_writes': changes['created_or_updated'],
            }
        report.update({
            'baseline': str(baseline_path),
            'rollback': str(rollback_path),
            'card_ids': ids,
            'provider_calls': 0,
            'card_deck_writes': 0,
        })
        report_path = _write_json(options['report_out'], report)
        self.stdout.write(json.dumps({**report, 'report': str(report_path)}, ensure_ascii=True, sort_keys=True))

    def _check_production_confirmation(self, options):
        database = settings.DATABASES['default']
        host = str(database.get('HOST') or '').strip().casefold()
        engine = str(database.get('ENGINE') or '')
        environment = str(
            getattr(settings, 'READING_DISTRACTOR_ENV', '')
            or os.getenv('DJANGO_ENV', '')
            or 'unknown'
        ).casefold()
        remote = 'sqlite' not in engine and host not in {'', '127.0.0.1', 'localhost', '::1'}
        production = environment in {'prod', 'production'}
        if (remote or production) and not options['confirm_production']:
            raise CommandError(
                'Refusing production/remote activation without --confirm-production.'
            )
