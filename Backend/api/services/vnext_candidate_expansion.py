import json
import logging
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

from django.conf import settings

from api.services.remote_provider_gate import record_ai_provider_call


AI_CANDIDATE_LAYER_VERSION = '1'
MAX_AI_ATTEMPTS_PER_CARD = 2
AI_CANDIDATES_PER_ATTEMPT = 8
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CandidateExpansionResult:
    accepted: tuple = ()
    ai_attempt_count: int = 0
    candidate_count: int = 0
    accepted_ai_count: int = 0
    rejection_reasons: Counter = field(default_factory=Counter)


def _provider_label(provider):
    configured = getattr(provider, 'provider_name', '')
    if isinstance(configured, str) and configured.strip():
        return configured.strip()
    return type(provider).__name__


def _normalized_text(value):
    return unicodedata.normalize('NFKC', str(value or '')).strip()


def _safe_prompt(*, pipeline, prompt, correct_answer, blacklist, accepted, rejected):
    return (
        'Generate distractor candidates only. The current Card is the sole target authority.\n'
        f'Pipeline: {pipeline}\n'
        f'Target prompt: {_normalized_text(prompt)}\n'
        f'Current Card answer: {_normalized_text(correct_answer)}\n'
        f'Hard blacklist: {json.dumps(sorted(blacklist), ensure_ascii=False)}\n'
        f'Already accepted: {json.dumps(sorted(accepted), ensure_ascii=False)}\n'
        f'Rejection categories: {json.dumps(dict(rejected), ensure_ascii=False, sort_keys=True)}\n'
        'Do not repeat any blacklist, accepted, or previously rejected value. '
        'Return structured distractor JSON only.'
    )


def configured_attempt_limit():
    configured = int(getattr(
        settings,
        'DISTRACTOR_VNEXT_AI_MAX_ATTEMPTS',
        MAX_AI_ATTEMPTS_PER_CARD,
    ))
    return max(0, min(configured, MAX_AI_ATTEMPTS_PER_CARD))


def configured_candidate_count():
    configured = int(getattr(
        settings,
        'DISTRACTOR_VNEXT_AI_CANDIDATES_PER_ATTEMPT',
        AI_CANDIDATES_PER_ATTEMPT,
    ))
    return max(1, min(configured, 10))


