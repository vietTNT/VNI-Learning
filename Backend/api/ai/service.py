from time import perf_counter

from django.conf import settings

from .exceptions import AIProviderError, UnsupportedAIProvider
from .failover_provider import FailoverProvider
from .ollama_provider import OllamaProvider
from .openai_compatible_provider import OpenAICompatibleProvider
from .runtime_config import load_model_overrides, provider_model_map
from .xkiro_provider import XkiroProvider
from api.mongo_observability import record_flashcard_generation


def _provider_label(provider):
    configured_name = vars(provider).get("provider_name")
    if isinstance(configured_name, str) and configured_name.strip():
        return configured_name.strip()
    return type(provider).__name__


def _input_character_count(input_data):
    return len(input_data) if isinstance(input_data, str) else 0


def _provider_from_name(provider_name, *, model_tier=None, model_overrides=None):
    selected = provider_name.strip().lower()
    model_overrides = model_overrides or {}
    if selected in {"xkiro", "deepseek", "deepseek-v4-pro"}:
        return XkiroProvider(
            model_name=model_overrides.get("text"),
            vision_model=model_overrides.get("vision"),
            distractor_model=model_overrides.get("distractor"),
        )
    if selected == "nvidia":
        return OpenAICompatibleProvider(
            provider_name="NVIDIA",
            api_key=settings.NVIDIA_API_KEY,
            base_url=settings.NVIDIA_BASE_URL,
            model_name=model_overrides.get("text", settings.NVIDIA_MODEL),
            vision_model=model_overrides.get("vision", settings.NVIDIA_VISION_MODEL),
            distractor_model=model_overrides.get("distractor", settings.NVIDIA_DISTRACTOR_MODEL),
            timeout=settings.NVIDIA_TIMEOUT_SECONDS,
            max_tokens=settings.NVIDIA_MAX_TOKENS,
            temperature=settings.NVIDIA_TEMPERATURE,
        )
    if selected in {"huggingface", "hf"}:
        return OpenAICompatibleProvider(
            provider_name="Hugging Face",
            api_key=settings.HUGGINGFACE_API_KEY,
            base_url=settings.HUGGINGFACE_BASE_URL,
            model_name=model_overrides.get("text", settings.HUGGINGFACE_TEXT_MODEL),
            vision_model=model_overrides.get("vision", settings.HUGGINGFACE_VISION_MODEL),
            distractor_model=model_overrides.get("distractor", settings.HUGGINGFACE_DISTRACTOR_MODEL),
            timeout=settings.HUGGINGFACE_TIMEOUT_SECONDS,
            max_tokens=settings.HUGGINGFACE_MAX_TOKENS,
            temperature=settings.HUGGINGFACE_TEMPERATURE,
        )
    if selected in {"fast", "quality"}:
        return OllamaProvider(model_tier=selected, model_overrides=model_overrides)
    if selected in {"ollama", "local-only"}:
        return OllamaProvider(
            model_tier=model_tier or settings.OLLAMA_MODEL_TIER,
            model_overrides=model_overrides,
        )
    raise UnsupportedAIProvider(f"Unsupported AI provider: {selected}")


def get_provider(provider_name=None, *, model_tier=None, task="text"):
    selected = (provider_name or settings.AI_PROVIDER).strip().lower()
    runtime_overrides = load_model_overrides()

    def build(name, *, extra=None, tier=None):
        canonical = {
            "hf": "huggingface",
            "deepseek": "xkiro",
            "deepseek-v4-pro": "xkiro",
        }.get(name.strip().lower(), name.strip().lower())
        overrides = dict(runtime_overrides.get(canonical, {}))
        overrides.update(extra or {})
        return _provider_from_name(
            name,
            model_tier=tier or model_tier,
            model_overrides=overrides,
        )

    # Keep the legacy hybrid name as a local-only compatibility alias. There
    # is no remote fallback behind it.
    if selected == 'hybrid':
        return build('ollama', tier=model_tier or settings.OLLAMA_MODEL_TIER)
    if selected in {"failover", "multi", "auto"}:
        order_setting = {
            "vision": settings.AI_VISION_PROVIDER_ORDER,
            "distractor": settings.AI_DISTRACTOR_PROVIDER_ORDER,
        }.get(task, settings.AI_TEXT_PROVIDER_ORDER)
        return FailoverProvider(
            provider
            for name in order_setting
            for provider in (
                [build(name)]
                + (
                    [build(
                        name,
                        extra={
                            "vision": settings.NVIDIA_VISION_FALLBACK_MODEL,
                        },
                    )]
                    if task == "vision"
                    and name == "nvidia"
                    and settings.NVIDIA_VISION_FALLBACK_MODEL != settings.NVIDIA_VISION_MODEL
                    else []
                )
                + (
                    [build(
                        name,
                        extra={"text": settings.HUGGINGFACE_TEXT_FALLBACK_MODEL},
                    )]
                    if task == "text"
                    and name in {"huggingface", "hf"}
                    and settings.HUGGINGFACE_TEXT_FALLBACK_MODEL != settings.HUGGINGFACE_TEXT_MODEL
                    else []
                )
                + (
                    [build(
                        name,
                        extra={
                            "distractor": settings.HUGGINGFACE_DISTRACTOR_FALLBACK_MODEL,
                        },
                    )]
                    if task == "distractor"
                    and name in {"huggingface", "hf"}
                    and settings.HUGGINGFACE_DISTRACTOR_FALLBACK_MODEL != settings.HUGGINGFACE_DISTRACTOR_MODEL
                    else []
                )
            )
        )
    return build(selected)


