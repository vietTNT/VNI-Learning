"""Fail-closed version routing and bounded execution policy for VNext canaries."""

import hashlib
import os
import tempfile
import threading
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType


KANJI_TO_HIRAGANA = 'kanji_to_hiragana'
HIRAGANA_TO_KANJI = 'hiragana_to_kanji'
REMOTE_PRECOMPUTE = 'remote_precompute'

IMPLEMENTED_VERSIONS = MappingProxyType({
    KANJI_TO_HIRAGANA: frozenset({'8', '9'}),
    HIRAGANA_TO_KANJI: frozenset({'5:5', '6:6'}),
    REMOTE_PRECOMPUTE: frozenset({'1'}),
})
DEFAULT_PRODUCTION_VERSIONS = MappingProxyType({
    KANJI_TO_HIRAGANA: '8',
    HIRAGANA_TO_KANJI: '5:5',
    REMOTE_PRECOMPUTE: '1',
})
VNEXT_CANARY_VERSIONS = MappingProxyType({
    KANJI_TO_HIRAGANA: '9',
    HIRAGANA_TO_KANJI: '6:6',
})
MAX_AI_ATTEMPTS_PER_CARD = 2
MAX_PLAN16D_AI_CALLS = 24
PERSISTED_ACTIVATION_CACHE_SECONDS = 1.0
_persisted_activation_cache = {}


class ExecutionPolicyError(ValueError):
    pass


class CanaryExecutionLeaseError(RuntimeError):
    pass


@dataclass
class AIProviderBudget:
    max_calls: int = MAX_PLAN16D_AI_CALLS
    actual_calls: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __post_init__(self):
        self.max_calls = max(0, min(int(self.max_calls), MAX_PLAN16D_AI_CALLS))

    def try_consume(self):
        with self._lock:
            if self.actual_calls >= self.max_calls:
                return False
            self.actual_calls += 1
            return True

    @property
    def remaining_calls(self):
        with self._lock:
            return max(0, self.max_calls - self.actual_calls)


