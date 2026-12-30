import gzip
import hashlib
import json
import os
import re
from datetime import datetime, timezone as datetime_timezone
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from lxml import etree

from api.models import (
    HiraganaKanjiDistractorCandidate,
    HiraganaKanjiDistractorSet,
    LexiconEntry,
    LexiconReading,
    LexiconSense,
    LexiconSnapshot,
    LexiconWrittenForm,
    ReadingDistractorAssignment,
    ReadingDistractorSet,
)
from api.services.lexicon import (
    ARCHAIC_LABELS,
    NAME_LABELS,
    OBSOLETE_LABELS,
    RARE_LABELS,
    is_valid_hiragana_reading,
    mora_count,
    normalize_reading,
    normalize_written,
    priority_score,
)
from api.services.hiragana_kanji_distractors import clear_precompute_caches


DEFAULT_SOURCE_URL = 'http://ftp.edrdg.org/pub/Nihongo/JMdict_e.gz'
LICENSE_NAME = 'Creative Commons Attribution-ShareAlike 4.0'
LICENSE_URL = 'https://www.edrdg.org/edrdg/licence.html'
VERSION_RE = re.compile(r'JMdict created:\s*(\d{4}-\d{2}-\d{2})')


def _element_value(element):
    if element is None:
        return ''
    if len(element) and getattr(element[0], 'name', None):
        return str(element[0].name)
    return str(element.text or '').strip()


def _values(parent, tag):
    return [
        value
        for value in (_element_value(element) for element in parent.findall(tag))
        if value
    ]


def _all_senses_have(senses, labels):
    return bool(senses) and all(
        bool(set(_values(sense, 'misc')) & labels)
        for sense in senses
    )


def _all_senses_have_dialect(senses):
    return bool(senses) and all(bool(_values(sense, 'dial')) for sense in senses)


