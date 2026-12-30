"""Admin proposals, deterministic validation, and atomic publication to native pools."""
import hashlib
import json
from functools import wraps
from types import SimpleNamespace

from django.db import transaction
from django.utils import timezone

from api.models import (
    Card, HiraganaKanjiDistractorCandidate, HiraganaKanjiDistractorSet,
    KanjiDistractorReview, KanjiDistractorReviewEvent, LexiconWrittenForm,
    ReadingDistractorAssignment, ReadingDistractorSet,
)
from api.services import hiragana_kanji_distractors as hk
from api.services import reading_distractors as kh
from api.services.lexicon import active_jmdict_snapshot, normalize_reading, normalize_written
from api.services.vnext_execution import resolve_required_version

PIPELINES = ('kanji_to_hiragana', 'hiragana_to_kanji')
_SNAPSHOT_UNSET = object()


def manual_errors(card, pipeline, values, accepted=()):
    """Require three filled slots; content diagnostics never block an admin."""
    normalize = normalize_reading if pipeline == PIPELINES[0] else normalize_written
    keys = [normalize(value) for value in values]
    if len(keys) != 3 or any(not key for key in keys):
        return ['Cần nhập đủ 3 đáp án nhiễu.']
    return []


def approved_manual_values(card, pipeline):
    """Return a current editorial override; drafts cannot grant this authority."""
    cached = getattr(card, '_approved_manual_overrides', None)
    if cached is not None:
        candidates, approved_version = cached.get(pipeline, ([], ''))
    else:
        reviews = getattr(card, 'distractor_reviews', None)
        if reviews is None:
            return []
        review = next((item for item in reviews.all() if item.pipeline == pipeline), None)
        candidates = review.approved_candidates if review else []
        approved_version = review.approved_version if review else ''
    if (candidates
            and approved_version == content_version(card, pipeline)
            and not manual_errors(card, pipeline, candidates)):
        return list(candidates)
    return []


def content_version(card, pipeline, *, snapshot=_SNAPSHOT_UNSET):
    if snapshot is _SNAPSHOT_UNSET:
        snapshot = active_jmdict_snapshot()
    values = [card.front_content, card.front_reading, card.back_content, card.deck_id,
              card.deck.front_lang, card.deck.level, getattr(snapshot, 'pk', None),
              getattr(snapshot, 'source_version', ''), resolve_required_version(card, pipeline),
              kh.reading_pool_fingerprint(card, snapshot), hk.prompt_fingerprint(card, snapshot)]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False, default=str).encode()).hexdigest()


def validate_candidates(card, pipeline, values):
    """Resolve fresh dictionary evidence, never trust evidence supplied by the client."""
    snapshot = active_jmdict_snapshot()
    errors, specs, item_results = [], [], []
    target = None
    accepted = []
    if pipeline == PIPELINES[0]:
        resolution = kh.resolve_card_reading_target(
            card, snapshot=snapshot, validation_version=resolve_required_version(card, pipeline))
        source_error = resolution.error
        accepted = list(resolution.valid_readings)
    else:
        target, source_error = hk.resolve_target(card, snapshot=snapshot)
        accepted = target.accepted_orthographies if target else []
    if source_error:
        errors.append('source: ' + source_error)
    if len(values) != 3:
        errors.append('Cần chọn đúng 3 đáp án nhiễu.')
    seen, lexemes = set(map(normalize_reading if pipeline == PIPELINES[0] else normalize_written, accepted)), set()
    for value in values:
        reason, spec = '', None
        if pipeline == PIPELINES[0]:
            key, reason, _ = kh.validate_reading_distractor_diagnostic(
                value, correct_reading=card.front_reading, seen=seen)
            if key:
                reason = ''
            evidence = kh._lexical_rule_evidence({key}).get(key) if key else None
            if key and not evidence:
                reason = 'not_in_jmdict'
            if evidence:
                reading, written = evidence
                spec = dict(text=value, source='jmdict', evidence=reading,
                            evidence_entry_id=reading.entry.entry_id, evidence_written_form=written,
                            source_dictionary=snapshot.source_dictionary,
                            source_dictionary_version=snapshot.source_version)
            if key:
                seen.add(key)
        elif target:
            key = normalize_written(value)
            reason = 'candidate_not_verified_or_safe'
            rows = LexiconWrittenForm.objects.filter(
                entry__snapshot=snapshot, normalized_written_form=key
            ).select_related('entry').prefetch_related('entry__readings', 'entry__senses')
            for written in rows:
                readings, reason = hk._validate_candidate(target, written, seen=seen)
                if readings is None:
                    continue
                if written.entry_id in lexemes:
                    reason = 'duplicate_canonical_lexeme'
                    continue
                score, group, features = hk._rank_candidate(
                    target, written, readings, same_deck=False, deck_level=card.deck.level,
                    ranker_version=resolve_required_version(card, pipeline).split(':')[0])
                if not hk._annotate_target_relative_quality(features):
                    reason = 'target_relative_quality_too_low'
                    continue
                spec = dict(written=written, score=score, group=group, features=features)
                lexemes.add(written.entry_id)
                reason = ''
                break
            seen.add(key)
        else:
            reason = 'source_invalid'
        item_results.append({'text': value, 'error': reason or '', 'valid': spec is not None and not reason})
        if spec is not None and not reason:
            specs.append(spec)
    normalize = normalize_reading if pipeline == PIPELINES[0] else normalize_written
    keys = [normalize(value) for value in values if normalize(value)]
    correct = card.front_reading if pipeline == PIPELINES[0] else card.front_content
    if len(set(keys)) != len(keys):
        errors.append('Cảnh báo: Các đáp án nhiễu bị trùng nhau.')
    if set(keys) & {normalize(value) for value in [correct, *accepted]}:
        errors.append('Cảnh báo: Đáp án nhiễu trùng với một đáp án đúng được nhận diện.')
    result = dict(valid=not errors and len(specs) == 3, errors=errors, items=item_results,
                  accepted_answers=accepted, source_error=source_error or '')
    return result, specs, target


