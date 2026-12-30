"""Exact-card snapshot and bounded restore support for OneToOne canary results."""

import json

from django.core import serializers
from django.db import transaction

from api.models import (
    Card,
    HiraganaKanjiDistractorCandidate,
    HiraganaKanjiDistractorSet,
    ReadingDistractorAssignment,
    ReadingDistractorSet,
)
from api.services.vnext_execution import HIRAGANA_TO_KANJI, KANJI_TO_HIRAGANA


SNAPSHOT_SCHEMA_VERSION = 1


def _serialize(queryset):
    return json.loads(serializers.serialize('json', queryset))


def snapshot_canary_results(allowed_targets):
    targets = frozenset(
        (int(card_id), str(pipeline))
        for card_id, pipeline in allowed_targets
    )
    rows = []
    for card_id, pipeline in sorted(targets):
        if pipeline == KANJI_TO_HIRAGANA:
            parents = ReadingDistractorSet.objects.filter(card_id=card_id)
            parent_ids = list(parents.values_list('pk', flat=True))
            children = ReadingDistractorAssignment.objects.filter(
                distractor_set_id__in=parent_ids,
            ).order_by('pk')
        elif pipeline == HIRAGANA_TO_KANJI:
            parents = HiraganaKanjiDistractorSet.objects.filter(card_id=card_id)
            parent_ids = list(parents.values_list('pk', flat=True))
            children = HiraganaKanjiDistractorCandidate.objects.filter(
                distractor_set_id__in=parent_ids,
            ).order_by('pk')
        else:
            raise ValueError(f'Unsupported rollback pipeline: {pipeline}')
        rows.append({
            'card_id': card_id,
            'pipeline': pipeline,
            'parent': _serialize(parents.order_by('pk')),
            'children': _serialize(children),
        })
    return {
        'schema_version': SNAPSHOT_SCHEMA_VERSION,
        'targets': rows,
    }


def validate_rollback_snapshot(snapshot, expected_targets):
    if not isinstance(snapshot, dict) or snapshot.get('schema_version') != SNAPSHOT_SCHEMA_VERSION:
        return False
    rows = snapshot.get('targets')
    if not isinstance(rows, list):
        return False
    actual = {
        (row.get('card_id'), row.get('pipeline'))
        for row in rows
        if isinstance(row, dict)
    }
    expected = {
        (int(card_id), str(pipeline))
        for card_id, pipeline in expected_targets
    }
    return actual == expected and len(actual) == len(rows)


def restore_canary_results(snapshot, expected_targets, *, allow_write=False):
    """Restore only the exact authorized targets; default is fail-closed."""
    if not allow_write:
        raise PermissionError('Rollback writes require explicit authorization.')
    if not validate_rollback_snapshot(snapshot, expected_targets):
        raise ValueError('Rollback snapshot target set does not match authorization.')
    rows = snapshot['targets']
    card_ids = sorted({row['card_id'] for row in rows})
    with transaction.atomic():
        locked_ids = set(
            Card.objects.select_for_update().filter(pk__in=card_ids)
            .values_list('pk', flat=True)
        )
        if locked_ids != set(card_ids):
            raise ValueError('Rollback target Card set changed after snapshot.')
        for row in rows:
            card_id = row['card_id']
            if row['pipeline'] == KANJI_TO_HIRAGANA:
                ReadingDistractorSet.objects.filter(card_id=card_id).delete()
            else:
                HiraganaKanjiDistractorSet.objects.filter(card_id=card_id).delete()
            serialized = json.dumps([*row['parent'], *row['children']])
            for deserialized in serializers.deserialize('json', serialized):
                deserialized.save()
    return len(rows)
