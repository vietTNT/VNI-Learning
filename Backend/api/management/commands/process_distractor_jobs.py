import time

from django.core.management.base import BaseCommand
from django.db import OperationalError, connections

from api.models import Deck
from api.services.kanji_review_ai import process_next_review
from api.services.distractor_generation import (
    enqueue_deck_distractor_rebuild,
    process_next_deck_distractor_rebuild_job,
    process_next_distractor_generation_job,
)


class Command(BaseCommand):
    help = 'Processes queued deck and card distractor jobs sequentially.'

    def add_arguments(self, parser):
        parser.add_argument('--once', action='store_true', help='Process at most one queued job.')
        parser.add_argument('--poll-seconds', type=float, default=1.0)
        parser.add_argument('--enqueue-all', action='store_true', help='Queue every existing card before processing.')

    def handle(self, *args, **options):
        if options['enqueue_all']:
            for deck_id in Deck.objects.values_list('id', flat=True).iterator():
                enqueue_deck_distractor_rebuild(deck_id)
        while True:
            try:
                processed = process_next_review()
                if not processed:
                    processed = process_next_deck_distractor_rebuild_job()
                if not processed:
                    processed = process_next_distractor_generation_job()
            except OperationalError:
                connections.close_all()
                if options['once']:
                    raise
                self.stderr.write(
                    self.style.WARNING('Database connection unavailable; retrying shortly.')
                )
                time.sleep(max(0.1, options['poll_seconds']))
                continue
            if options['once']:
                return
            if not processed:
                time.sleep(max(0.1, options['poll_seconds']))
