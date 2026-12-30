import os
from datetime import timedelta

from django.core.exceptions import ImproperlyConfigured

from .settings import *  # noqa: F403


DEBUG = False

if not os.getenv('SECRET_KEY'):
    raise ImproperlyConfigured('SECRET_KEY is required in production')
if not ALLOWED_HOSTS:  # noqa: F405
    raise ImproperlyConfigured('ALLOWED_HOSTS is required in production')
if (
    DATABASES['default']['ENGINE']
    in {'django.db.backends.mysql', 'django.db.backends.postgresql'}
    and not DATABASES['default']['PASSWORD']
):  # noqa: F405
    raise ImproperlyConfigured(
        'A database password is required for MySQL or PostgreSQL in production'
    )

if ON_RENDER:  # noqa: F405
    if DB_ENGINE != POSTGRESQL_ENGINE or CLOUD_SQL_CONNECTION_NAME:  # noqa: F405
        raise ImproperlyConfigured('Render requires PostgreSQL over TCP without INSTANCE_CONNECTION_NAME')
    for _name in ('PGHOST', 'PGUSER', 'PGDATABASE', 'PGPASSWORD'):
        if not os.getenv(_name, '').strip():
            raise ImproperlyConfigured(f'{_name} is required on Render')
    if DATABASES['default']['PORT'] != '5432':  # noqa: F405
        raise ImproperlyConfigured('Use Supabase Session Pooler port 5432')
    _options = DATABASES['default'].setdefault('OPTIONS', {})  # noqa: F405
    if _options.setdefault('sslmode', 'require') not in {'require', 'verify-ca', 'verify-full'}:
        raise ImproperlyConfigured('Render requires a TLS connection to PostgreSQL')
    _options['connect_timeout'] = 10
    # Never log OTPs or verification links when no delivery service is configured.
    EMAIL_BACKEND = os.getenv('EMAIL_BACKEND', 'django.core.mail.backends.dummy.EmailBackend')
    if REQUIRE_EMAIL_VERIFICATION and EMAIL_BACKEND == 'django.core.mail.backends.dummy.EmailBackend':  # noqa: F405
        raise ImproperlyConfigured('Configure EMAIL_BACKEND before requiring verification')

_use_supabase = ON_RENDER or bool(os.getenv('SUPABASE_S3_ENDPOINT'))  # noqa: F405
GS_BUCKET_NAME = os.getenv('GS_BUCKET_NAME', '').strip()
GS_PROJECT_ID = os.getenv('GS_PROJECT_ID', '').strip()
GS_SA_EMAIL = os.getenv('GS_SA_EMAIL', '').strip()
if not _use_supabase and not GS_BUCKET_NAME:
    raise ImproperlyConfigured('GS_BUCKET_NAME is required in production')

_REMOTE_AI_MODES = frozenset({
    'failover', 'multi', 'auto', 'xkiro', 'deepseek', 'deepseek-v4-pro',
    'nvidia', 'huggingface', 'hf',
})
_REMOTE_AI_KEYS = {
    'xkiro': ('XKIRO_API_KEY', XKIRO_API_KEY),  # noqa: F405
    'nvidia': ('NVIDIA_API_KEY', NVIDIA_API_KEY),  # noqa: F405
    'huggingface': ('HUGGINGFACE_API_KEY', HUGGINGFACE_API_KEY),  # noqa: F405
}


def _canonical_provider(provider):
    return {
        'deepseek': 'xkiro',
        'deepseek-v4-pro': 'xkiro',
        'hf': 'huggingface',
    }.get(str(provider or '').strip().lower(), str(provider or '').strip().lower())


def _require_explicit_provider_key(setting_name, mode):
    provider = _canonical_provider(mode)
    if provider in _REMOTE_AI_KEYS and not _REMOTE_AI_KEYS[provider][1]:
        key_name = _REMOTE_AI_KEYS[provider][0]
        raise ImproperlyConfigured(f'{key_name} is required for {setting_name}={mode}')


def _require_configured_order(setting_name, provider_order):
    if not any(
        _REMOTE_AI_KEYS.get(_canonical_provider(provider), ('', ''))[1]
        for provider in provider_order
    ):
        raise ImproperlyConfigured(
            f'{setting_name} must include a configured remote provider'
        )


