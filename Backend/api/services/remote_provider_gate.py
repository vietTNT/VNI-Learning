from collections import Counter
from urllib import request as urllib_request

import requests


_active_gate = None


class RemoteProviderGateViolation(RuntimeError):
    def __init__(self, *, kind, target):
        self.kind = kind
        self.target = target
        super().__init__(f'{kind} attempt blocked: {target}')


def record_ai_provider_call(target):
    if _active_gate is not None:
        _active_gate.block_ai_provider(target)


class RemoteProviderGate:
    """Measure and fail closed on AI-provider or HTTP calls in a local pipeline."""

    def __init__(self):
        self._counts = Counter()
        self._originals = []

    @property
    def ai_provider_calls(self):
        return self._counts['ai_provider_calls']

    @property
    def runtime_network_calls(self):
        return self._counts['runtime_network_calls']

    def snapshot(self, *, checkpoint, batch):
        return {
            'checkpoint': checkpoint,
            'batch': batch,
            'ai_provider_calls': self.ai_provider_calls,
            'runtime_network_calls': self.runtime_network_calls,
        }

    def __enter__(self):
        global _active_gate
        if _active_gate is not None:
            raise RuntimeError('RemoteProviderGate cannot be nested.')
        _active_gate = self
        self._patch(requests.sessions.Session, 'request', self._requests_blocker())
        self._patch(urllib_request, 'urlopen', self._blocked_urlopen_call)
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        global _active_gate
        for owner, name, original in reversed(self._originals):
            setattr(owner, name, original)
        self._originals.clear()
        _active_gate = None
        return False

    def _patch(self, owner, name, replacement):
        self._originals.append((owner, name, getattr(owner, name)))
        setattr(owner, name, replacement)

    def block_ai_provider(self, target):
        self._counts['ai_provider_calls'] += 1
        raise RemoteProviderGateViolation(kind='ai_provider', target=target)

    def _requests_blocker(self):
        def blocked(session, method, url, *args, **kwargs):
            del session, args, kwargs
            self._counts['runtime_network_calls'] += 1
            raise RemoteProviderGateViolation(
                kind='runtime_network',
                target=f'{method} {url}',
            )

        return blocked

    def _blocked_urlopen_call(self, url, *args, **kwargs):
        del args, kwargs
        self._counts['runtime_network_calls'] += 1
        raise RemoteProviderGateViolation(
            kind='runtime_network',
            target=str(getattr(url, 'full_url', url)),
        )
