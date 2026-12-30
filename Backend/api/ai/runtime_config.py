"""Safe runtime model configuration shared by AI providers and Admin Console."""

import re

from django.conf import settings
from django.db import DatabaseError

from api.models import AIConfiguration


MODEL_DEFINITIONS = (
    ('xkiro', 'Xkiro', 'text', 'text', 'XKIRO_MODEL'),
    ('xkiro', 'Xkiro', 'vision', 'vision', 'XKIRO_VISION_MODEL'),
    ('xkiro', 'Xkiro', 'distractor', 'distractor', 'XKIRO_DISTRACTOR_MODEL'),
    ('nvidia', 'NVIDIA', 'text', 'text', 'NVIDIA_MODEL'),
    ('nvidia', 'NVIDIA', 'vision', 'vision', 'NVIDIA_VISION_MODEL'),
    ('nvidia', 'NVIDIA', 'distractor', 'distractor', 'NVIDIA_DISTRACTOR_MODEL'),
    ('huggingface', 'Hugging Face', 'text', 'text', 'HUGGINGFACE_TEXT_MODEL'),
    ('huggingface', 'Hugging Face', 'vision', 'vision', 'HUGGINGFACE_VISION_MODEL'),
    ('huggingface', 'Hugging Face', 'distractor', 'distractor', 'HUGGINGFACE_DISTRACTOR_MODEL'),
    ('ollama', 'Ollama', 'fast', 'text', 'OLLAMA_FAST_MODEL'),
    ('ollama', 'Ollama', 'quality', 'text', 'OLLAMA_QUALITY_MODEL'),
    ('ollama', 'Ollama', 'distractor', 'distractor', 'DISTRACTOR_MODEL'),
    ('ollama', 'Ollama', 'answer_match', 'answer_match', 'ANSWER_MATCH_AI_MODEL'),
)

MODEL_SLOTS = {
    provider: {slot for item_provider, _, slot, _, _ in MODEL_DEFINITIONS if item_provider == provider}
    for provider, *_ in MODEL_DEFINITIONS
}
MODEL_PATTERN = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,199}$')


def _canonical_provider(provider):
    value = str(provider or '').strip().lower()
    if value in {'hf', 'hugging_face'}:
        return 'huggingface'
    if value in {'deepseek', 'deepseek-v4-pro'}:
        return 'xkiro'
    return value


def load_model_overrides():
    """Read persisted model overrides; environment settings remain the fallback."""
    try:
        config = AIConfiguration.objects.filter(singleton=True).only('model_overrides').first()
    except (AssertionError, DatabaseError, RuntimeError):
        # Provider unit tests and first boot can run before the optional row exists.
        return {}
    overrides = config.model_overrides if config else {}
    return overrides if isinstance(overrides, dict) else {}


def model_override(overrides, provider, slot):
    provider_overrides = overrides.get(_canonical_provider(provider), {})
    if not isinstance(provider_overrides, dict):
        return None
    value = provider_overrides.get(slot)
    return value.strip() if isinstance(value, str) and value.strip() else None


def effective_model(provider, slot, *, overrides=None, setting_name=None):
    overrides = load_model_overrides() if overrides is None else overrides
    override = model_override(overrides, provider, slot)
    if override:
        return override
    return str(getattr(settings, setting_name, '') or '') if setting_name else ''


def validate_model_override_patch(value):
    """Validate a partial provider/slot map; null or blank removes an override."""
    if not isinstance(value, dict):
        raise ValueError('models phải là một object.')

    normalized = {}
    for raw_provider, raw_slots in value.items():
        provider = _canonical_provider(raw_provider)
        if provider not in MODEL_SLOTS or not isinstance(raw_slots, dict):
            raise ValueError('Provider hoặc cấu hình model không hợp lệ.')
        normalized_slots = {}
        for slot, raw_model in raw_slots.items():
            if slot not in MODEL_SLOTS[provider]:
                raise ValueError('Vị trí model không hợp lệ.')
            if raw_model is None or (isinstance(raw_model, str) and not raw_model.strip()):
                normalized_slots[slot] = None
                continue
            if not isinstance(raw_model, str):
                raise ValueError('Model phải là chuỗi.')
            model = raw_model.strip()
            if not MODEL_PATTERN.fullmatch(model):
                raise ValueError('Tên model không hợp lệ.')
            normalized_slots[slot] = model
        if normalized_slots:
            normalized[provider] = normalized_slots
    return normalized


def merge_model_overrides(current, patch):
    merged = {
        provider: dict(slots)
        for provider, slots in (current or {}).items()
        if provider in MODEL_SLOTS and isinstance(slots, dict)
    }
    for provider, slots in patch.items():
        target = merged.setdefault(provider, {})
        for slot, model in slots.items():
            if model is None:
                target.pop(slot, None)
            else:
                target[slot] = model
        if not target:
            merged.pop(provider, None)
    return merged


def configured_provider(provider):
    provider = _canonical_provider(provider)
    if provider == 'xkiro':
        return bool(getattr(settings, 'XKIRO_API_KEY', ''))
    if provider == 'nvidia':
        return bool(getattr(settings, 'NVIDIA_API_KEY', ''))
    if provider == 'huggingface':
        return bool(getattr(settings, 'HUGGINGFACE_API_KEY', ''))
    if provider == 'ollama':
        return bool(getattr(settings, 'OLLAMA_BASE_URL', ''))
    return False


def model_snapshot(overrides=None):
    overrides = load_model_overrides() if overrides is None else overrides
    rows = []
    for provider, label, slot, task, setting_name in MODEL_DEFINITIONS:
        environment_model = str(getattr(settings, setting_name, '') or '')
        override = model_override(overrides, provider, slot)
        rows.append({
            'provider': provider,
            'provider_label': label,
            'task': task,
            'slot': slot,
            'effective_model': override or environment_model,
            'environment_model': environment_model,
            'override_model': override,
            'source': 'admin' if override else 'environment',
            'configured': configured_provider(provider),
        })
    return rows


def provider_model_map(overrides=None):
    overrides = load_model_overrides() if overrides is None else overrides
    result = {}
    for provider, _, slot, _, setting_name in MODEL_DEFINITIONS:
        result.setdefault(provider, {})[slot] = effective_model(
            provider, slot, overrides=overrides, setting_name=setting_name,
        )
    return result
