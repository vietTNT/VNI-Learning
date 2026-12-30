"""Background Xkiro distractor generation for newly created or edited cards."""
import hashlib
import logging
from datetime import timedelta

from django.conf import settings
from django.db import connections, transaction
from django.db.models import Q
from django.utils import timezone

from api.ai.service import get_provider
from api.models import (
    Card,
    Deck,
    DeckDistractorRebuildJob,
    DistractorCache,
    DistractorGenerationJob,
    HiraganaKanjiDistractorCandidate,
    HiraganaKanjiDistractorSet,
    LearnSession,
    ReadingDistractorSet,
    TestSession,
)
from api.services.reading_distractors import (
    READING_VALIDATION_VERSION,
    PrecomputeResult as ReadingPrecomputeResult,
    cleanup_ineligible_reading_precompute,
    get_prepared_reading_choices,
    is_japanese_deck,
    precompute_card as precompute_reading_distractors,
    reading_pool_fingerprint,
)
from api.services.hiragana_kanji_distractors import (
    ALGORITHM_VERSION as HIRAGANA_KANJI_ALGORITHM_VERSION,
    INSUFFICIENT_DISTINCT_LEXEMES_ERROR,
    VALIDATION_VERSION as HIRAGANA_KANJI_VALIDATION_VERSION,
    PrecomputeResult as ReversePrecomputeResult,
    precompute_card as precompute_hiragana_kanji_distractors,
    prompt_fingerprint as hiragana_kanji_prompt_fingerprint,
)
from api.services.lexicon import active_jmdict_snapshot, is_kanji_reading_eligible
from api.services.hiragana_rules import HIRAGANA_RULE_VERSION
from api.services.learn import normalize_answer
from api.services.test_mode import (
    _fingerprint,
    _question_sides,
    _target_language,
    _valid_distractor,
    generate_provider_distractors,
)
from api.services.vnext_execution import (
    DEFAULT_PRODUCTION_VERSIONS,
    HIRAGANA_TO_KANJI,
    KANJI_TO_HIRAGANA,
    ranker_version_for,
    resolve_required_version,
    validation_version_for,
)


logger = logging.getLogger('api.ai')


class RecoveryReasonCode:
    """Operational recovery reasons stored in the existing free-form column."""

    LEGACY_VERSION_SUPERSEDED = 'LEGACY_VERSION_SUPERSEDED'
    CURRENT_RESULT_ALREADY_DETERMINATE = 'CURRENT_RESULT_ALREADY_DETERMINATE'
    CARD_NOT_FOUND = 'CARD_NOT_FOUND'
    CARD_NOT_ELIGIBLE = 'CARD_NOT_ELIGIBLE'
    CURRENT_VERSION_JOB_EXISTS = 'CURRENT_VERSION_JOB_EXISTS'
    UNSUPPORTED_PIPELINE = 'UNSUPPORTED_PIPELINE'


LEGITIMATE_FALLBACK_ERRORS = frozenset({
    'ambiguous_multiple_valid_readings',
    'ambiguous_unusable',
    'ineligible_target',
    'insufficient_runtime_distractors',
    INSUFFICIENT_DISTINCT_LEXEMES_ERROR,
    'insufficient_structural_pool',
    'insufficient_verified_distractors',
    'not_eligible',
    'skipped_no_kanji',
    'source_reading_not_in_jmdict',
    'target_orthography_not_accepted',
    'unverified_or_multiple_target_lexemes',
})


def _reset_database_connections():
    """Discard connections that may have expired while waiting for remote AI."""
    connections.close_all()


def card_fingerprint(card, *, pipeline='', algorithm_version=''):
    snapshot = active_jmdict_snapshot()
    payload = '\x1f'.join((
        str(card.deck_id), card.front_content, card.back_content, card.front_reading,
        card.deck.front_lang, card.deck.back_lang, card.deck.level,
        str(getattr(snapshot, 'source_version', '') or ''), HIRAGANA_RULE_VERSION,
        pipeline, algorithm_version,
    ))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _remote_precompute_enabled():
    return bool(getattr(settings, 'DISTRACTOR_PRECOMPUTE_ENABLED', True)) and any(
        getattr(settings, key, '')
        for key in ('XKIRO_API_KEY', 'NVIDIA_API_KEY', 'HUGGINGFACE_API_KEY')
    )


def _lexicon_precompute_enabled():
    return bool(getattr(settings, 'DISTRACTOR_LEXICON_PRECOMPUTE_ENABLED', True))


def _card_jobs_enabled():
    return _lexicon_precompute_enabled() or _remote_precompute_enabled()


def _current_algorithm_version(pipeline, *, card=None, execution_context=None):
    """Resolve the authorized version, not the latest implemented version."""
    if card is None:
        return DEFAULT_PRODUCTION_VERSIONS.get(pipeline)
    return resolve_required_version(card, pipeline, execution_context)