def publish(card, review, specs, target, *, provenance='admin_approved'):
    """Caller holds the Card lock. Native lesson readers retain all their checks."""
    version = resolve_required_version(card, review.pipeline)
    snapshot = active_jmdict_snapshot()
    if review.pipeline == PIPELINES[0]:
        resolution = kh.resolve_card_reading_target(card, snapshot=snapshot, validation_version=version)
        prepared, _ = ReadingDistractorSet.objects.update_or_create(card=card, defaults=dict(
            correct_lexicon_reading=min(resolution.correct_matches,
                                       key=lambda x: (x.reading.priority_score, x.reading.id)).reading,
            correct_answer_fingerprint=kh.reading_pool_fingerprint(card, snapshot, validation_version=version),
            valid_readings=list(resolution.valid_readings), source_dictionary_version=snapshot.source_version,
            validation_version=version, status='completed', last_error='', completed_at=timezone.now()))
        prepared.assignments.all().delete()
        ReadingDistractorAssignment.objects.bulk_create([
            ReadingDistractorAssignment(
                distractor_set=prepared, source_flashcard=card, position=i, source='jmdict',
                evidence_lexicon_reading=spec['evidence'], distractor_reading=spec['text'],
                normalized_reading=normalize_reading(spec['text']),
                normalized_reading_hash=kh.normalized_reading_hash(spec['text']),
                evidence_lexicon_entry_id=spec['evidence_entry_id'],
                evidence_written_form=spec['evidence_written_form'],
                source_dictionary=spec['source_dictionary'], source_dictionary_version=snapshot.source_version,
                validation_status='accepted', validation_rule_version=version, validation_version=version,
                source_fingerprint=kh.reading_fingerprint(spec['text']),
                transformation_signature=provenance) for i, spec in enumerate(specs)])
    else:
        ranker_version, version = version.split(':')
        prepared, _ = HiraganaKanjiDistractorSet.objects.update_or_create(card=card, defaults=dict(
            target_entry=target.entry, target_reading=target.reading, target_sense=target.sense,
            prompt_fingerprint=hk.prompt_fingerprint(card, snapshot, validation_version=version, ranker_version=ranker_version),
            ambiguity_mode=target.ambiguity_mode, accepted_orthographies=target.accepted_orthographies,
            hint_snapshot=target.hint, context_snapshot=target.context,
            source_dictionary_version=snapshot.source_version, validation_version=version,
            status='completed', last_error='', completed_at=timezone.now()))
        prepared.candidates.all().delete()
        HiraganaKanjiDistractorCandidate.objects.bulk_create([
            HiraganaKanjiDistractorCandidate(
                distractor_set=prepared, source_type='jmdict', lexicon_written_form=spec['written'],
                display_text=spec['written'].written_form,
                normalized_text=spec['written'].normalized_written_form,
                normalized_text_hash=hk.normalized_written_hash(spec['written'].written_form),
                candidate_group=spec['group'], rank_score=spec['score'],
                rank_features={**spec['features'], provenance: True},
                validation_status='accepted', validation_version=version) for spec in specs])


