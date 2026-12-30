"""Durable, single-word suggestion queue. No production-pool writes."""
from datetime import timedelta
import logging

from django.db import transaction
from django.utils import timezone

from api.ai.service import get_provider
from api.models import Card, KanjiDistractorReview
from api.services.kanji_review import PIPELINES, content_version, event, validate_candidates
from api.services.admin_review_cache import invalidate_review_lists

logger = logging.getLogger('api.ai')


def process_next_review():
    # An interrupted call is made retryable, never silently sent a second time.
    with transaction.atomic():
        expired = KanjiDistractorReview.objects.select_for_update().filter(
            ai_status='running', ai_started_at__lt=timezone.now() - timedelta(minutes=30))
        for row in expired:
            row.ai_status, row.ai_error = 'failed', 'Lượt tạo đáp án đã hết thời gian xử lý. Bạn có thể chạy lại.'
            row.revision += 1
            row.save()
            event(row, None, 'ai_failed')
            transaction.on_commit(invalidate_review_lists)
        job = KanjiDistractorReview.objects.select_for_update(skip_locked=True).filter(
            ai_status='queued').order_by('updated_at', 'pk').first()
        if job is None:
            return False
        job.ai_status, job.ai_started_at = 'running', timezone.now()
        job.save(update_fields=['ai_status', 'ai_started_at', 'updated_at'])
        request_event = job.events.filter(action='ai_queued').order_by('-pk').first()
        version = (request_event.snapshot.get('ai_content_version', '') if request_event else '')
        job_id, request_id = job.pk, job.ai_request_id
        transaction.on_commit(invalidate_review_lists)
    candidates, error, provider_name, model = [], '', '', ''
    try:
        card = Card.objects.select_related('deck').get(pk=job.card_id)
        if content_version(card, job.pipeline) != version:
            raise ValueError('stale_source')
        provider = get_provider(task='distractor')
        provider_name = getattr(provider, 'provider_name', type(provider).__name__)
        model = getattr(provider, 'distractor_model', '') or getattr(provider, 'model_name', '')
        reverse = job.pipeline == PIPELINES[1]
        payload = provider.generate_distractors(
            prompt=f'{job.pipeline}: {card.front_reading if reverse else card.front_content}. Meaning: {card.back_content}',
            correct_answer=card.front_content if reverse else card.front_reading,
            language='Japanese', direction=job.pipeline, difficulty='standard', count=7,
            level=card.deck.level or '')
        if not isinstance(payload, list):
            raise ValueError('invalid_response')
        texts = [item.get('text', '') for item in payload[:20] if isinstance(item, dict)]
        texts = [text.strip() for text in texts if isinstance(text, str) and 0 < len(text.strip()) <= 300]
        if not texts:
            raise ValueError('empty_response')
        accepted = []
        for text in dict.fromkeys(texts):
            validation, _, _ = validate_candidates(card, job.pipeline, accepted + [text])
            item = validation['items'][-1]
            if validation['source_error']:
                item = {**item, 'valid': False, 'error': validation['source_error']}
            candidates.append(item)
            if item['valid']:
                accepted.append(text)
        trace = getattr(provider, 'last_trace', [])
        successful = next((x for x in reversed(trace) if x.get('status') == 'succeeded'), None)
        if successful:
            provider_name = successful['provider']
            used = next((p for p in provider.providers if getattr(p, 'provider_name', '') == provider_name), None)
            model = getattr(used, 'distractor_model', '') or getattr(used, 'model_name', '')
    except Exception as exc:
        # Provider exceptions may contain URLs, keys or raw response bodies.
        logger.warning('kanji_review_ai_failed', extra={'event_data': {
            'review_id': job_id, 'error_type': type(exc).__name__,
        }})
        error = 'Không sinh được ứng viên. Kiểm tra cấu hình AI rồi thử lại.'
    with transaction.atomic():
        card = Card.objects.select_for_update().select_related('deck').filter(pk=job.card_id).first()
        if card is None:
            return True
        row = KanjiDistractorReview.objects.select_for_update().filter(pk=job_id).first()
        if row is None:
            return True
        if row.ai_request_id != request_id or row.ai_status != 'running':
            return True
        if content_version(card, job.pipeline) != version:
            candidates, error = [], 'Từ gốc hoặc từ điển đã thay đổi. Hãy tải lại và chạy AI lại.'
        row.ai_candidates, row.ai_error = candidates, error
        row.ai_provider, row.ai_model = str(provider_name)[:100], str(model)[:300]
        row.ai_status = 'failed' if error else 'completed'
        row.revision += 1
        row.save()
        event(row, None, 'ai_failed' if error else 'ai_completed')
        transaction.on_commit(invalidate_review_lists)
    return True