if (
    AI_PROVIDER not in _REMOTE_AI_MODES  # noqa: F405
    or LOCAL_AI_PROVIDER not in _REMOTE_AI_MODES  # noqa: F405
    or DISTRACTOR_SOURCE not in _REMOTE_AI_MODES  # noqa: F405
    or ANSWER_MATCH_AI_ENABLED  # noqa: F405
):
    raise ImproperlyConfigured(
        'Remote AI providers are required in production; Ollama and local AI modes are disabled'
    )
if not any((XKIRO_API_KEY, NVIDIA_API_KEY, HUGGINGFACE_API_KEY)):  # noqa: F405
    raise ImproperlyConfigured(
        'At least one remote AI API key is required in production'
    )

for _setting_name, _mode in (
    ('AI_PROVIDER', AI_PROVIDER),  # noqa: F405
    ('LOCAL_AI_PROVIDER', LOCAL_AI_PROVIDER),  # noqa: F405
    ('DISTRACTOR_SOURCE', DISTRACTOR_SOURCE),  # noqa: F405
):
    if _mode not in {'failover', 'multi', 'auto'}:
        _require_explicit_provider_key(_setting_name, _mode)

if AI_PROVIDER in {'failover', 'multi', 'auto'}:  # noqa: F405
    _require_configured_order('AI_TEXT_PROVIDER_ORDER', AI_TEXT_PROVIDER_ORDER)  # noqa: F405
    _require_configured_order('AI_VISION_PROVIDER_ORDER', AI_VISION_PROVIDER_ORDER)  # noqa: F405
    _require_configured_order('AI_DISTRACTOR_PROVIDER_ORDER', AI_DISTRACTOR_PROVIDER_ORDER)  # noqa: F405
if LOCAL_AI_PROVIDER in {'failover', 'multi', 'auto'}:  # noqa: F405
    _require_configured_order('AI_TEXT_PROVIDER_ORDER', AI_TEXT_PROVIDER_ORDER)  # noqa: F405
    _require_configured_order('AI_VISION_PROVIDER_ORDER', AI_VISION_PROVIDER_ORDER)  # noqa: F405
if DISTRACTOR_SOURCE in {'failover', 'multi', 'auto'}:  # noqa: F405
    _require_configured_order('AI_DISTRACTOR_PROVIDER_ORDER', AI_DISTRACTOR_PROVIDER_ORDER)  # noqa: F405


def _gcs_options(location):
    options = {
        'bucket_name': GS_BUCKET_NAME,
        'location': location,
        'default_acl': None,
        'querystring_auth': True,
        'iam_sign_blob': True,
        'expiration': timedelta(hours=1),
        'file_overwrite': False,
        'max_memory_size': 5 * 1024 * 1024,
    }
    if GS_PROJECT_ID:
        options['project_id'] = GS_PROJECT_ID
    if GS_SA_EMAIL:
        options['sa_email'] = GS_SA_EMAIL
    return options


def _media_storage(location):
    if _use_supabase:
        from .supabase_storage import storage_config

        return storage_config(location)
    return {
        'BACKEND': 'storages.backends.gcloud.GoogleCloudStorage',
        'OPTIONS': _gcs_options(location),
    }


STORAGES = {
    'default': _media_storage('media'),
    'private_media': _media_storage('private'),
    'staticfiles': {
        'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage',
    },
}

_security_middleware = 'django.middleware.security.SecurityMiddleware'
_whitenoise_middleware = 'whitenoise.middleware.WhiteNoiseMiddleware'
if _whitenoise_middleware not in MIDDLEWARE:  # noqa: F405
    MIDDLEWARE.insert(MIDDLEWARE.index(_security_middleware) + 1, _whitenoise_middleware)  # noqa: F405

WHITENOISE_KEEP_ONLY_HASHED_FILES = True
WHITENOISE_MAX_AGE = 31536000

SECURE_SSL_REDIRECT = True
# The hosting proxy terminates TLS.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'
X_FRAME_OPTIONS = 'DENY'
SECURE_HSTS_SECONDS = int(os.getenv('SECURE_HSTS_SECONDS', '31536000'))
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
