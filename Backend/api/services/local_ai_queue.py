"""Database-backed FIFO processing for queued remote AI jobs.

Run one `process_ai_jobs` worker. The legacy model and module names remain for
database compatibility; the configured production provider is remote-only.
"""
import logging

from api.services.card_examples import bulk_store_examples
import threading
import uuid
from contextlib import contextmanager
from datetime import timedelta

from django.conf import settings
from django.db import close_old_connections, transaction
from django.db.models import Q
from django.core.files.base import ContentFile
from django.utils import timezone

from api.ai.exceptions import AIProviderError
from api.ai.service import generate_flashcards, get_provider
from api.models import Card, Deck, LocalAIJob
from api.services.reading_distractors import request_deck_rebuild
from api.services.upload_pipeline import (
    UploadValidationError,
    canonical_content_type,
    process_uploads,
    validate_generated_cards,
)

logger = logging.getLogger('api.ai')
_active_claim_lock = threading.Lock()
_active_claim = None


def _register_active_claim(job):
    global _active_claim
    with _active_claim_lock:
        _active_claim = (job.pk, job.claim_token, job.attempt_count)


def _clear_active_claim(job):
    global _active_claim
    with _active_claim_lock:
        if _active_claim and _active_claim[:2] == (job.pk, job.claim_token):
            _active_claim = None


def requeue_active_ai_job():
    """Relinquish the in-flight claim immediately during graceful shutdown."""
    global _active_claim
    with _active_claim_lock:
        claim = _active_claim
        _active_claim = None
    if claim is None:
        return False

    job_id, claim_token, attempt_count = claim
    close_old_connections()
    try:
        updated = LocalAIJob.objects.filter(
            pk=job_id,
            status=LocalAIJob.Status.RUNNING,
            claim_token=claim_token,
        ).update(
            status=LocalAIJob.Status.QUEUED,
            started_at=None,
            heartbeat_at=None,
            claim_token=None,
            attempt_count=max(0, attempt_count - 1),
            error_code='',
            error_message='',
        )
        return updated == 1
    except Exception:
        logger.exception(
            'ai_job_shutdown_requeue_failed',
            extra={'event_data': {'job_id': str(job_id)}},
        )
        return False
    finally:
        close_old_connections()


def _delete_job_uploads(job_id):
    job = LocalAIJob.objects.filter(pk=job_id).first()
    if job is None:
        return
    uploads = job.uploads.all()
    for upload in uploads:
        try:
            upload.file.delete(save=False)
        except Exception:
            logger.exception(
                'ai_job_upload_cleanup_failed',
                extra={'event_data': {'job_id': str(job_id), 'upload_id': upload.pk}},
            )


def _terminalize_expired_jobs(*, now, cutoff, max_attempts):
    with transaction.atomic():
        job_ids = list(
            LocalAIJob.objects.select_for_update(skip_locked=True)
            .filter(
                Q(heartbeat_at__lt=cutoff)
                | Q(heartbeat_at__isnull=True, started_at__lt=cutoff),
                status=LocalAIJob.Status.RUNNING,
                attempt_count__gte=max_attempts,
            )
            .values_list('pk', flat=True)
        )
        if job_ids:
            LocalAIJob.objects.filter(pk__in=job_ids).update(
                status=LocalAIJob.Status.FAILED,
                error_code='lease_expired_retry_limit',
                error_message='AI worker stopped before the job completed.',
                completed_at=now,
                heartbeat_at=now,
                claim_token=None,
            )
    for job_id in job_ids:
        _delete_job_uploads(job_id)


def _claim_next_job():
    now = timezone.now()
    cutoff = now - timedelta(
        seconds=max(1, int(getattr(settings, 'AI_JOB_LEASE_SECONDS', 300)))
    )
    max_attempts = max(1, int(getattr(settings, 'AI_JOB_MAX_ATTEMPTS', 3)))
    _terminalize_expired_jobs(
        now=now,
        cutoff=cutoff,
        max_attempts=max_attempts,
    )
    with transaction.atomic():
        expired = LocalAIJob.objects.select_for_update(skip_locked=True).filter(
            Q(heartbeat_at__lt=cutoff)
            | Q(heartbeat_at__isnull=True, started_at__lt=cutoff),
            status=LocalAIJob.Status.RUNNING,
        )
        job = expired.filter(attempt_count__lt=max_attempts).order_by(
            'created_at', 'id'
        ).first()
        if job is None:
            job = (
                LocalAIJob.objects.select_for_update(skip_locked=True)
                .filter(status=LocalAIJob.Status.QUEUED)
                .order_by('created_at', 'id')
                .first()
            )
        if not job:
            return None
        job.status = LocalAIJob.Status.RUNNING
        job.started_at = now
        job.heartbeat_at = now
        job.attempt_count += 1
        job.claim_token = uuid.uuid4()
        job.completed_at = None
        job.error_code = ''
        job.error_message = ''
        job.save(update_fields=[
            'status', 'started_at', 'heartbeat_at', 'attempt_count',
            'claim_token', 'completed_at', 'error_code', 'error_message',
        ])
        return job