def _current_determinate_result(
    card,
    pipeline,
    *,
    algorithm_version=None,
    execution_context=None,
):
    """Return a validated current ready/fallback result, or ``None`` if stale."""
    algorithm_version = algorithm_version or _current_algorithm_version(
        pipeline,
        card=card,
        execution_context=execution_context,
    )
    validation_version = validation_version_for(pipeline, algorithm_version)
    if pipeline == DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA:
        snapshot = active_jmdict_snapshot()
        prepared = ReadingDistractorSet.objects.filter(
            card_id=card.pk,
            correct_answer_fingerprint=reading_pool_fingerprint(
                card,
                snapshot,
                validation_version=validation_version,
            ),
            validation_version=validation_version,
        ).first()
        if prepared is None:
            return None
        if (
            prepared.status == ReadingDistractorSet.Status.COMPLETED
            and len(get_prepared_reading_choices(
                card,
                increment_usage=False,
                validation_version=validation_version,
            )) == 3
        ):
            return ReadingPrecomputeResult(
                card_id=card.pk,
                ready=True,
                status=prepared.status,
                valid_readings=tuple(prepared.valid_readings or ()),
            )
        if prepared.last_error in LEGITIMATE_FALLBACK_ERRORS and prepared.status in {
            ReadingDistractorSet.Status.QUEUED,
            ReadingDistractorSet.Status.PAUSED,
        }:
            return ReadingPrecomputeResult(
                card_id=card.pk,
                ready=False,
                status=prepared.status,
                error=prepared.last_error,
                valid_readings=tuple(prepared.valid_readings or ()),
            )
        return None

    if pipeline == DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI:
        snapshot = active_jmdict_snapshot()
        ranker_version = ranker_version_for(pipeline, algorithm_version)
        prepared = HiraganaKanjiDistractorSet.objects.filter(
            card_id=card.pk,
            prompt_fingerprint=hiragana_kanji_prompt_fingerprint(
                card,
                snapshot,
                validation_version=validation_version,
                ranker_version=ranker_version,
            ),
            validation_version=validation_version,
        ).first()
        if prepared is None:
            return None
        accepted_candidates = prepared.candidates.filter(
            validation_status=(
                HiraganaKanjiDistractorCandidate.ValidationStatus.ACCEPTED
            ),
            validation_version=validation_version,
            lexicon_written_form__isnull=False,
        )
        accepted_count = accepted_candidates.count()
        distinct_lexeme_count = accepted_candidates.values(
            'lexicon_written_form__entry_id',
        ).distinct().count()
        if (
            prepared.status == HiraganaKanjiDistractorSet.Status.COMPLETED
            and distinct_lexeme_count >= 3
        ):
            return ReversePrecomputeResult(
                card_id=card.pk,
                ready=True,
                status=prepared.status,
                ambiguity_mode=prepared.ambiguity_mode,
                candidate_count=accepted_count,
            )
        if (
            prepared.status == HiraganaKanjiDistractorSet.Status.FAILED
            and prepared.last_error in LEGITIMATE_FALLBACK_ERRORS
        ):
            return ReversePrecomputeResult(
                card_id=card.pk,
                ready=False,
                status=prepared.status,
                ambiguity_mode=prepared.ambiguity_mode,
                candidate_count=accepted_count,
                error=prepared.last_error,
            )
    return None


def _job_specs(card, *, execution_context=None):
    specs = []
    if (
        _lexicon_precompute_enabled()
        and is_japanese_deck(card.deck)
        and is_kanji_reading_eligible(card)
    ):
        specs.extend((
            (
                DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
                _current_algorithm_version(
                    DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA,
                    card=card,
                    execution_context=execution_context,
                ),
            ),
            (
                DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
                _current_algorithm_version(
                    DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI,
                    card=card,
                    execution_context=execution_context,
                ),
            ),
        ))
    if _remote_precompute_enabled():
        specs.append((
            DistractorGenerationJob.Pipeline.REMOTE_PRECOMPUTE,
            _current_algorithm_version(
                DistractorGenerationJob.Pipeline.REMOTE_PRECOMPUTE,
                card=card,
                execution_context=execution_context,
            ),
        ))
    return tuple(specs)


def _card_is_eligible_for_pipeline(card, pipeline, *, execution_context=None):
    return any(
        candidate_pipeline == pipeline
        for candidate_pipeline, _ in _job_specs(
            card,
            execution_context=execution_context,
        )
    )


def _reset_card_job(job, fingerprint):
    job.fingerprint = fingerprint
    job.status = DistractorGenerationJob.Status.QUEUED
    job.attempt_count = 0
    job.requeue_requested = False
    job.reason_code = ''
    job.error_message = ''
    job.started_at = None
    job.completed_at = None


