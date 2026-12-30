import json
import os
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from api.services.k2h_corpus_activation import rollback_activation


class Command(BaseCommand):
    help = 'Restore the exact Card + K2H pipeline state from a PROD-A1 rollback snapshot.'

    def add_arguments(self, parser):
        parser.add_argument('--snapshot', required=True)
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--confirm-production', action='store_true')

    def handle(self, *args, **options):
        try:
            snapshot = json.loads(Path(options['snapshot']).read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        if not options['apply']:
            self.stdout.write(json.dumps({
                'applied': False,
                'cards': len(snapshot.get('card_ids', [])),
                'production_writes': 0,
            }, sort_keys=True))
            return
        self._check_production_confirmation(options)
        result = rollback_activation(snapshot)
        self.stdout.write(json.dumps({
            'applied': True,
            **result,
            'provider_calls': 0,
        }, sort_keys=True))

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
                'Refusing production/remote rollback without --confirm-production.'
            )