def _heartbeat(job):
    updated = LocalAIJob.objects.filter(
        pk=job.pk,
        status=LocalAIJob.Status.RUNNING,
        claim_token=job.claim_token,
    ).update(heartbeat_at=timezone.now())
    return updated == 1


@contextmanager
def _continuous_heartbeat(job):
    lease_seconds = max(3, int(getattr(settings, 'AI_JOB_LEASE_SECONDS', 300)))
    interval = max(1.0, min(30.0, lease_seconds / 3))
    stopped = threading.Event()

    def renew():
        close_old_connections()
        try:
            while not stopped.wait(interval):
                if not _heartbeat(job):
                    return
        finally:
            close_old_connections()

    heartbeat_thread = threading.Thread(
        target=renew,
        name=f'ai-job-heartbeat-{job.pk}',
        daemon=True,
    )
    heartbeat_thread.start()
    try:
        yield
    finally:
        stopped.set()
        heartbeat_thread.join(timeout=max(1.0, min(5.0, interval)))


def _complete(job, cards):
    with transaction.atomic():
        claimed = LocalAIJob.objects.select_for_update().filter(
            pk=job.pk,
            status=LocalAIJob.Status.RUNNING,
            claim_token=job.claim_token,
        ).first()
        if claimed is None:
            return False
        deck = Deck.objects.create(
            user=claimed.user,
            title=claimed.title,
            front_lang=claimed.front_lang,
            back_lang=claimed.back_lang,
            level=claimed.level,
        )
        created_cards = Card.objects.bulk_create([
            Card(
                deck=deck,
                front_content=item['front'],
                back_content=item['back'],
                front_reading=item.get('reading', ''),
                example_sentence=item.get('example', ''),
                example_translation=item.get('example_translation', ''),
            )
            for item in cards
        ])
        bulk_store_examples(created_cards, cards)
        request_deck_rebuild(deck.pk)
        claimed.status = LocalAIJob.Status.SUCCEEDED
        claimed.deck = deck
        claimed.completed_at = timezone.now()
        claimed.heartbeat_at = claimed.completed_at
        claimed.claim_token = None
        claimed.error_code = ''
        claimed.error_message = ''
        claimed.save(update_fields=[
            'status', 'deck', 'completed_at', 'heartbeat_at', 'claim_token',
            'error_code', 'error_message',
        ])
        return True


def process_next_local_ai_job():
    """Process one queued job. Returns True when a job was claimed."""
    job = _claim_next_job()
    if not job:
        return False

    _register_active_claim(job)
    finalized = False
    try:
        files = []
        for upload in job.uploads.all():
            with upload.file.open('rb') as source_file:
                content = ContentFile(source_file.read(), name=upload.original_name)
                content.content_type = canonical_content_type(upload.original_name)
                files.append(content)
        batch = process_uploads(files)
        provider_mode = getattr(settings, 'LOCAL_AI_PROVIDER', settings.AI_PROVIDER)
        cards = []
        for source in batch.images:
            if not _heartbeat(job):
                return True
            provider = get_provider(provider_mode, task='vision')
            with _continuous_heartbeat(job):
                cards.extend(generate_flashcards(
                    source,
                    job.front_lang,
                    job.back_lang,
                    is_image=True,
                    furigana_front=job.furigana_front,
                    furigana_back=job.furigana_back,
                    provider=provider,
                ))
        for source in batch.text_chunks:
            if not _heartbeat(job):
                return True
            provider = get_provider(provider_mode, task='text')
            with _continuous_heartbeat(job):
                cards.extend(generate_flashcards(
                    source,
                    job.front_lang,
                    job.back_lang,
                    furigana_front=job.furigana_front,
                    furigana_back=job.furigana_back,
                    provider=provider,
                ))
        cards = validate_generated_cards(cards)
        if not cards:
            raise AIProviderError('AI found no usable vocabulary')

        finalized = _complete(job, cards)
    except UploadValidationError as exc:
        finalized = _fail(job, exc.code, exc.message)
    except AIProviderError:
        finalized = _fail(job, 'ai_unavailable', 'AI provider is unavailable or returned no usable cards.')
    except Exception:
        logger.exception('local_ai_job_failed', extra={'event_data': {'job_id': str(job.id)}})
        finalized = _fail(job, 'processing_failed', 'Không thể xử lý yêu cầu AI từ xa.')
    finally:
        _clear_active_claim(job)
        if finalized:
            _delete_job_uploads(job.pk)
    return True


def _fail(job, code, message):
    completed_at = timezone.now()
    updated = LocalAIJob.objects.filter(
        pk=job.pk,
        status=LocalAIJob.Status.RUNNING,
        claim_token=job.claim_token,
    ).update(
        status=LocalAIJob.Status.FAILED,
        error_code=code,
        error_message=message[:500],
        completed_at=completed_at,
        heartbeat_at=completed_at,
        claim_token=None,
    )
    return updated == 1