def _enqueue_card_pipeline(card, *, pipeline, algorithm_version):
    fingerprint = card_fingerprint(
        card,
        pipeline=pipeline,
        algorithm_version=algorithm_version,
    )
    with transaction.atomic():
        job, created = (
            DistractorGenerationJob.objects.select_for_update()
            .get_or_create(
                card=card,
                pipeline=pipeline,
                algorithm_version=algorithm_version,
                defaults={
                    'fingerprint': fingerprint,
                    'status': DistractorGenerationJob.Status.QUEUED,
                },
            )
        )
        if created:
            return job
        if job.status == DistractorGenerationJob.Status.RUNNING:
            if job.fingerprint != fingerprint and not job.requeue_requested:
                job.requeue_requested = True
                job.save(update_fields=['requeue_requested', 'updated_at'])
            return job
        if (
            job.fingerprint == fingerprint
            and job.status == DistractorGenerationJob.Status.SUCCEEDED
        ):
            return job
        # Determinate current results remain terminal until a versioned input
        # changes. Legacy paused/failed semantic states also stay bounded; the
        # explicit audit repair path only resumes infrastructure failures.
        if (
            job.fingerprint == fingerprint
            and job.status in {
                DistractorGenerationJob.Status.PAUSED,
                DistractorGenerationJob.Status.FAILED,
            }
            and job.reason_code not in {
                DistractorGenerationJob.ReasonCode.RETRY_BACKOFF,
                DistractorGenerationJob.ReasonCode.DEPENDENCY_UNAVAILABLE,
                DistractorGenerationJob.ReasonCode.DICTIONARY_VERSION_MISMATCH,
                DistractorGenerationJob.ReasonCode.UNEXPECTED_ERROR,
            }
        ):
            return job
        if job.fingerprint != fingerprint or job.status != DistractorGenerationJob.Status.QUEUED:
            _reset_card_job(job, fingerprint)
            job.save(
                update_fields=[
                    'fingerprint', 'status', 'attempt_count', 'requeue_requested',
                    'reason_code', 'error_message', 'started_at', 'completed_at',
                    'updated_at',
                ]
            )
        return job


def enqueue_card_distractor_generation(card, *, execution_context=None):
    """Queue one latest-version job for each eligible distractor pipeline."""
    if not _card_jobs_enabled():
        return None
    if not hasattr(card, 'deck'):
        card = Card.objects.select_related('deck').get(pk=card.pk)
    specs = _job_specs(card, execution_context=execution_context)
    if not specs:
        return None
    jobs = [
        _enqueue_card_pipeline(
            card,
            pipeline=pipeline,
            algorithm_version=algorithm_version,
        )
        for pipeline, algorithm_version in specs
    ]
    # Preserve the legacy return contract for callers that only use it as an
    # enqueue acknowledgement; queue rows themselves are now directional.
    return jobs[0] if jobs else None


def enqueue_deck_distractor_generation(deck_id):
    """Bulk-enqueue only cards whose version is new or absent."""
    if not deck_id or not _card_jobs_enabled():
        return 0
    deck_cards = list(
        Card.objects.select_related('deck').filter(deck_id=deck_id)
    )
    if _lexicon_precompute_enabled():
        cleanup_ineligible_reading_precompute(
            card.pk for card in deck_cards
            if not is_kanji_reading_eligible(card)
        )
    jobs_before = DistractorGenerationJob.objects.filter(
        card_id__in=[card.pk for card in deck_cards],
    ).count()
    for card in deck_cards:
        enqueue_card_distractor_generation(card)
    jobs_after = DistractorGenerationJob.objects.filter(
        card_id__in=[card.pk for card in deck_cards],
    ).count()
    return jobs_after - jobs_before


def enqueue_deck_distractor_rebuild(deck_id):
    """Coalesce many writes to a deck into one durable, post-commit job."""
    if not deck_id or not _card_jobs_enabled():
        return None
    deck = Deck.objects.only('id', 'front_lang').filter(pk=deck_id).first()
    if deck is None or (
        not _remote_precompute_enabled()
        and (not _lexicon_precompute_enabled() or not is_japanese_deck(deck))
    ):
        return None
    with transaction.atomic():
        job, created = (
            DeckDistractorRebuildJob.objects.select_for_update()
            .get_or_create(
                deck_id=deck_id,
                defaults={'status': DeckDistractorRebuildJob.Status.QUEUED},
            )
        )
        if created:
            return job
        if job.status == DeckDistractorRebuildJob.Status.RUNNING:
            if not job.requeue_requested:
                job.requeue_requested = True
                job.save(update_fields=['requeue_requested', 'updated_at'])
            return job
        job.status = DeckDistractorRebuildJob.Status.QUEUED
        job.attempt_count = 0
        job.requeue_requested = False
        job.error_message = ''
        job.started_at = None
        job.completed_at = None
        job.save(
            update_fields=[
                'status', 'attempt_count', 'requeue_requested', 'error_message',
                'started_at', 'completed_at', 'updated_at',
            ]
        )
        return job


def enqueue_dictionary_distractor_rebuilds():
    """Queue dependent decks after activation of a new immutable JMdict snapshot.

    This only writes coalesced durable jobs.  It deliberately does not run a
    database-wide precompute synchronously, so workers remain responsible for
    the actual rebuild.
    """
    deck_ids = Deck.objects.filter(cards__isnull=False).values_list('pk', flat=True).distinct()
    queued = 0
    for deck_id in deck_ids.iterator(chunk_size=200):
        if enqueue_deck_distractor_rebuild(deck_id) is not None:
            queued += 1
    return queued


def _job_lease_seconds():
    return max(1, int(getattr(settings, 'DISTRACTOR_JOB_LEASE_SECONDS', 300)))


def _requeue_expired_jobs(model):
    cutoff = timezone.now() - timedelta(seconds=_job_lease_seconds())
    expired = model.objects.filter(
        status=model.Status.RUNNING,
    ).filter(
        Q(started_at__isnull=True) | Q(started_at__lt=cutoff),
    )
    if model is not DistractorGenerationJob:
        return expired.update(
            status=model.Status.QUEUED,
            error_message='lease_expired',
            started_at=None,
            completed_at=None,
            updated_at=timezone.now(),
        )
    return _recover_expired_distractor_jobs(expired, cutoff=cutoff)