@dataclass
class CanaryExecutionContext:
    mode: str
    run_id: str
    allowed_targets: frozenset
    version_overrides: dict
    ai_enabled: bool
    max_ai_attempts_per_card: int
    ai_budget: AIProviderBudget
    provider_allowlist: frozenset
    dry_run: bool
    execution_lease: object = field(default=None, repr=False)
    _attempts_by_target: dict = field(
        default_factory=lambda: defaultdict(int), repr=False,
    )
    _provider_calls: Counter = field(default_factory=Counter, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @classmethod
    def default(cls):
        return cls(
            mode='production_default',
            run_id='',
            allowed_targets=frozenset(),
            version_overrides={},
            ai_enabled=False,
            max_ai_attempts_per_card=0,
            ai_budget=AIProviderBudget(max_calls=0),
            provider_allowlist=frozenset(),
            dry_run=False,
            execution_lease=None,
        )

    @classmethod
    def canary(
        cls,
        *,
        run_id,
        allowed_targets,
        version_overrides,
        ai_enabled=False,
        max_ai_attempts_per_card=MAX_AI_ATTEMPTS_PER_CARD,
        ai_budget=None,
        provider_allowlist=(),
        dry_run=True,
        execution_lease=None,
    ):
        cleaned_run_id = str(run_id or '').strip()
        if not cleaned_run_id:
            raise ExecutionPolicyError('A canary run_id is required.')
        cleaned_targets = frozenset(
            (int(card_id), str(pipeline))
            for card_id, pipeline in allowed_targets
        )
        if any(
            pipeline not in VNEXT_CANARY_VERSIONS
            for _card_id, pipeline in cleaned_targets
        ):
            raise ExecutionPolicyError('Canary targets contain an unsupported pipeline.')
        cleaned_overrides = {
            str(pipeline): str(version)
            for pipeline, version in dict(version_overrides).items()
        }
        for pipeline, version in cleaned_overrides.items():
            if version not in IMPLEMENTED_VERSIONS.get(pipeline, frozenset()):
                raise ExecutionPolicyError(
                    f'Unsupported version {version!r} for pipeline {pipeline!r}.'
                )
        attempts = max(
            0,
            min(int(max_ai_attempts_per_card), MAX_AI_ATTEMPTS_PER_CARD),
        )
        providers = frozenset(
            str(provider).strip().casefold()
            for provider in provider_allowlist
            if str(provider).strip()
        )
        if 'gemini' in providers:
            raise ExecutionPolicyError('Gemini is forbidden for VNext canaries.')
        if bool(ai_enabled) and not bool(dry_run) and not (
            execution_lease is not None
            and getattr(execution_lease, 'is_owned', False)
            and getattr(execution_lease, 'run_id', None) == cleaned_run_id
        ):
            raise ExecutionPolicyError(
                'A live AI canary requires the matching single-executor lease.'
            )
        return cls(
            mode='canary',
            run_id=cleaned_run_id,
            allowed_targets=cleaned_targets,
            version_overrides=cleaned_overrides,
            ai_enabled=bool(ai_enabled),
            max_ai_attempts_per_card=attempts,
            ai_budget=ai_budget or AIProviderBudget(),
            provider_allowlist=providers,
            dry_run=bool(dry_run),
            execution_lease=execution_lease,
        )

    def allows(self, card_id, pipeline):
        return (int(card_id), str(pipeline)) in self.allowed_targets

    def required_version(self, card_id, pipeline):
        pipeline = str(pipeline)
        default = DEFAULT_PRODUCTION_VERSIONS.get(pipeline)
        if default is None:
            return None
        if not self.allows(card_id, pipeline):
            return default
        return self.version_overrides.get(pipeline, default)

    def ai_denial_reason(self, *, card_id, pipeline, provider_name):
        if not self.ai_enabled:
            return 'ai_context_disabled'
        if not self.allows(card_id, pipeline):
            return 'ai_scope_denied'
        provider_key = str(provider_name or '').strip().casefold()
        if provider_key == 'gemini' or 'gemini' in provider_key:
            return 'gemini_forbidden'
        if provider_key not in self.provider_allowlist:
            return 'ai_provider_denied'
        return ''

    def try_authorize_provider_call(self, *, card_id, pipeline, provider_name):
        if not self.dry_run and not (
            self.execution_lease is not None
            and getattr(self.execution_lease, 'is_owned', False)
            and getattr(self.execution_lease, 'run_id', None) == self.run_id
        ):
            return False, 'ai_executor_lease_required'
        reason = self.ai_denial_reason(
            card_id=card_id,
            pipeline=pipeline,
            provider_name=provider_name,
        )
        if reason:
            return False, reason
        target = (int(card_id), str(pipeline))
        with self._lock:
            if self._attempts_by_target[target] >= self.max_ai_attempts_per_card:
                return False, 'ai_attempt_limit_exhausted'
            if not self.ai_budget.try_consume():
                return False, 'ai_budget_exhausted'
            self._attempts_by_target[target] += 1
            self._provider_calls[str(provider_name).strip().casefold()] += 1
        return True, ''

    def audit_snapshot(self):
        with self._lock:
            return {
                'run_id': self.run_id,
                'mode': self.mode,
                'allowed_target_count': len(self.allowed_targets),
                'ai_enabled': self.ai_enabled,
                'max_ai_attempts_per_card': self.max_ai_attempts_per_card,
                'max_ai_calls_total': self.ai_budget.max_calls,
                'actual_ai_calls': self.ai_budget.actual_calls,
                'provider_calls': dict(self._provider_calls),
                'attempts_by_target': {
                    f'{card_id}:{pipeline}': count
                    for (card_id, pipeline), count in self._attempts_by_target.items()
                },
                'provider_allowlist': sorted(self.provider_allowlist),
                'dry_run': self.dry_run,
            }


class CanaryExecutionLease:
    """Cross-process single-executor guard for one bounded canary run."""

    def __init__(self, run_id, *, lock_directory=None):
        cleaned_run_id = str(run_id or '').strip()
        if not cleaned_run_id:
            raise CanaryExecutionLeaseError('A canary run_id is required.')
        self.run_id = cleaned_run_id
        digest = hashlib.sha256(cleaned_run_id.encode('utf-8')).hexdigest()
        directory = Path(lock_directory or tempfile.gettempdir())
        self.path = directory / f'vnext-canary-{digest}.lock'
        self._owned = False

    @property
    def is_owned(self):
        return self._owned

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(
                self.path,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                0o600,
            )
        except FileExistsError as exc:
            raise CanaryExecutionLeaseError(
                'Another executor already owns this canary run.'
            ) from exc
        with os.fdopen(descriptor, 'w', encoding='ascii') as lock_file:
            lock_file.write(str(os.getpid()))
        self._owned = True
        return self

    def __exit__(self, exc_type, exc, traceback):
        if self._owned:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
            self._owned = False


def resolve_required_version(card, pipeline, execution_context=None):
    card_id = int(getattr(card, 'pk', card))
    if execution_context is not None:
        return execution_context.required_version(card_id, pipeline)
    context = configured_routing_context()
    configured_version = context.required_version(card_id, pipeline)
    default_version = DEFAULT_PRODUCTION_VERSIONS.get(pipeline)
    if configured_version != default_version:
        return configured_version
    activated_version = _persisted_activation_version(card_id, pipeline)
    return activated_version or configured_version


def _persisted_activation_version(card_id, pipeline):
    """Resolve only explicitly marked audited activations; fail closed otherwise."""
    if pipeline != KANJI_TO_HIRAGANA:
        return None
    try:
        from django.conf import settings
        from django.db import DatabaseError
        from api.models import DistractorGenerationJob

        if not getattr(settings, 'K2H_PERSISTED_ACTIVATION_ENABLED', False):
            return None
        now = time.monotonic()
        cached = _persisted_activation_cache.get(card_id)
        if cached is not None and now - cached[0] < PERSISTED_ACTIVATION_CACHE_SECONDS:
            return cached[1]
        activated = DistractorGenerationJob.objects.filter(
            card_id=card_id,
            pipeline=pipeline,
            algorithm_version=VNEXT_CANARY_VERSIONS[pipeline],
            status=DistractorGenerationJob.Status.SUCCEEDED,
            reason_code=DistractorGenerationJob.ReasonCode.AUDITED_CORPUS_ACTIVATED,
        ).exists()
    except (DatabaseError, RuntimeError):
        return None
    version = VNEXT_CANARY_VERSIONS[pipeline] if activated else None
    _persisted_activation_cache[card_id] = (time.monotonic(), version)
    return version


def clear_persisted_activation_cache(card_ids=None):
    if card_ids is None:
        _persisted_activation_cache.clear()
        return
    for card_id in card_ids:
        _persisted_activation_cache.pop(int(card_id), None)


def configured_routing_context():
    """Build the server-side, AI-off routing policy from validated settings."""
    try:
        from django.conf import settings

        configured = getattr(settings, 'DISTRACTOR_VNEXT_CANARY_ROUTING', {})
    except Exception:
        configured = {}
    if not isinstance(configured, dict) or not configured:
        return CanaryExecutionContext.default()
    raw_k2h_ids = configured.get('k2h_card_ids', [])
    raw_h2k_ids = configured.get('h2k_card_ids', [])
    if (
        not isinstance(raw_k2h_ids, list)
        or not isinstance(raw_h2k_ids, list)
        or any(
            isinstance(value, bool) or not isinstance(value, int) or value <= 0
            for value in [*raw_k2h_ids, *raw_h2k_ids]
        )
    ):
        return CanaryExecutionContext.default()
    try:
        run_id = str(configured['run_id']).strip()
        k2h_ids = set(raw_k2h_ids)
        h2k_ids = set(raw_h2k_ids)
    except (KeyError, TypeError, ValueError):
        return CanaryExecutionContext.default()
    if (
        not run_id
        or len(k2h_ids) != len(raw_k2h_ids)
        or len(h2k_ids) != len(raw_h2k_ids)
    ):
        return CanaryExecutionContext.default()
    return CanaryExecutionContext.canary(
        run_id=run_id,
        allowed_targets={
            *((card_id, KANJI_TO_HIRAGANA) for card_id in k2h_ids),
            *((card_id, HIRAGANA_TO_KANJI) for card_id in h2k_ids),
        },
        version_overrides=VNEXT_CANARY_VERSIONS,
        ai_enabled=False,
        provider_allowlist=(),
        dry_run=False,
    )


def validation_version_for(pipeline, algorithm_version):
    if pipeline == HIRAGANA_TO_KANJI:
        return str(algorithm_version).split(':')[-1]
    return str(algorithm_version)


def ranker_version_for(pipeline, algorithm_version):
    if pipeline == HIRAGANA_TO_KANJI:
        return str(algorithm_version).split(':')[0]
    return str(algorithm_version)


def mixed_version_routing_report(*, card_ids, k2h_canary_ids, h2k_canary_ids):
    card_ids = tuple(int(card_id) for card_id in card_ids)
    k2h_canary_ids = frozenset(int(card_id) for card_id in k2h_canary_ids)
    h2k_canary_ids = frozenset(int(card_id) for card_id in h2k_canary_ids)
    known_ids = frozenset(card_ids)
    conflicts = len((k2h_canary_ids | h2k_canary_ids) - known_ids)
    context = CanaryExecutionContext.canary(
        run_id='mixed-version-read-only-simulation',
        allowed_targets={
            *((card_id, KANJI_TO_HIRAGANA) for card_id in k2h_canary_ids),
            *((card_id, HIRAGANA_TO_KANJI) for card_id in h2k_canary_ids),
        },
        version_overrides=VNEXT_CANARY_VERSIONS,
        dry_run=True,
    )
    k2h = Counter(
        resolve_required_version(card_id, KANJI_TO_HIRAGANA, context)
        for card_id in card_ids
    )
    h2k = Counter(
        resolve_required_version(card_id, HIRAGANA_TO_KANJI, context)
        for card_id in card_ids
    )
    return {
        KANJI_TO_HIRAGANA: dict(sorted(k2h.items())),
        HIRAGANA_TO_KANJI: dict(sorted(h2k.items())),
        'learner_current': {
            KANJI_TO_HIRAGANA: len(card_ids),
            HIRAGANA_TO_KANJI: len(card_ids),
        },
        'non_canary_stale': 0,
        'routing_conflicts': conflicts,
    }
