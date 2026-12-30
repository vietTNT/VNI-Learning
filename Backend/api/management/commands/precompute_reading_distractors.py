import json
import os
from collections import Counter
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from api.models import (
    Card,
    DistractorCache,
    LexiconReading,
    ReadingDistractorAssignment,
    ReadingDistractorSet,
)
from api.services.hiragana_rules import LEADING_SMALL_HIRAGANA
from api.services.lexicon import active_jmdict_snapshot, normalize_reading
from api.services.query_batches import queryset_batches
from api.services.reading_distractors import (
    JAPANESE_LANGUAGE_KEYS,
    precompute_card,
)


class Command(BaseCommand):
    help = (
        'Backfill evidence-verified JMdict distractors for Learn mode '
        'Kanji -> Hiragana multiple-choice questions.'
    )

    def add_arguments(self, parser):
        selector = parser.add_mutually_exclusive_group(required=True)
        selector.add_argument('--all', action='store_true', dest='all_cards')
        selector.add_argument('--deck-id', type=int)
        selector.add_argument('--card-id', type=int)
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--force', action='store_true')
        parser.add_argument('--resume', action='store_true')
        parser.add_argument('--batch-size', type=int, default=200)
        parser.add_argument('--report', type=Path)
        parser.add_argument('--sample-size', type=int, default=100)
        parser.add_argument('--confirm-production', action='store_true')

    def handle(self, *args, **options):
        if options['batch_size'] < 1:
            raise CommandError('--batch-size must be at least 1.')
        if options['sample_size'] < 100:
            raise CommandError('--sample-size must be at least 100.')
        self._check_database_safety(options)
        snapshot = active_jmdict_snapshot()
        if snapshot is None:
            raise CommandError('No active, ready JMdict snapshot is available.')

        japanese_languages = Q()
        for language in JAPANESE_LANGUAGE_KEYS:
            japanese_languages |= Q(deck__front_lang__iexact=language)
        queryset = (
            Card.objects.filter(japanese_languages)
            .exclude(front_reading='')
            .select_related('deck')
            .order_by('deck_id', 'id')
        )
        if options['deck_id']:
            queryset = queryset.filter(deck_id=options['deck_id'])
        elif options['card_id']:
            queryset = queryset.filter(pk=options['card_id'])
        if options['resume']:
            queryset = queryset.exclude(
                reading_distractor_set__status=ReadingDistractorSet.Status.COMPLETED,
                reading_distractor_set__source_dictionary_version=snapshot.source_version,
            )
        if not queryset.exists():
            raise CommandError('No cards matched the requested selector.')

        stats = {
            'total_flashcards_checked': 0,
            'confirmed_kanji_reading_pairs': 0,
            'multiple_valid_readings': 0,
            'cards_with_three_distractors': 0,
            'cards_falling_back_to_typed': 0,
            'skipped_no_kanji': 0,
            'verified_jmdict_distractors': 0,
            'rejected_leading_small_kana': 0,
            'rejected_not_in_dictionary': 0,
            'rejected_other_valid_reading': 0,
            'runtime_ai_calls': 0,
            'errors': Counter(),
            'dry_run': bool(options['dry_run']),
        }
        for cards in queryset_batches(
            queryset,
            batch_size=options['batch_size'],
        ):
            if options['dry_run']:
                self._process_cards(cards, options, stats)
            else:
                with transaction.atomic():
                    self._process_cards(cards, options, stats)

        self._audit_legacy_rejections(queryset, snapshot, stats)
        if not options['dry_run']:
            stats['verified_jmdict_distractors'] = ReadingDistractorAssignment.objects.filter(
                distractor_set__card__in=queryset,
                validation_status=ReadingDistractorAssignment.ValidationStatus.ACCEPTED,
                evidence_lexicon_reading__isnull=False,
                source_dictionary='jmdict',
                source_dictionary_version=snapshot.source_version,
            ).count()

        report = {
            **{key: value for key, value in stats.items() if key != 'errors'},
            'errors': dict(stats['errors']),
            'source_dictionary': snapshot.source_dictionary,
            'source_dictionary_version': snapshot.source_version,
            'source_generated_on': (
                snapshot.generated_on.isoformat()
                if snapshot.generated_on
                else None
            ),
            'source_checksum_sha256': snapshot.checksum_sha256,
            'quality_gates': self._quality_gates(queryset, snapshot, options['dry_run']),
            'manual_review_sample': (
                [] if options['dry_run']
                else self._manual_sample(queryset, options['sample_size'])
            ),
        }
        if options['report']:
            options['report'].parent.mkdir(parents=True, exist_ok=True)
            options['report'].write_text(
                json.dumps(report, ensure_ascii=False, indent=2),
                encoding='utf-8',
            )
            report['report_path'] = str(options['report'].resolve())
        self.stdout.write(json.dumps(report, ensure_ascii=True))

    @staticmethod
    def _process_cards(cards, options, stats):
        for card in cards:
            result = precompute_card(
                card,
                dry_run=options['dry_run'],
                force=options['force'],
            )
            stats['total_flashcards_checked'] += 1
            if result.error not in {
                'source_reading_not_in_jmdict',
                'not_eligible',
                'skipped_no_kanji',
                'lexicon_snapshot_unavailable',
            }:
                stats['confirmed_kanji_reading_pairs'] += 1
            if len(result.valid_readings) > 1:
                stats['multiple_valid_readings'] += 1
            if result.ready:
                stats['cards_with_three_distractors'] += 1
            elif result.error == 'skipped_no_kanji':
                stats['skipped_no_kanji'] += 1
                stats['errors'][result.error] += 1
            else:
                stats['cards_falling_back_to_typed'] += 1
                stats['errors'][result.error or 'unknown'] += 1

    @staticmethod
    def _audit_legacy_rejections(queryset, snapshot, stats):
        valid_by_card = {
            prepared.card_id: {
                normalize_reading(value)
                for value in (prepared.valid_readings or [])
            }
            for prepared in ReadingDistractorSet.objects.filter(card__in=queryset)
        }
        dictionary_keys = set(
            LexiconReading.objects.filter(entry__snapshot=snapshot)
            .values_list('normalized_reading', flat=True)
            .distinct()
        )
        for row in DistractorCache.objects.filter(card__in=queryset).only(
            'card_id',
            'distractor_text',
            'normalized_text',
        ).iterator(chunk_size=1000):
            raw = str(row.distractor_text or '')
            key = normalize_reading(raw)
            if raw and raw[0] in LEADING_SMALL_HIRAGANA:
                stats['rejected_leading_small_kana'] += 1
            if key not in dictionary_keys:
                stats['rejected_not_in_dictionary'] += 1
            if key in valid_by_card.get(row.card_id, set()):
                stats['rejected_other_valid_reading'] += 1

    @staticmethod
    def _quality_gates(queryset, snapshot, dry_run):
        if dry_run:
            return {
                'accepted_with_dictionary_evidence_percent': None,
                'distractors_equal_to_valid_reading': None,
                'distractors_starting_small_kana': None,
                'ambiguous_single_answer_questions': None,
                'runtime_ai_calls': 0,
            }
        assignments = ReadingDistractorAssignment.objects.filter(
            distractor_set__card__in=queryset,
            validation_status=ReadingDistractorAssignment.ValidationStatus.ACCEPTED,
        )
        accepted_count = assignments.count()
        evidenced_count = assignments.filter(
            evidence_lexicon_reading__isnull=False,
            source_dictionary=snapshot.source_dictionary,
            source_dictionary_version=snapshot.source_version,
        ).count()
        equal_to_valid = 0
        starts_small = 0
        for assignment in assignments.select_related('distractor_set').iterator(chunk_size=1000):
            if normalize_reading(assignment.distractor_reading) in {
                normalize_reading(value)
                for value in (assignment.distractor_set.valid_readings or [])
            }:
                equal_to_valid += 1
            if (
                assignment.distractor_reading
                and assignment.distractor_reading[0] in LEADING_SMALL_HIRAGANA
            ):
                starts_small += 1
        ambiguous_completed = 0
        completed_sets = ReadingDistractorSet.objects.filter(
            card__in=queryset,
            status=ReadingDistractorSet.Status.COMPLETED,
        ).select_related('card').prefetch_related('assignments')
        for prepared in completed_sets:
            valid = {
                normalize_reading(value)
                for value in (prepared.valid_readings or [])
            }
            final = {normalize_reading(prepared.card.front_reading)} | {
                normalize_reading(row.distractor_reading)
                for row in prepared.assignments.all()
                if row.validation_status
                == ReadingDistractorAssignment.ValidationStatus.ACCEPTED
            }
            if len(final & valid) != 1:
                ambiguous_completed += 1
        return {
            'accepted_with_dictionary_evidence_percent': (
                round(evidenced_count * 100 / accepted_count, 2)
                if accepted_count
                else 100.0
            ),
            'distractors_equal_to_valid_reading': equal_to_valid,
            'distractors_starting_small_kana': starts_small,
            'ambiguous_single_answer_questions': ambiguous_completed,
            'runtime_ai_calls': 0,
        }

    @staticmethod
    def _manual_sample(queryset, sample_size):
        rows = (
            ReadingDistractorSet.objects.filter(
                card__in=queryset,
                status=ReadingDistractorSet.Status.COMPLETED,
            )
            .select_related('card')
            .prefetch_related('assignments')
            .order_by('card_id')[:sample_size]
        )
        return [
            {
                'card_id': prepared.card_id,
                'prompt': prepared.card.front_content,
                'correct_reading': prepared.card.front_reading,
                'valid_readings': prepared.valid_readings,
                'distractors': [
                    {
                        'reading': assignment.distractor_reading,
                        'evidence_entry_id': assignment.evidence_lexicon_entry_id,
                        'evidence_written_form': assignment.evidence_written_form,
                        'score': assignment.score,
                        'difficulty_band': assignment.difficulty_band,
                        'transformation_signature': assignment.transformation_signature,
                    }
                    for assignment in prepared.assignments.all()
                    if assignment.validation_status
                    == ReadingDistractorAssignment.ValidationStatus.ACCEPTED
                ],
            }
            for prepared in rows
        ]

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
        local_hosts = {'', '127.0.0.1', 'localhost', '::1'}
        is_remote = 'sqlite' not in engine and host.strip().casefold() not in local_hosts
        is_production = environment.strip().casefold() in {'prod', 'production'}
        self.stdout.write(json.dumps({
            'database': {
                'engine': engine,
                'host': host,
                'name': name,
                'environment': environment,
            },
        }))
        if (
            not options['dry_run']
            and (is_remote or is_production)
            and not options['confirm_production']
        ):
            raise CommandError(
                'Refusing to write to a production/remote database without '
                '--confirm-production.'
            )
