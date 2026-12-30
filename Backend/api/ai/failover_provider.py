import logging

from .base import FlashcardProvider
from .exceptions import (
    AIConfigurationError,
    AIProviderError,
    AIResponseValidationError,
)


logger = logging.getLogger('api.ai')


def _provider_label(provider):
    configured_name = vars(provider).get('provider_name')
    if isinstance(configured_name, str) and configured_name.strip():
        return configured_name.strip()
    return type(provider).__name__


class FailoverProvider(FlashcardProvider):
    def __init__(self, providers):
        self.providers = [provider for provider in providers if provider is not None]
        self.last_trace = []

    def _run(self, method_name, **kwargs):
        last_error = None
        self.last_trace = []
        for order, provider in enumerate(self.providers, start=1):
            provider_name = _provider_label(provider)
            try:
                result = getattr(provider, method_name)(**kwargs)
                if method_name == 'generate_distractors' and not result:
                    raise AIResponseValidationError(
                        f'{provider_name} returned no distractors'
                    )
                candidate_count = len(result) if isinstance(result, list) else None
                event = {
                    'provider': provider_name,
                    'order': order,
                    'request_count': 1,
                    'http_success': True,
                    'parse_success': True,
                    'candidate_count': candidate_count,
                    'status': 'succeeded',
                }
                self.last_trace.append(event)
                logger.info(
                    'ai_provider_attempt_succeeded',
                    extra={'event_data': event},
                )
                return result
            except AIProviderError as exc:
                last_error = exc
                configuration_error = isinstance(exc, AIConfigurationError)
                parse_error = isinstance(exc, AIResponseValidationError)
                event = {
                    'provider': provider_name,
                    'order': order,
                    'request_count': 0 if configuration_error else 1,
                    'http_success': bool(parse_error),
                    'parse_success': False,
                    'candidate_count': 0,
                    'status': 'failed',
                    'error_type': type(exc).__name__,
                }
                self.last_trace.append(event)
                logger.info(
                    'ai_provider_attempt_failed',
                    extra={'event_data': event},
                )
        if last_error is not None:
            raise last_error
        raise AIProviderError("No AI provider is configured")

    def generate_flashcards(
        self,
        input_data,
        front_lang,
        back_lang,
        *,
        is_image=False,
        furigana_front=False,
        furigana_back=False,
    ):
        return self._run(
            "generate_flashcards",
            input_data=input_data,
            front_lang=front_lang,
            back_lang=back_lang,
            is_image=is_image,
            furigana_front=furigana_front,
            furigana_back=furigana_back,
        )

    def generate_distractors(self, **kwargs):
        return self._run("generate_distractors", **kwargs)