def _finish_legacy_recovery(job, *, reason_code, error_message):
    job.status = DistractorGenerationJob.Status.FAILED
    job.reason_code = reason_code
    job.error_message = error_message[:500]
    job.requeue_requested = False
    job.completed_at = timezone.now()
    job.save(
        update_fields=[
            'status', 'reason_code', 'error_message', 'requeue_requested',
            'completed_at', 'updated_at',
        ]
    )


def _reconciliation_report(
    job,
    *,
    current_version,
    action,
    reason_code='',
    current_result_determinate=False,
    replacement='NONE',
    changed=False,
):
    return {
        'job_id': job.pk,
        'card_id': job.card_id,
        'pipeline': job.pipeline,
        'legacy_version': job.algorithm_version,
        'current_version': current_version,
        'status': job.status,
        'action': action,
        'reason_code': reason_code,
        'current_result_determinate': current_result_determinate,
        'replacement': replacement,
        'changed': changed,
    }


def _reconcile_locked_obsolete_job(
    job,
    *,
    current_version,
    context,
    dry_run=False,
    execution_context=None,
):
    """Reconcile one locked legacy row without ever executing its algorithm."""
    if job.status in {
        DistractorGenerationJob.Status.SUCCEEDED,
        DistractorGenerationJob.Status.FAILED,
    }:
        return _reconciliation_report(
            job,
            current_version=current_version,
            action='NOOP_TERMINAL',
            reason_code=job.reason_code,
        )

    if job.algorithm_version == current_version:
        return _reconciliation_report(
            job,
            current_version=current_version,
            action='NOOP_CURRENT_VERSION',
            reason_code=job.reason_code,
        )

    if current_version is None:
        reason_code = RecoveryReasonCode.UNSUPPORTED_PIPELINE
        if not dry_run:
            _finish_legacy_recovery(
                job,
                reason_code=reason_code,
                error_message=f'{context}_legacy_job_has_unsupported_pipeline',
            )
        return _reconciliation_report(
            job,
            current_version=current_version,
            action='TERMINALIZE_LEGACY',
            reason_code=reason_code,
            changed=not dry_run,
        )

    try:
        card = Card.objects.select_related('deck').get(pk=job.card_id)
    except Card.DoesNotExist:
        reason_code = RecoveryReasonCode.CARD_NOT_FOUND
        if not dry_run:
            _finish_legacy_recovery(
                job,
                reason_code=reason_code,
                error_message=f'{context}_legacy_job_card_not_found',
            )
        return _reconciliation_report(
            job,
            current_version=current_version,
            action='TERMINALIZE_LEGACY',
            reason_code=reason_code,
            changed=not dry_run,
        )

    current_result = _current_determinate_result(
        card,
        job.pipeline,
        algorithm_version=current_version,
        execution_context=execution_context,
    )
    if current_result is not None:
        reason_code = RecoveryReasonCode.CURRENT_RESULT_ALREADY_DETERMINATE
        if not dry_run:
            _finish_legacy_recovery(
                job,
                reason_code=reason_code,
                error_message=(
                    f'{context}_legacy_job_superseded_by_current_result;'
                    f'legacy_version={job.algorithm_version};'
                    f'current_version={current_version}'
                ),
            )
        return _reconciliation_report(
            job,
            current_version=current_version,
            action='TERMINALIZE_LEGACY',
            reason_code=reason_code,
            current_result_determinate=True,
            changed=not dry_run,
        )

    current_job = (
        DistractorGenerationJob.objects.select_for_update()
        .filter(
            card_id=job.card_id,
            pipeline=job.pipeline,
            algorithm_version=current_version,
        )
        .first()
    )
    if current_job is not None:
        reason_code = RecoveryReasonCode.CURRENT_VERSION_JOB_EXISTS
        if not dry_run:
            _finish_legacy_recovery(
                job,
                reason_code=reason_code,
                error_message=(
                    f'{context}_legacy_job_superseded;current_job_id={current_job.pk};'
                    f'legacy_version={job.algorithm_version};current_version={current_version}'
                ),
            )
        return _reconciliation_report(
            job,
            current_version=current_version,
            action='TERMINALIZE_LEGACY',
            reason_code=reason_code,
            replacement=f'EXISTING_JOB:{current_job.pk}',
            changed=not dry_run,
        )

    if not _card_is_eligible_for_pipeline(
        card,
        job.pipeline,
        execution_context=execution_context,
    ):
        reason_code = RecoveryReasonCode.CARD_NOT_ELIGIBLE
        if not dry_run:
            _finish_legacy_recovery(
                job,
                reason_code=reason_code,
                error_message=(
                    f'{context}_legacy_job_card_not_eligible;'
                    f'legacy_version={job.algorithm_version};current_version={current_version}'
                ),
            )
        return _reconciliation_report(
            job,
            current_version=current_version,
            action='TERMINALIZE_LEGACY',
            reason_code=reason_code,
            changed=not dry_run,
        )

    reason_code = RecoveryReasonCode.LEGACY_VERSION_SUPERSEDED
    replacement_label = 'CREATE_CURRENT_VERSION'
    if not dry_run:
        replacement = _enqueue_card_pipeline(
            card,
            pipeline=job.pipeline,
            algorithm_version=current_version,
        )
        replacement_label = f'JOB:{replacement.pk}'
        _finish_legacy_recovery(
            job,
            reason_code=reason_code,
            error_message=(
                f'{context}_legacy_job_superseded;replacement_job_id={replacement.pk};'
                f'legacy_version={job.algorithm_version};current_version={current_version}'
            ),
        )
    return _reconciliation_report(
        job,
        current_version=current_version,
        action='TERMINALIZE_AND_CREATE_REPLACEMENT',
        reason_code=reason_code,
        replacement=replacement_label,
        changed=not dry_run,
    )


