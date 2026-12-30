class AIProviderError(Exception):
    """Base exception for provider failures safe to handle at the API boundary."""


class AIConfigurationError(AIProviderError):
    """Raised when the selected provider is not configured."""


class AIProviderTimeout(AIProviderError):
    """Raised when the provider exceeds its configured timeout."""


class AIProviderConnectionError(AIProviderError):
    """Raised when a provider cannot be reached."""


class AIModelNotFound(AIProviderError):
    """Raised when the configured local model is unavailable."""


class AIResponseValidationError(AIProviderError):
    """Raised when provider output cannot be normalized to flashcards."""


class UnsupportedAIProvider(AIConfigurationError):
    """Raised when AI_PROVIDER does not identify a registered provider."""
