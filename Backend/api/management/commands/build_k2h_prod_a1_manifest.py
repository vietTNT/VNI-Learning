import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from api.services.k2h_corpus_activation import (
    CorpusValidationError,
    build_import_manifest,
)


class Command(BaseCommand):
    help = 'Revalidate the audited K2H D2 corpus and write a locked import manifest.'

    def add_arguments(self, parser):
        parser.add_argument('--artifact', required=True)
        parser.add_argument('--out', required=True)
        parser.add_argument('--card-id', action='append', type=int, dest='card_ids')
        parser.add_argument('--allow-rejections', action='store_true')

    def handle(self, *args, **options):
        try:
            manifest = build_import_manifest(
                options['artifact'],
                card_ids=options['card_ids'],
                fail_on_rejection=not options['allow_rejections'],
            )
        except (CorpusValidationError, OSError) as exc:
            raise CommandError(str(exc)) from exc
        path = Path(options['out']).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2, default=str) + '\n',
            encoding='utf-8',
        )
        self.stdout.write(json.dumps({
            'manifest': str(path),
            'manifest_sha256': manifest['sha256'],
            'summary': manifest['summary'],
            'production_writes': 0,
        }, ensure_ascii=True, sort_keys=True))