def _supersede_obsolete_job(
    job,
    *,
    current_version,
    context,
    execution_context=None,
):
    """Terminalize one locked obsolete row and create at most one replacement."""
    return _reconcile_locked_obsolete_job(
        job,
        current_version=current_version,
        context=context,
        execution_context=execution_context,
    )


def reconcile_distractor_job(
    job_id,
    *,
    dry_run=False,
    context='targeted',
    execution_context=None,
):
    """Reconcile exactly one targeted queue row under a database lock."""
    with transaction.atomic():
        job = (
            DistractorGenerationJob.objects.select_for_update()
            .select_related('card__deck')
            .filter(pk=job_id)
            .first()
        )
        if job is None:
            return {
                'job_id': job_id,
                'action': 'NOT_FOUND',
                'changed': False,
            }
        return _reconcile_locked_obsolete_job(
            job,
            current_version=_current_algorithm_version(
                job.pipeline,
                card=job.card,
                execution_context=execution_context,
            ),
            context=context,
            dry_run=dry_run,
            execution_context=execution_context,
        )


def _recover_expired_distractor_jobs(expired, *, cutoff):
    """Recover abandoned jobs without ever requeueing an obsolete version."""
    expired_ids = list(expired.values_list('pk', flat=True))
    recovered = 0
    max_attempts = max(1, int(settings.DISTRACTOR_JOB_MAX_ATTEMPTS))

    for job_id in expired_ids:
        with transaction.atomic():
            job = (
                DistractorGenerationJob.objects.select_for_update()
                .select_related('card__deck')
                .filter(
                    pk=job_id,
                    status=DistractorGenerationJob.Status.RUNNING,
                )
                .filter(Q(started_at__isnull=True) | Q(started_at__lt=cutoff))
                .first()
            )
            if job is None:
                continue

            current_version = _current_algorithm_version(
                job.pipeline,
                card=job.card,
            )
            if job.algorithm_version == current_version:
                if job.attempt_count >= max_attempts:
                    job.status = DistractorGenerationJob.Status.FAILED
                    job.reason_code = DistractorGenerationJob.ReasonCode.RETRY_LIMIT_EXCEEDED
                    job.error_message = 'lease_expired_retry_limit'
                    job.completed_at = timezone.now()
                    update_fields = [
                        'status', 'reason_code', 'error_message', 'completed_at', 'updated_at',
                    ]
                else:
                    job.status = DistractorGenerationJob.Status.QUEUED
                    job.reason_code = DistractorGenerationJob.ReasonCode.RETRY_BACKOFF
                    job.error_message = 'lease_expired'
                    job.started_at = None
                    job.completed_at = None
                    update_fields = [
                        'status', 'reason_code', 'error_message', 'started_at',
                        'completed_at', 'updated_at',
                    ]
                job.save(update_fields=update_fields)
                recovered += 1
                continue
            _supersede_obsolete_job(
                job,
                current_version=current_version,
                context='expired',
            )
            recovered += 1

    return recovered


def _claim_next_deck_distractor_rebuild_job():
    with transaction.atomic():
        _requeue_expired_jobs(DeckDistractorRebuildJob)
        job = (
            DeckDistractorRebuildJob.objects.select_for_update(skip_locked=True)
            .filter(status=DeckDistractorRebuildJob.Status.QUEUED)
            .order_by('updated_at', 'id')
            .first()
        )
        if job is None:
            return None
        job.status = DeckDistractorRebuildJob.Status.RUNNING
        job.attempt_count += 1
        job.started_at = timezone.now()
        job.save(update_fields=['status', 'attempt_count', 'started_at', 'updated_at'])
        return job


def _finish_deck_distractor_rebuild_job(
    job_id,
    *,
    deck_id,
    claimed_at,
    error=None,
):
    with transaction.atomic():
        job = (
            DeckDistractorRebuildJob.objects.select_for_update()
            .filter(pk=job_id)
            .first()
        )
        if (
            job is None
            or job.status != DeckDistractorRebuildJob.Status.RUNNING
            or job.started_at != claimed_at
        ):
            return
        if job.requeue_requested:
            job.status = DeckDistractorRebuildJob.Status.QUEUED
            job.attempt_count = 0
            job.requeue_requested = False
            job.error_message = ''
            job.started_at = None
            job.completed_at = None
        elif error is None:
            job.status = DeckDistractorRebuildJob.Status.SUCCEEDED
            job.error_message = ''
            job.completed_at = timezone.now()
        elif job.attempt_count >= max(
            1,
            int(getattr(settings, 'DISTRACTOR_DECK_JOB_MAX_ATTEMPTS', settings.DISTRACTOR_JOB_MAX_ATTEMPTS)),
        ):
            job.status = DeckDistractorRebuildJob.Status.FAILED
            job.error_message = str(error)[:500]
            job.completed_at = timezone.now()
            ReadingDistractorSet.objects.filter(card__deck_id=deck_id).update(
                status=ReadingDistractorSet.Status.FAILED,
                last_error=type(error).__name__[:500],
                completed_at=None,
                updated_at=timezone.now(),
            )
        else:
            job.status = DeckDistractorRebuildJob.Status.QUEUED
            job.error_message = str(error)[:500]
            job.started_at = None
        job.save(
            update_fields=[
                'status', 'attempt_count', 'requeue_requested', 'error_message',
                'started_at', 'completed_at', 'updated_at',
            ]
        )


