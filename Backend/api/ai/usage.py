"""Privacy-preserving token usage recording for AI provider responses."""

import logging

from api.models import AIUsageEvent


logger = logging.getLogger(__name__)
_MAX_TOKEN_COUNT = 10_000_000


def _nonnegative_int(value):
    if isinstance(value, bool):
        return 0
    try:
        return min(_MAX_TOKEN_COUNT, max(0, int(value or 0)))
    except (TypeError, ValueError):
        return 0


def _usage_values(raw_usage):
    usage = raw_usage if isinstance(raw_usage, dict) else {}
    prompt = _nonnegative_int(usage.get('prompt_tokens', usage.get('input_tokens')))
    completion = _nonnegative_int(usage.get('completion_tokens', usage.get('output_tokens')))
    total = _nonnegative_int(usage.get('total_tokens')) or prompt + completion
    return prompt, completion, total


def extract_openai_usage(body):
    return _usage_values(body.get('usage') if isinstance(body, dict) else None)


def extract_ollama_usage(body):
    body = body if isinstance(body, dict) else {}
    return _usage_values({
        'prompt_tokens': body.get('prompt_eval_count', body.get('prompt_tokens')),
        'completion_tokens': body.get('eval_count', body.get('completion_tokens')),
        'total_tokens': body.get('total_tokens'),
    })


def record_ai_usage(*, provider, model, task, usage, status='succeeded'):
    """Persist counts only. Telemetry failures must never fail an AI request."""
    if isinstance(usage, (tuple, list)) and len(usage) == 3:
        prompt_tokens, completion_tokens, total_tokens = (
            _nonnegative_int(item) for item in usage
        )
    else:
        prompt_tokens, completion_tokens, total_tokens = _usage_values(usage)
    try:
        AIUsageEvent.objects.create(
            provider=str(provider or 'unknown')[:64],
            model=str(model or 'unknown')[:200],
            task=str(task or 'unknown')[:32],
            status=str(status or 'succeeded')[:16],
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
        )
    except AssertionError:
        # Django SimpleTestCase deliberately forbids database access.
        return False
    except Exception as exc:  # pragma: no cover - exercised by unavailable telemetry DBs
        logger.warning(
            'ai_usage_write_failed',
            extra={'event_data': {'error_type': type(exc).__name__}},
        )
        return False
    return True