def expand_candidate_pool(
    *,
    local_candidates,
    required_count,
    provider,
    pipeline,
    prompt,
    correct_answer,
    blacklist,
    validator,
    normalize,
    card_id=None,
    execution_context=None,
    max_attempts=None,
    candidates_per_attempt=None,
):
    """Bounded AI discovery with deterministic, fail-closed acceptance."""
    accepted = list(local_candidates or [])
    rejection_reasons = Counter()
    if len(accepted) >= required_count:
        return CandidateExpansionResult(
            accepted=tuple(accepted[:required_count]),
            rejection_reasons=rejection_reasons,
        )
    if not bool(getattr(settings, 'DISTRACTOR_VNEXT_AI_ENABLED', False)):
        rejection_reasons['ai_capability_disabled'] += 1
        return CandidateExpansionResult(
            accepted=tuple(accepted),
            rejection_reasons=rejection_reasons,
        )
    if execution_context is None or card_id is None:
        rejection_reasons['ai_scope_denied'] += 1
        return CandidateExpansionResult(
            accepted=tuple(accepted),
            rejection_reasons=rejection_reasons,
        )
    if provider is None:
        rejection_reasons['provider_failure'] += 1
        return CandidateExpansionResult(
            accepted=tuple(accepted),
            rejection_reasons=rejection_reasons,
        )

    if 'gemini' in _provider_label(provider).casefold():
        rejection_reasons['gemini_forbidden'] += 1
        return CandidateExpansionResult(
            accepted=tuple(accepted),
            rejection_reasons=rejection_reasons,
        )

    denial_reason = execution_context.ai_denial_reason(
        card_id=card_id,
        pipeline=pipeline,
        provider_name=_provider_label(provider),
    )
    if denial_reason:
        rejection_reasons[denial_reason] += 1
        return CandidateExpansionResult(
            accepted=tuple(accepted),
            rejection_reasons=rejection_reasons,
        )

    attempts_allowed = (
        configured_attempt_limit() if max_attempts is None else
        max(0, min(int(max_attempts), MAX_AI_ATTEMPTS_PER_CARD))
    )
    attempts_allowed = min(
        attempts_allowed,
        execution_context.max_ai_attempts_per_card,
    )
    batch_size = (
        configured_candidate_count() if candidates_per_attempt is None else
        max(1, min(int(candidates_per_attempt), 10))
    )
    correct_key = normalize(correct_answer)
    blacklist_keys = {
        normalize(value): _normalized_text(value)
        for value in blacklist
        if normalize(value)
    }
    seen_keys = {
        normalize(value)
        for value in accepted
        if normalize(value)
    }
    rejected_values = set()
    candidate_count = 0
    accepted_ai_count = 0
    attempts = 0

    for _attempt in range(attempts_allowed):
        if len(accepted) >= required_count:
            break
        authorized, denial_reason = execution_context.try_authorize_provider_call(
            card_id=card_id,
            pipeline=pipeline,
            provider_name=_provider_label(provider),
        )
        if not authorized:
            rejection_reasons[denial_reason] += 1
            break
        attempts += 1
        provider_prompt = _safe_prompt(
            pipeline=pipeline,
            prompt=prompt,
            correct_answer=correct_answer,
            blacklist=(*blacklist_keys.values(), *sorted(rejected_values)),
            accepted={_normalized_text(normalize(value)) for value in accepted},
            rejected=rejection_reasons,
        )
        try:
            record_ai_provider_call(
                f'{type(provider).__module__}.{type(provider).__name__}.generate_distractors'
            )
            payload = provider.generate_distractors(
                prompt=provider_prompt,
                correct_answer=_normalized_text(correct_answer),
                language='Japanese',
                direction=pipeline,
                difficulty='hard',
                count=batch_size,
                level='',
                part_of_speech='',
            )
        except Exception:
            rejection_reasons['provider_failure'] += 1
            break

        if not isinstance(payload, list):
            rejection_reasons['malformed_ai_response'] += 1
            continue

        for item in payload:
            candidate_count += 1
            if (
                not isinstance(item, dict)
                or not isinstance(item.get('text'), str)
                or not _normalized_text(item.get('text'))
            ):
                rejection_reasons['malformed_ai_candidate'] += 1
                continue
            text = _normalized_text(item['text'])
            key = normalize(text)
            if not key:
                rejection_reasons['malformed_ai_candidate'] += 1
                continue
            if key in blacklist_keys:
                reason = (
                    'correct_target_collision'
                    if key == correct_key
                    else 'alternate_valid_answer'
                )
                rejection_reasons[reason] += 1
                rejected_values.add(key)
                continue
            if key in seen_keys or key in rejected_values:
                rejection_reasons['duplicate_ai_candidate'] += 1
                continue
            candidate, reason = validator(text, frozenset(seen_keys))
            if candidate is None:
                rejection_reasons[reason or 'quality_floor_failed'] += 1
                rejected_values.add(key)
                continue
            accepted.append(candidate)
            accepted_ai_count += 1
            seen_keys.add(key)
            if len(accepted) >= required_count:
                break

    result = CandidateExpansionResult(
        accepted=tuple(accepted[:required_count]),
        ai_attempt_count=attempts,
        candidate_count=candidate_count,
        accepted_ai_count=accepted_ai_count,
        rejection_reasons=rejection_reasons,
    )
    logger.info(
        'vnext_ai_candidate_expansion_finished',
        extra={'event_data': {
            'pipeline': pipeline,
            'run_id': execution_context.run_id,
            'ai_layer_version': AI_CANDIDATE_LAYER_VERSION,
            'ai_attempt_count': result.ai_attempt_count,
            'candidate_count': result.candidate_count,
            'accepted_count': result.accepted_ai_count,
            'rejected_count': sum(result.rejection_reasons.values()),
            'rejection_reasons': dict(result.rejection_reasons),
        }},
    )
    return result