def process_next_deck_distractor_rebuild_job():
    job = _claim_next_deck_distractor_rebuild_job()
    if job is None:
        return False
    try:
        if not Deck.objects.filter(pk=job.deck_id).exists():
            return True
        enqueue_deck_distractor_generation(job.deck_id)
        _finish_deck_distractor_rebuild_job(
            job.pk,
            deck_id=job.deck_id,
            claimed_at=job.started_at,
        )
    except Exception as exc:
        logger.exception(
            'deck_distractor_rebuild_failed',
            extra={'event_data': {'job_id': job.pk, 'deck_id': job.deck_id}},
        )
        _finish_deck_distractor_rebuild_job(
            job.pk,
            deck_id=job.deck_id,
            claimed_at=job.started_at,
            error=exc,
        )
    return True


def _claim_next_job(*, execution_context=None):
    while True:
        with transaction.atomic():
            _requeue_expired_jobs(DistractorGenerationJob)
            job = (
                DistractorGenerationJob.objects.select_for_update(skip_locked=True)
                .select_related('card__deck')
                .filter(status=DistractorGenerationJob.Status.QUEUED)
                .order_by('updated_at', 'id')
                .first()
            )
            if job is None:
                return None
            current_version = _current_algorithm_version(
                job.pipeline,
                card=job.card,
                execution_context=execution_context,
            )
            if job.algorithm_version != current_version:
                _supersede_obsolete_job(
                    job,
                    current_version=current_version,
                    context='queued',
                    execution_context=execution_context,
                )
                continue
            job.status = DistractorGenerationJob.Status.RUNNING
            job.attempt_count += 1
            job.reason_code = ''
            job.started_at = timezone.now()
            job.save(
                update_fields=[
                    'status', 'attempt_count', 'reason_code', 'started_at', 'updated_at',
                ]
            )
            return job


def _difficulties():
    allowed = set(TestSession.Difficulty.values)
    configured = str(getattr(settings, 'DISTRACTOR_PRECOMPUTE_DIFFICULTIES', '')).split(',')
    return [value.strip() for value in configured if value.strip() in allowed] or [TestSession.Difficulty.HARD]


def _cache_count(*, card, direction, answer_fingerprint, difficulty):
    return DistractorCache.objects.filter(
        card=card,
        direction=direction,
        correct_answer_fingerprint=answer_fingerprint,
        difficulty=difficulty,
        validation_status=DistractorCache.ValidationStatus.VALID,
    ).count()


def _precompute_for_card(
    card,
    *,
    pipeline,
    algorithm_version,
    execution_context=None,
):
    if pipeline == DistractorGenerationJob.Pipeline.KANJI_TO_HIRAGANA:
        if (
            algorithm_version == DEFAULT_PRODUCTION_VERSIONS[pipeline]
            and execution_context is None
        ):
            return precompute_reading_distractors(
                card,
                force=True,
                allow_ai=False,
            )
        return precompute_reading_distractors(
            card,
            force=True,
            allow_ai=bool(execution_context and execution_context.ai_enabled),
            validation_version=validation_version_for(
                pipeline,
                algorithm_version,
            ),
            execution_context=execution_context,
        )
    if pipeline == DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI:
        if (
            algorithm_version == DEFAULT_PRODUCTION_VERSIONS[pipeline]
            and execution_context is None
        ):
            return precompute_hiragana_kanji_distractors(
                card,
                force=True,
                allow_ai=False,
            )
        return precompute_hiragana_kanji_distractors(
            card,
            force=True,
            allow_ai=bool(execution_context and execution_context.ai_enabled),
            validation_version=validation_version_for(
                pipeline,
                algorithm_version,
            ),
            ranker_version=ranker_version_for(pipeline, algorithm_version),
            execution_context=execution_context,
        )
    if pipeline != DistractorGenerationJob.Pipeline.REMOTE_PRECOMPUTE:
        raise ValueError(f'Unknown distractor pipeline: {pipeline}')
    return _precompute_remote_for_card(card)


