import signal
import threading

from django.core.management.base import BaseCommand

from api.services.local_ai_queue import (
    process_next_local_ai_job,
    requeue_active_ai_job,
)


class Command(BaseCommand):
    help = 'Processes queued remote AI jobs sequentially in FIFO order.'

    def add_arguments(self, parser):
        parser.add_argument('--once', action='store_true', help='Process at most one queued job.')
        parser.add_argument('--poll-seconds', type=float, default=1.0)

    def handle(self, *args, **options):
        shutdown_requested = threading.Event()

        def request_shutdown(signum, frame):
            del signum, frame
            shutdown_requested.set()
            requeue_active_ai_job()

        previous_sigterm = signal.signal(signal.SIGTERM, request_shutdown)
        try:
            while not shutdown_requested.is_set():
                processed = process_next_local_ai_job()
                if options['once'] or shutdown_requested.is_set():
                    return
                if not processed:
                    shutdown_requested.wait(max(0.1, options['poll_seconds']))
        finally:
            signal.signal(signal.SIGTERM, previous_sigterm)
