import json
import os
import time
from collections import Counter
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from api.models import (
    Card,
    HiraganaKanjiDistractorCandidate,
    HiraganaKanjiDistractorSet,
    LexiconSnapshot,
)
from api.services.hiragana_kanji_distractors import (
    DEFAULT_POOL_TARGET,
    import_validated_candidate,
    precompute_card,
)
from api.services.lexicon import active_jmdict_snapshot
from api.services.query_batches import queryset_batches
from api.services.remote_provider_gate import (
    RemoteProviderGate,
    RemoteProviderGateViolation,
)


class Command(BaseCommand):
    help = (
        'Precompute local, evidence-verified Hiragana -> Kanji distractor pools. '
        'This command never calls AI or the network.'
    )

    def add_arguments(self, parser):
        scope = parser.add_mutually_exclusive_group()
        scope.add_argument('--all', action='store_true')
        scope.add_argument('--deck-id', type=int)
        scope.add_argument('--card-id', type=int)
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--force', action='store_true')
        parser.add_argument('--resume', action='store_true')
        parser.add_argument('--pool-target', type=int, default=DEFAULT_POOL_TARGET)
        parser.add_argument('--batch-size', type=int, default=200)
        parser.add_argument('--import-jsonl', type=Path)
        parser.add_argument('--export-missing', type=Path)
        parser.add_argument('--confirm-production', action='store_true')

    def handle(self, *args, **options):
        self._check_database_safety(options)
        if options['pool_target'] < 3:
            raise CommandError('--pool-target must be at least 3.')
        if options['batch_size'] < 1:
            raise CommandError('--batch-size must be at least 1.')
        snapshot = active_jmdict_snapshot()
        if snapshot is None:
            raise CommandError('No active, ready JMdict snapshot is available.')

        queryset = Card.objects.select_related('deck').order_by('deck_id', 'id')
        if options['deck_id']:
            queryset = queryset.filter(deck_id=options['deck_id'])
        elif options['card_id']:
            queryset = queryset.filter(pk=options['card_id'])
        if options['resume']:
            queryset = queryset.exclude(
                hiragana_kanji_distractor_set__status=HiraganaKanjiDistractorSet.Status.COMPLETED,
                hiragana_kanji_distractor_set__source_dictionary_version=snapshot.source_version,
            )

        started = time.monotonic()
        stats = Counter()
        source_counts = Counter()
        rejection_counts = Counter()
        missing = []
        deck_ids = set()
        batch_index = 0

        with RemoteProviderGate() as remote_gate:
            self._write_remote_gate_checkpoint(
                remote_gate,
                'before_batch',
                batch_index,
            )
            try:
                for cards in queryset_batches(
                    queryset,
                    batch_size=options['batch_size'],
                ):
                    for card in cards:
                        deck_ids.add(card.deck_id)
                        stats['cards_read'] += 1
                        result = precompute_card(
                            card,
                            force=options['force'],
                            dry_run=options['dry_run'],
                            pool_target=options['pool_target'],
                        )
                        stats[f'mode:{result.ambiguity_mode}'] += 1
                        if result.ready:
                            stats['cards_pool_minimum'] += 1
                            if result.candidate_count >= options['pool_target']:
                                stats['cards_pool_target'] += 1
                        else:
                            stats['cards_fallback'] += 1
                            if result.error == 'skipped_no_kanji':
                                stats['skipped_no_kanji'] += 1
                            else:
                                missing.append({
                                    'source_card_id': card.pk,
                                    'reason': result.error,
                                })
                        source_counts.update(result.source_counts)
                        rejection_counts.update(result.rejected_reasons)
                        stats['sets_created'] += result.sets_created
                        stats['sets_updated'] += result.sets_updated
                        stats['candidates_created'] += result.candidates_created
                        stats['candidates_updated'] += result.candidates_updated
                        stats['candidates_staled'] += result.candidates_staled
                        stats['records_skipped'] += result.records_skipped
                    batch_index += 1
                    self._write_remote_gate_checkpoint(
                        remote_gate,
                        'after_batch',
                        batch_index,
                    )

                imported = Counter()
                if options['import_jsonl']:
                    if options['dry_run']:
                        raise CommandError('--import-jsonl cannot be combined with --dry-run.')
                    imported = self._import_jsonl(options['import_jsonl'])

                if options['export_missing']:
                    self._export_missing(options['export_missing'], missing)
            except RemoteProviderGateViolation as exc:
                self._write_remote_gate_checkpoint(
                    remote_gate,
                    'violation',
                    batch_index,
                )
                raise CommandError(
                    f'STOP PLAN 15D: Hiragana -> Kanji attempted {exc.kind}: {exc.target}'
                ) from exc

        report = {
            'lexicon_sources': LexiconSnapshot.objects.filter(
                status=LexiconSnapshot.Status.READY,
            ).count(),
            'source_version': snapshot.source_version,
            'checksum_sha256': snapshot.checksum_sha256,
            'decks_read': len(deck_ids),
            'cards_read': stats['cards_read'],
            'cards_ineligible': stats['mode:ambiguous_unusable'],
            'cards_ambiguous': (
                stats['mode:meaning_required']
                + stats['mode:homophone_with_meaning_hint']
                + stats['mode:context_disambiguated']
                + stats['mode:ambiguous_unusable']
            ),
            'cards_unique_reading': (
                stats['mode:reading_unique']
                + stats['mode:unique_reading']
            ),
            'cards_meaning_hint': (
                stats['mode:meaning_required']
                + stats['mode:homophone_with_meaning_hint']
            ),
            'cards_context': stats['mode:context_disambiguated'],
            'cards_pool_minimum': stats['cards_pool_minimum'],
            'cards_pool_target': stats['cards_pool_target'],
            'cards_fallback': stats['cards_fallback'],
            'skipped_no_kanji': stats['skipped_no_kanji'],
            'distractors_by_source': dict(source_counts),
            'validator_rejections': dict(rejection_counts),
            'records_created': stats['sets_created'] + stats['candidates_created'],
            'records_updated': stats['sets_updated'] + stats['candidates_updated'],
            'records_staled': stats['candidates_staled'],
            'records_skipped': stats['records_skipped'],
            'record_changes': {
                'sets_created': stats['sets_created'],
                'sets_updated': stats['sets_updated'],
                'candidates_created': stats['candidates_created'],
                'candidates_updated': stats['candidates_updated'],
                'candidates_staled': stats['candidates_staled'],
            },
            'jsonl_import': dict(imported),
            'dry_run': options['dry_run'],
            'duration_seconds': round(time.monotonic() - started, 3),
            'ai_provider_calls': remote_gate.ai_provider_calls,
            'runtime_network_calls': remote_gate.runtime_network_calls,
        }
        self.stdout.write(json.dumps(report, ensure_ascii=True, sort_keys=True))

    def _write_remote_gate_checkpoint(self, gate, checkpoint, batch):
        self.stdout.write(json.dumps({
            'remote_provider_gate': gate.snapshot(
                checkpoint=checkpoint,
                batch=batch,
            ),
        }, ensure_ascii=True, sort_keys=True))

    @staticmethod
    def _import_jsonl(path):
        resolved = path.resolve()
        if not resolved.is_file():
            raise CommandError(f'JSONL file does not exist: {resolved}')
        stats = Counter()
        with resolved.open('r', encoding='utf-8') as stream:
            for line_number, raw in enumerate(stream, start=1):
                if not raw.strip():
                    continue
                try:
                    payload = json.loads(raw)
                    card = Card.objects.select_related('deck').get(
                        pk=int(payload['source_card_id']),
                    )
                    accepted, reason = import_validated_candidate(
                        card,
                        payload.get('candidate_text', ''),
                    )
                except (KeyError, TypeError, ValueError, Card.DoesNotExist, json.JSONDecodeError):
                    accepted, reason = False, 'invalid_jsonl_record'
                stats['accepted' if accepted else f'rejected:{reason}'] += 1
        return stats

    @staticmethod
    def _export_missing(path, rows):
        resolved = path.resolve()
        resolved.parent.mkdir(parents=True, exist_ok=True)
        with resolved.open('w', encoding='utf-8', newline='\n') as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=True) + '\n')

    def _check_database_safety(self, options):
        database = settings.DATABASES['default']
        engine = str(database.get('ENGINE') or '')
        host = str(database.get('HOST') or '')
        name = str(database.get('NAME') or '')
        environment = str(
            getattr(settings, 'READING_DISTRACTOR_ENV', '')
            or os.getenv('DJANGO_ENV', '')
            or 'unknown'
        )
        identity = {
            'database': {
                'engine': engine,
                'host': host,
                'name': name,
                'environment': environment,
            },
        }
        self.stdout.write(json.dumps(identity, ensure_ascii=True))
        local_hosts = {'', '127.0.0.1', 'localhost', '::1'}
        is_remote = 'sqlite' not in engine and host.strip().casefold() not in local_hosts
        is_production = environment.strip().casefold() in {'prod', 'production'}
        will_write = not options['dry_run'] or bool(options['import_jsonl'])
        if will_write and (is_remote or is_production) and not options['confirm_production']:
            raise CommandError(
                'Refusing to write Hiragana -> Kanji pools in a production/remote '
                'database without --confirm-production.'
            )