class Command(BaseCommand):
    help = 'Import an immutable JMdict snapshot with reading restrictions and evidence metadata.'

    def add_arguments(self, parser):
        parser.add_argument('path', type=Path)
        parser.add_argument('--source-url', default=DEFAULT_SOURCE_URL)
        parser.add_argument('--source-version')
        parser.add_argument('--expected-sha256')
        parser.add_argument('--batch-size', type=int, default=1000)
        parser.add_argument('--confirm-production', action='store_true')

    def handle(self, *args, **options):
        clear_precompute_caches()
        path = options['path'].resolve()
        if not path.exists() or not path.is_file():
            raise CommandError(f'JMdict file does not exist: {path}')
        if options['batch_size'] < 1:
            raise CommandError('--batch-size must be at least 1.')
        self._check_database_safety(options)

        checksum = self._checksum(path)
        expected = str(options['expected_sha256'] or '').strip().casefold()
        if expected and checksum != expected:
            raise CommandError(
                f'Checksum mismatch: expected {expected}, received {checksum}.'
            )
        version_date = self._read_version_date(path)
        source_version = (
            str(options['source_version']).strip()
            if options['source_version']
            else f'JMdict-{version_date}'
        )

        existing = LexiconSnapshot.objects.filter(checksum_sha256=checksum).first()
        if existing and existing.status == LexiconSnapshot.Status.READY:
            sense_stats = self._backfill_missing_senses(
                existing,
                path,
                batch_size=options['batch_size'],
            )
            self.stdout.write(json.dumps({
                'snapshot_id': existing.pk,
                'source_version': existing.source_version,
                'checksum_sha256': checksum,
                'already_imported': True,
                **sense_stats,
            }))
            return
        version_collision = LexiconSnapshot.objects.filter(
            source_dictionary=LexiconSnapshot.Source.JMDICT,
            source_version=source_version,
        ).exclude(checksum_sha256=checksum)
        if version_collision.exists():
            raise CommandError(
                f'Source version {source_version} already exists with a different checksum.'
            )
        if existing:
            existing.delete()

        downloaded_at = datetime.fromtimestamp(
            path.stat().st_mtime,
            tz=datetime_timezone.utc,
        )
        snapshot = LexiconSnapshot.objects.create(
            source_dictionary=LexiconSnapshot.Source.JMDICT,
            source_version=source_version,
            generated_on=version_date,
            source_url=options['source_url'],
            checksum_sha256=checksum,
            file_size_bytes=path.stat().st_size,
            license_name=LICENSE_NAME,
            license_url=LICENSE_URL,
            downloaded_at=downloaded_at,
        )
        stats = {
            'schema_version': 2,
            'entries': 0,
            'written_forms': 0,
            'readings': 0,
            'senses': 0,
            'eligible_readings': 0,
        }
        try:
            batch = []
            for parsed in self._iter_entries(path):
                batch.append(parsed)
                if len(batch) >= options['batch_size']:
                    self._store_batch(snapshot, batch, stats)
                    batch = []
            if batch:
                self._store_batch(snapshot, batch, stats)
            with transaction.atomic():
                LexiconSnapshot.objects.filter(
                    source_dictionary=LexiconSnapshot.Source.JMDICT,
                    is_active=True,
                ).exclude(pk=snapshot.pk).update(is_active=False)
                ReadingDistractorAssignment.objects.filter(
                    validation_status=ReadingDistractorAssignment.ValidationStatus.ACCEPTED,
                ).exclude(source_dictionary_version=source_version).update(
                    validation_status=ReadingDistractorAssignment.ValidationStatus.STALE,
                    updated_at=timezone.now(),
                )
                ReadingDistractorSet.objects.exclude(
                    source_dictionary_version=source_version,
                ).update(
                    status=ReadingDistractorSet.Status.QUEUED,
                    last_error='stale_after_lexicon_update',
                    completed_at=None,
                    updated_at=timezone.now(),
                )
                HiraganaKanjiDistractorCandidate.objects.filter(
                    validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED,
                ).update(
                    validation_status=HiraganaKanjiDistractorCandidate.ValidationStatus.STALE,
                    updated_at=timezone.now(),
                )
                HiraganaKanjiDistractorSet.objects.update(
                    status=HiraganaKanjiDistractorSet.Status.STALE,
                    last_error='stale_after_lexicon_update',
                    completed_at=None,
                    updated_at=timezone.now(),
                )
                snapshot.status = LexiconSnapshot.Status.READY
                snapshot.is_active = True
                snapshot.imported_at = timezone.now()
                snapshot.import_metadata = stats
                snapshot.save()
                from api.services.distractor_generation import (
                    enqueue_dictionary_distractor_rebuilds,
                )
                transaction.on_commit(enqueue_dictionary_distractor_rebuilds)
        except Exception as exc:
            snapshot.status = LexiconSnapshot.Status.FAILED
            snapshot.import_metadata = {
                **stats,
                'error': type(exc).__name__,
            }
            snapshot.save(update_fields=['status', 'import_metadata', 'updated_at'])
            raise

        self.stdout.write(json.dumps({
            'snapshot_id': snapshot.pk,
            'source_version': source_version,
            'generated_on': version_date,
            'checksum_sha256': checksum,
            'file_size_bytes': path.stat().st_size,
            **stats,
            'ai_calls': 0,
        }, ensure_ascii=False))

    @staticmethod
    def _open(path):
        if path.suffix.casefold() == '.gz':
            return gzip.open(path, 'rb')
        return path.open('rb')

    def _read_version_date(self, path):
        with self._open(path) as stream:
            header = stream.read(512_000).decode('utf-8', errors='replace')
        match = VERSION_RE.search(header)
        if not match:
            raise CommandError(
                'Could not find "JMdict created: YYYY-MM-DD" in the snapshot header.'
            )
        return match.group(1)

    @staticmethod
    def _checksum(path):
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        return digest.hexdigest()

    def _iter_entries(self, path):
        with self._open(path) as stream:
            context = etree.iterparse(
                stream,
                events=('end',),
                tag='entry',
                load_dtd=True,
                resolve_entities=False,
                huge_tree=True,
            )
            for _, element in context:
                entry_id = int(element.findtext('ent_seq'))
                senses = element.findall('sense')
                part_of_speech = sorted({
                    value
                    for sense in senses
                    for value in _values(sense, 'pos')
                })
                misc_labels = {
                    value
                    for sense in senses
                    for value in _values(sense, 'misc')
                }
                dialect_labels = {
                    value
                    for sense in senses
                    for value in _values(sense, 'dial')
                }
                usage_labels = sorted(misc_labels | dialect_labels)

                written_forms_by_key = {}
                entry_priorities = set()
                for written in element.findall('k_ele'):
                    text = str(written.findtext('keb') or '').strip()
                    priorities = _values(written, 'ke_pri')
                    entry_priorities.update(priorities)
                    if text:
                        normalized = normalize_written(text)
                        written_forms_by_key.setdefault(normalized, {
                            'written_form': text,
                            'normalized_written_form': normalized,
                            'commonness_priority': priorities,
                            'usage_labels': _values(written, 'ke_inf'),
                        })
                written_forms = list(written_forms_by_key.values())

                readings_by_key = {}
                entry_is_name = _all_senses_have(senses, NAME_LABELS)
                entry_is_archaic = _all_senses_have(senses, ARCHAIC_LABELS)
                entry_is_obsolete = _all_senses_have(senses, OBSOLETE_LABELS)
                entry_is_rare = _all_senses_have(senses, RARE_LABELS)
                entry_is_dialect = _all_senses_have_dialect(senses)
                for reading in element.findall('r_ele'):
                    text = str(reading.findtext('reb') or '').strip()
                    priorities = _values(reading, 're_pri')
                    entry_priorities.update(priorities)
                    no_kanji = reading.find('re_nokanji') is not None
                    eligible = (
                        bool(written_forms)
                        and not no_kanji
                        and is_valid_hiragana_reading(text)
                        and not entry_is_name
                        and not entry_is_archaic
                        and not entry_is_obsolete
                        and not entry_is_rare
                        and not entry_is_dialect
                    )
                    normalized = normalize_reading(text)
                    readings_by_key.setdefault(normalized, {
                        'reading': text,
                        'normalized_reading': normalized,
                        'reading_restrictions': _values(reading, 're_restr'),
                        'no_kanji_reading': no_kanji,
                        'commonness_priority': priorities,
                        'usage_labels': _values(reading, 're_inf'),
                        'mora_count': mora_count(text),
                        'is_hiragana': is_valid_hiragana_reading(text),
                        'is_eligible_distractor': eligible,
                        'priority_score': priority_score(priorities),
                    })
                readings = list(readings_by_key.values())
                parsed_senses = []
                for sense_index, sense in enumerate(senses):
                    parsed_senses.append({
                        'sense_index': sense_index,
                        'glosses': _values(sense, 'gloss'),
                        'part_of_speech': _values(sense, 'pos'),
                        'usage_labels': sorted(
                            set(_values(sense, 'misc')) | set(_values(sense, 'dial'))
                        ),
                        'restricted_written_forms': _values(sense, 'stagk'),
                        'restricted_readings': _values(sense, 'stagr'),
                    })

                yield {
                    'entry_id': entry_id,
                    'part_of_speech': part_of_speech,
                    'commonness_priority': sorted(entry_priorities),
                    'usage_labels': usage_labels,
                    'is_name_only': entry_is_name,
                    'is_archaic': entry_is_archaic,
                    'is_obsolete': entry_is_obsolete,
                    'is_rare': entry_is_rare,
                    'is_dialect': entry_is_dialect,
                    'priority_score': priority_score(entry_priorities),
                    'written_forms': written_forms,
                    'readings': readings,
                    'senses': parsed_senses,
                }
                element.clear()
                while element.getprevious() is not None:
                    del element.getparent()[0]

    @staticmethod
    def _store_batch(snapshot, batch, stats):
        with transaction.atomic():
            LexiconEntry.objects.bulk_create([
                LexiconEntry(
                    snapshot=snapshot,
                    entry_id=item['entry_id'],
                    part_of_speech=item['part_of_speech'],
                    commonness_priority=item['commonness_priority'],
                    usage_labels=item['usage_labels'],
                    is_name_only=item['is_name_only'],
                    is_archaic=item['is_archaic'],
                    is_obsolete=item['is_obsolete'],
                    is_rare=item['is_rare'],
                    is_dialect=item['is_dialect'],
                    priority_score=item['priority_score'],
                )
                for item in batch
            ])
            entries_by_sequence = {
                entry.entry_id: entry
                for entry in LexiconEntry.objects.filter(
                    snapshot=snapshot,
                    entry_id__in=[item['entry_id'] for item in batch],
                )
            }
            written_rows = []
            reading_rows = []
            sense_rows = []
            for item in batch:
                entry = entries_by_sequence[item['entry_id']]
                written_rows.extend(
                    LexiconWrittenForm(entry=entry, **written)
                    for written in item['written_forms']
                )
                reading_rows.extend(
                    LexiconReading(entry=entry, **reading)
                    for reading in item['readings']
                )
                sense_rows.extend(
                    LexiconSense(entry=entry, **sense)
                    for sense in item['senses']
                )
            LexiconWrittenForm.objects.bulk_create(written_rows)
            LexiconReading.objects.bulk_create(reading_rows)
            LexiconSense.objects.bulk_create(sense_rows)
        stats['entries'] += len(batch)
        stats['written_forms'] += len(written_rows)
        stats['readings'] += len(reading_rows)
        stats['senses'] += len(sense_rows)
        stats['eligible_readings'] += sum(
            1 for row in reading_rows if row.is_eligible_distractor
        )

    def _backfill_missing_senses(self, snapshot, path, *, batch_size):
        """Upgrade an already imported immutable snapshot without reimporting it."""
        if LexiconSense.objects.filter(entry__snapshot=snapshot).exists():
            return {
                'senses': LexiconSense.objects.filter(entry__snapshot=snapshot).count(),
                'sense_backfill': False,
            }

        created = 0
        batch = []
        for parsed in self._iter_entries(path):
            batch.append(parsed)
            if len(batch) >= batch_size:
                created += self._store_sense_batch(snapshot, batch)
                batch = []
        if batch:
            created += self._store_sense_batch(snapshot, batch)
        metadata = dict(snapshot.import_metadata or {})
        metadata['senses'] = created
        metadata['schema_version'] = 2
        snapshot.import_metadata = metadata
        snapshot.save(update_fields=['import_metadata', 'updated_at'])
        return {'senses': created, 'sense_backfill': True}

    @staticmethod
    def _store_sense_batch(snapshot, batch):
        entries_by_sequence = {
            entry.entry_id: entry
            for entry in LexiconEntry.objects.filter(
                snapshot=snapshot,
                entry_id__in=[item['entry_id'] for item in batch],
            )
        }
        rows = [
            LexiconSense(entry=entries_by_sequence[item['entry_id']], **sense)
            for item in batch
            if item['entry_id'] in entries_by_sequence
            for sense in item['senses']
        ]
        LexiconSense.objects.bulk_create(rows, ignore_conflicts=True)
        return len(rows)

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
        if (is_remote or is_production) and not options['confirm_production']:
            raise CommandError(
                'Refusing to import JMdict into a production/remote database '
                'without --confirm-production.'
            )