def _precompute_remote_for_card(card):
    if not _remote_precompute_enabled():
        return 0
    provider = get_provider(
        getattr(settings, 'DISTRACTOR_SOURCE', settings.AI_PROVIDER),
        task='distractor',
    )
    model_name = ','.join(getattr(settings, 'AI_DISTRACTOR_PROVIDER_ORDER', []))
    count = max(1, min(int(settings.DISTRACTOR_PRECOMPUTE_COUNT), int(settings.DISTRACTOR_MAX_COUNT)))
    generated_total = 0
    for direction in (LearnSession.Direction.FRONT_TO_BACK, LearnSession.Direction.BACK_TO_FRONT):
        prompt, correct_answer = _question_sides(card, direction)
        correct_answer = str(correct_answer or '').strip()
        if not prompt or not correct_answer:
            continue
        language = _target_language(card, direction)
        answer_fingerprint = _fingerprint(correct_answer)
        for difficulty in _difficulties():
            existing = {
                normalize_answer(row.normalized_text)
                for row in DistractorCache.objects.filter(
                    card=card,
                    direction=direction,
                    correct_answer_fingerprint=answer_fingerprint,
                    difficulty=difficulty,
                )
            }
            existing.add(normalize_answer(correct_answer))
            missing = count - _cache_count(
                card=card,
                direction=direction,
                answer_fingerprint=answer_fingerprint,
                difficulty=difficulty,
            )
            if missing <= 0:
                continue
            generated = generate_provider_distractors(
                provider=provider,
                prompt=prompt,
                correct_answer=correct_answer,
                language=language,
                direction=direction,
                difficulty=difficulty,
                count=missing,
            )
            # A provider request can take longer than MySQL's idle timeout.
            # Reconnect before persisting its result rather than reusing a
            # socket that the server may have already closed.
            _reset_database_connections()
            for text in generated:
                if not _valid_distractor(
                    text,
                    correct_answer=correct_answer,
                    existing=existing,
                    language=language,
                ):
                    continue
                cleaned = str(text).strip()
                normalized = normalize_answer(cleaned)
                _, created = DistractorCache.objects.get_or_create(
                    card=card,
                    direction=direction,
                    correct_answer_fingerprint=answer_fingerprint,
                    normalized_text=normalized,
                    difficulty=difficulty,
                    defaults={
                        'distractor_text': cleaned,
                        'source': DistractorCache.Source.FAILOVER,
                        'model_name': model_name,
                    },
                )
                if created:
                    generated_total += 1
                    existing.add(normalized)
    return generated_total


def _active_card_claim(job, claimed_at):
    return (
        job.status == DistractorGenerationJob.Status.RUNNING
        and job.started_at == claimed_at
    )


def _requeue_claimed_card_job_for_same_version(job, card, *, claimed_at=None):
    """Refresh inputs for a claimed row without changing its algorithm version."""
    if claimed_at is not None and not _active_card_claim(job, claimed_at):
        return False
    _reset_card_job(
        job,
        card_fingerprint(
            card,
            pipeline=job.pipeline,
            algorithm_version=job.algorithm_version,
        ),
    )
    job.save(
        update_fields=[
            'fingerprint', 'status', 'attempt_count', 'requeue_requested',
            'reason_code', 'error_message', 'started_at', 'completed_at', 'updated_at',
        ]
    )
    return True


def _result_reason_code(pipeline, error):
    error = str(error or '')
    mapping = {
        'source_reading_not_in_jmdict': DistractorGenerationJob.ReasonCode.NO_JMDICT_ENTRY,
        'unverified_or_multiple_target_lexemes': DistractorGenerationJob.ReasonCode.NO_JMDICT_ENTRY,
        'ambiguous_multiple_valid_readings': DistractorGenerationJob.ReasonCode.AMBIGUOUS_READING,
        'ambiguous_unusable': DistractorGenerationJob.ReasonCode.AMBIGUOUS_READING,
        'insufficient_verified_distractors': DistractorGenerationJob.ReasonCode.INSUFFICIENT_EVIDENCE,
        'insufficient_runtime_distractors': DistractorGenerationJob.ReasonCode.INSUFFICIENT_EVIDENCE,
        INSUFFICIENT_DISTINCT_LEXEMES_ERROR: DistractorGenerationJob.ReasonCode.NO_VALID_KANJI_CANDIDATES,
        'insufficient_structural_pool': DistractorGenerationJob.ReasonCode.NO_VALID_KANJI_CANDIDATES,
        'skipped_no_kanji': DistractorGenerationJob.ReasonCode.INVALID_HIRAGANA,
        'not_eligible': DistractorGenerationJob.ReasonCode.INVALID_HIRAGANA,
        'ineligible_target': DistractorGenerationJob.ReasonCode.INVALID_HIRAGANA,
        'lexicon_snapshot_unavailable': DistractorGenerationJob.ReasonCode.DEPENDENCY_UNAVAILABLE,
        'target_orthography_not_accepted': DistractorGenerationJob.ReasonCode.VALIDATION_ERROR,
    }
    if error in mapping:
        return mapping[error]
    if pipeline == DistractorGenerationJob.Pipeline.HIRAGANA_TO_KANJI:
        return DistractorGenerationJob.ReasonCode.NO_VALID_KANJI_CANDIDATES
    return DistractorGenerationJob.ReasonCode.VALIDATION_ERROR


def _finish_succeeded(job):
    job.status = DistractorGenerationJob.Status.SUCCEEDED
    job.reason_code = ''
    job.error_message = ''
    job.completed_at = timezone.now()
    job.save(
        update_fields=[
            'status', 'reason_code', 'error_message', 'completed_at', 'updated_at',
        ]
    )


def _finish_precompute_result(job, result):
    if getattr(result, 'ready', False):
        _finish_succeeded(job)
        return
    error = str(getattr(result, 'error', '') or 'validation_error')[:500]
    determinate_fallback = error in LEGITIMATE_FALLBACK_ERRORS
    job.status = (
        DistractorGenerationJob.Status.SUCCEEDED
        if determinate_fallback
        else DistractorGenerationJob.Status.PAUSED
    )
    job.reason_code = _result_reason_code(job.pipeline, error)
    job.error_message = error
    job.completed_at = timezone.now()
    job.save(
        update_fields=[
            'status', 'reason_code', 'error_message', 'completed_at', 'updated_at',
        ]
    )


