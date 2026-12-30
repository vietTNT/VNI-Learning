import json

from django.core.management.base import BaseCommand, CommandError

from api.services.vnext_simulation import (
    simulate_h2k_vnext,
    simulate_k2h_vnext,
)


class Command(BaseCommand):
    help = 'Read-only VNext distractor simulation. It never persists pools or calls AI.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--pipeline',
            choices=('kanji_to_hiragana', 'hiragana_to_kanji'),
            required=True,
        )
        parser.add_argument('--card-id', action='append', type=int, dest='card_ids')
        parser.add_argument('--limit', type=int)

    def handle(self, *args, **options):
        if options['limit'] is not None and options['limit'] < 1:
            raise CommandError('--limit must be at least 1')
        kwargs = {
            'card_ids': options['card_ids'],
            'limit': options['limit'],
        }
        report = (
            simulate_k2h_vnext(**kwargs)
            if options['pipeline'] == 'kanji_to_hiragana'
            else simulate_h2k_vnext(**kwargs)
        )
        self.stdout.write(json.dumps(report, ensure_ascii=True, sort_keys=True))