@transaction.atomic
def reuse_saved_pool(card_id, pipeline):
    """Revalidate a saved triple on an explicit admin scan, without generation.

    Deck invalidation keeps the text but marks rows stale. Never treat stale
    text as approved: require fresh dictionary evidence before publishing it.
    Editorial drafts and approvals are left intact.
    """
    card = Card.objects.select_for_update().select_related('deck').get(pk=card_id)
    if approved_manual_values(card, pipeline):
        return False
    reverse = pipeline == PIPELINES[1]
    model = HiraganaKanjiDistractorSet if reverse else ReadingDistractorSet
    prepared = model.objects.filter(card=card).first()
    if prepared is None:
        return False
    rows = (prepared.candidates if reverse else prepared.assignments).filter(
        validation_status__in=['accepted', 'stale'])
    values = list(rows.order_by('id' if reverse else 'position').values_list(
        'display_text' if reverse else 'distractor_reading', flat=True))
    if len(values) < 3 or (not reverse and len(values) != 3):
        return False
    from api.services.distractor_pool_audit import _reading_violations, _reverse_violations
    violations = (_reverse_violations if reverse else _reading_violations)(
        card, prepared, active_jmdict_snapshot())
    if prepared.status == 'completed' and not prepared.last_error and not violations:
        return False
    version = content_version(card, pipeline)
    if reverse and len(values) > 3:
        diagnostics, _, _ = validate_candidates(card, pipeline, values)
        values = [item['text'] for item in diagnostics['items'] if item['valid']][:3]
    validation, specs, target = validate_candidates(card, pipeline, values)
    if not validation['valid']:
        return False
    publish(card, SimpleNamespace(pipeline=pipeline), specs, target,
            provenance='saved_pool_revalidated')
    if content_version(card, pipeline) != version:
        raise ValueError('Dictionary or validation rules changed during pool recovery.')
    return True


def event(review, actor, action, *, snapshot_extra=None):
    KanjiDistractorReviewEvent.objects.create(
        review=review, actor=actor, action=action, revision=review.revision,
        snapshot=dict(candidates=review.candidates, validation=review.validation,
                      content_version=review.content_version, source=review.source,
                      status=review.status, approved_candidates=review.approved_candidates,
                      ai_status=review.ai_status, ai_candidates=review.ai_candidates,
                      provider=review.ai_provider, model=review.ai_model, error=review.ai_error,
                      **(snapshot_extra or {})))


def preserve_approved(pipeline):
    """Serialize precompute with approval and rebuild from the editorial snapshot."""
    def decorate(function):
        @wraps(function)
        def wrapped(card_or_id, *args, **kwargs):
            if kwargs.get('dry_run'):
                return function(card_or_id, *args, **kwargs)
            with transaction.atomic():
                card = Card.objects.select_for_update().select_related('deck').get(
                    pk=getattr(card_or_id, 'pk', card_or_id))
                review = KanjiDistractorReview.objects.filter(card=card, pipeline=pipeline).first()
                if review and review.approved_candidates and review.approved_version == content_version(card, pipeline):
                    validation, specs, target = validate_candidates(card, pipeline, review.approved_candidates)
                    required_version = resolve_required_version(card, pipeline)
                    requested_version = str(kwargs.get('validation_version') or required_version.split(':')[-1])
                    if pipeline == PIPELINES[1]:
                        requested_version = f"{kwargs.get('ranker_version') or required_version.split(':')[0]}:{requested_version}"
                    if not validation['valid'] and not manual_errors(card, pipeline, review.approved_candidates):
                        result_class = kh.PrecomputeResult if pipeline == PIPELINES[0] else hk.PrecomputeResult
                        return result_class(card_id=card.pk, ready=requested_version == required_version,
                                            status='completed' if requested_version == required_version else 'failed',
                                            error='' if requested_version == required_version else 'admin_approved_version_mismatch',
                                            source_counts={'admin_approved': 3})
                    if validation['valid'] and requested_version != required_version:
                        result_class = kh.PrecomputeResult if pipeline == PIPELINES[0] else hk.PrecomputeResult
                        return result_class(card_id=card.pk, ready=False, status='failed', error='admin_approved_version_mismatch')
                    if validation['valid'] and requested_version == resolve_required_version(card, pipeline):
                        from api.services.distractor_pool_audit import _reading_violations, _reverse_violations
                        reverse = pipeline == PIPELINES[1]
                        pool = (HiraganaKanjiDistractorSet if reverse else ReadingDistractorSet).objects.filter(card=card).first()
                        actual = [] if pool is None else list((pool.candidates if reverse else pool.assignments).values_list(
                            'display_text' if reverse else 'distractor_reading', flat=True))
                        violations = (_reverse_violations if reverse else _reading_violations)(card, pool, active_jmdict_snapshot())
                        if violations or sorted(actual) != sorted(review.approved_candidates) or getattr(pool, 'status', '') != 'completed':
                            publish(card, review, specs, target)
                        result_class = kh.PrecomputeResult if pipeline == PIPELINES[0] else hk.PrecomputeResult
                        return result_class(card_id=card.pk, ready=True, status='completed',
                                            source_counts={'admin_approved': 3})
                return function(card, *args, **kwargs)
        return wrapped
    return decorate