def reconcile_current_job_result(
    card,
    *,
    pipeline,
    result,
    algorithm_version=None,
    execution_context=None,
):
    """Terminalize one matching queued current-version job after direct precompute."""
    if (
        not getattr(result, 'ready', False)
        and str(getattr(result, 'error', '') or '') not in LEGITIMATE_FALLBACK_ERRORS
    ):
        return False
    current_version = algorithm_version or _current_algorithm_version(
        pipeline,
        card=card,
        execution_context=execution_context,
    )
    if current_version is None:
        return False
    with transaction.atomic():
        locked_card = (
            Card.objects.select_for_update()
            .select_related('deck')
            .filter(pk=card.pk)
            .first()
        )
        if locked_card is None:
            return False
        fingerprint = card_fingerprint(
            locked_card,
            pipeline=pipeline,
            algorithm_version=current_version,
        )
        job = (
            DistractorGenerationJob.objects.select_for_update()
            .filter(
                card_id=locked_card.pk,
                pipeline=pipeline,
                algorithm_version=current_version,
                fingerprint=fingerprint,
                status=DistractorGenerationJob.Status.QUEUED,
            )
            .first()
        )
        if job is None:
            return False
        current_result = _current_determinate_result(
            locked_card,
            pipeline,
            algorithm_version=current_version,
            execution_context=execution_context,
        )
        if current_result is None:
            error = str(getattr(result, 'error', '') or '')
            if (
                getattr(result, 'card_id', None) != locked_card.pk
                or getattr(result, 'ready', False)
                or error not in LEGITIMATE_FALLBACK_ERRORS
            ):
                return False
            # Ineligible targets may intentionally remove their pool. The
            # just-computed fallback is still determinate for this exact card
            # fingerprint, so the matching queued job can terminate safely.
            current_result = result
        _finish_precompute_result(job, current_result)
        return True


def _finish_claimed_card_result(job, result, *, claimed_at):
    job.refresh_from_db()
    if not _active_card_claim(job, claimed_at):
        return
    current_card = Card.objects.select_related('deck').get(pk=job.card_id)
    if job.requeue_requested or card_fingerprint(
        current_card,
        pipeline=job.pipeline,
        algorithm_version=job.algorithm_version,
    ) != job.fingerprint:
        _requeue_claimed_card_job_for_same_version(
            job,
            current_card,
            claimed_at=claimed_at,
        )
        return
    if job.pipeline == DistractorGenerationJob.Pipeline.REMOTE_PRECOMPUTE:
        _finish_succeeded(job)
    else:
        _finish_precompute_result(job, result)


def process_next_distractor_generation_job(*, execution_context=None):
    job = _claim_next_job(execution_context=execution_context)
    if job is None:
        return False
    claimed_at = job.started_at
    try:
        card = Card.objects.select_related('deck').get(pk=job.card_id)
        if card_fingerprint(
            card,
            pipeline=job.pipeline,
            algorithm_version=job.algorithm_version,
        ) != job.fingerprint:
            _requeue_claimed_card_job_for_same_version(job, card, claimed_at=claimed_at)
            return True
        current_result = _current_determinate_result(
            card,
            job.pipeline,
            algorithm_version=job.algorithm_version,
            execution_context=execution_context,
        )
        if current_result is not None:
            _finish_claimed_card_result(job, current_result, claimed_at=claimed_at)
            return True
        result = _precompute_for_card(
            card,
            pipeline=job.pipeline,
            algorithm_version=job.algorithm_version,
            execution_context=execution_context,
        )
        _reset_database_connections()
        _finish_claimed_card_result(job, result, claimed_at=claimed_at)
    except Card.DoesNotExist:
        # Deleting the card cascades its durable job; there is nothing to retry.
        return True
    except DistractorGenerationJob.DoesNotExist:
        return True
    except Exception as exc:
        logger.exception('distractor_generation_failed', extra={'event_data': {'job_id': job.pk}})
        # The exception itself may have been caused by a dropped MySQL socket.
        # Do not let error reporting reuse that same connection and crash the worker.
        _reset_database_connections()
        try:
            job.refresh_from_db()
        except DistractorGenerationJob.DoesNotExist:
            return True
        if not _active_card_claim(job, claimed_at):
            return True
        job.error_message = str(exc)[:500]
        if job.attempt_count >= max(1, int(settings.DISTRACTOR_JOB_MAX_ATTEMPTS)):
            job.status = DistractorGenerationJob.Status.FAILED
            job.reason_code = DistractorGenerationJob.ReasonCode.UNEXPECTED_ERROR
            job.completed_at = timezone.now()
            job.save(
                update_fields=[
                    'status', 'reason_code', 'error_message', 'completed_at', 'updated_at',
                ]
            )
        else:
            job.status = DistractorGenerationJob.Status.QUEUED
            job.reason_code = DistractorGenerationJob.ReasonCode.RETRY_BACKOFF
            job.save(update_fields=['status', 'reason_code', 'error_message', 'updated_at'])
    return True