def get_provider_for_user(user, provider_name=None, *, model_tier=None):
    """Return a configured provider without user-specific secret overrides."""
    return get_provider(provider_name, model_tier=model_tier)


def get_ai_health(*, include_runtime_config=False):
    provider_name = settings.AI_PROVIDER.strip().lower()
    # The public health endpoint keeps the environment view. Admin Console
    # uses its own staff-protected snapshot for persisted overrides.
    models = provider_model_map(load_model_overrides() if include_runtime_config else {})
    health = {"provider": provider_name}
    if provider_name in {"failover", "multi", "auto"}:
        health["providers"] = {
            "xkiro": {
                "configured": bool(settings.XKIRO_API_KEY),
                "models": {key: models['xkiro'][key] for key in ('text', 'vision', 'distractor')},
            },
            "nvidia": {
                "configured": bool(settings.NVIDIA_API_KEY),
                "models": {key: models['nvidia'][key] for key in ('text', 'vision', 'distractor')},
            },
            "huggingface": {
                "configured": bool(settings.HUGGINGFACE_API_KEY),
                "models": {key: models['huggingface'][key] for key in ('text', 'vision', 'distractor')},
            },
        }
        health["order"] = {
            "text": settings.AI_TEXT_PROVIDER_ORDER,
            "vision": settings.AI_VISION_PROVIDER_ORDER,
            "distractor": settings.AI_DISTRACTOR_PROVIDER_ORDER,
        }
        return health
    if provider_name in {"xkiro", "deepseek", "deepseek-v4-pro"}:
        health["configured"] = bool(settings.XKIRO_API_KEY)
        health["models"] = {key: models['xkiro'][key] for key in ('text', 'vision', 'distractor')}
        return health
    if provider_name in {"nvidia", "huggingface", "hf"}:
        canonical = 'huggingface' if provider_name in {'huggingface', 'hf'} else provider_name
        health["configured"] = bool(getattr(settings, f'{canonical.upper()}_API_KEY', ''))
        health["models"] = {key: models[canonical][key] for key in ('text', 'vision', 'distractor')}
        return health
    try:
        health["models"] = {
            "text": models['ollama'][settings.OLLAMA_MODEL_TIER],
            "distractor": models['ollama']['distractor'],
            "answer_match": models['ollama']['answer_match'],
        }
        health["ollama"] = OllamaProvider(
            model_tier=settings.OLLAMA_MODEL_TIER,
            model_overrides=(load_model_overrides() if include_runtime_config else {}).get('ollama', {}),
        ).health()
    except AIProviderError:
        health["ollama"] = {"available": False}
    return health


def generate_flashcards(
    input_data,
    front_lang,
    back_lang,
    *,
    is_image=False,
    furigana_front=False,
    furigana_back=False,
    provider=None,
):
    selected_provider = provider or get_provider(
        task="vision" if is_image else "text"
    )
    started_at = perf_counter()
    event_kwargs = {
        "provider_name": _provider_label(selected_provider),
        "input_characters": _input_character_count(input_data),
        "front_lang": front_lang,
        "back_lang": back_lang,
        "is_image": is_image,
        "furigana_front": furigana_front,
        "furigana_back": furigana_back,
    }
    try:
        cards = selected_provider.generate_flashcards(
            input_data,
            front_lang,
            back_lang,
            is_image=is_image,
            furigana_front=furigana_front,
            furigana_back=furigana_back,
        )
    except Exception as exc:
        record_flashcard_generation(
            **event_kwargs,
            status="failed",
            error_type=type(exc).__name__,
            elapsed_ms=int((perf_counter() - started_at) * 1000),
            provider_trace=getattr(selected_provider, "last_trace", None),
        )
        raise

    record_flashcard_generation(
        **event_kwargs,
        card_count=len(cards) if isinstance(cards, list) else 0,
        elapsed_ms=int((perf_counter() - started_at) * 1000),
        provider_trace=getattr(selected_provider, "last_trace", None),
    )
    return cards
