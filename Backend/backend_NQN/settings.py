
import json
import os
from pathlib import Path

from dotenv import load_dotenv

from .environment import env_bool, env_list

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent
POSTGRES_LOCAL_ENV = BASE_DIR / '.env.postgres.local'
ON_RENDER = os.getenv('RENDER') == 'true'
if not ON_RENDER and os.getenv('DJANGO_ENV') != 'production':
    load_dotenv(BASE_DIR / '.env')
_use_local_postgres = (
    not ON_RENDER and os.getenv('DJANGO_ENV') != 'production' and POSTGRES_LOCAL_ENV.exists()
)
if _use_local_postgres:
    load_dotenv(POSTGRES_LOCAL_ENV, override=True)


# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/6.0/howto/deployment/checklist/

SECRET_KEY = os.getenv('SECRET_KEY', 'unsafe-development-only-key')
DEBUG = env_bool('DEBUG', default=False)

ALLOWED_HOSTS = env_list('ALLOWED_HOSTS')
if ON_RENDER and (render_host := os.getenv('RENDER_EXTERNAL_HOSTNAME', '').strip()):
    ALLOWED_HOSTS.append(render_host)


# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'rest_framework_simplejwt.token_blacklist',
    'corsheaders',
    'api',
]

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'api.middleware.RequestLogMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'backend_NQN.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'backend_NQN.wsgi.application'


# Database
# https://docs.djangoproject.com/en/6.0/ref/settings/#databases
POSTGRESQL_ENGINE = 'django.db.backends.postgresql'
MYSQL_ENGINE = 'django.db.backends.mysql'
_postgres_local_configured = (
    _use_local_postgres and bool(os.getenv('PGDATABASE', '').strip())
)
DB_ENGINE = os.getenv(
    'DB_ENGINE',
    POSTGRESQL_ENGINE if ON_RENDER or _postgres_local_configured else MYSQL_ENGINE,
).strip()


def _database_value(postgres_name, generic_name, default):
    if DB_ENGINE == POSTGRESQL_ENGINE:
        return os.getenv(postgres_name, os.getenv(generic_name, default))
    return os.getenv(generic_name, default)


DATABASES = {
    'default': {
        'ENGINE': DB_ENGINE,
        'NAME': _database_value('PGDATABASE', 'DB_NAME', 'vni_learning'),
        'USER': _database_value('PGUSER', 'DB_USER', 'postgres'),
        'PASSWORD': _database_value('PGPASSWORD', 'DB_PASSWORD', ''),
        'HOST': _database_value('PGHOST', 'DB_HOST', '127.0.0.1'),
        'PORT': _database_value(
            'PGPORT',
            'DB_PORT',
            '5432' if DB_ENGINE == POSTGRESQL_ENGINE else '3306',
        ),
        # Reuse the database connection between requests while still checking
        # stale connections before Django uses them again.
        'CONN_MAX_AGE': int(os.getenv('DB_CONN_MAX_AGE', '0' if ON_RENDER else '60')),
        'CONN_HEALTH_CHECKS': True,
    }
}

CLOUD_SQL_CONNECTION_NAME = os.getenv('INSTANCE_CONNECTION_NAME', '').strip()
if DB_ENGINE == POSTGRESQL_ENGINE and CLOUD_SQL_CONNECTION_NAME:
    DATABASES['default']['HOST'] = f'/cloudsql/{CLOUD_SQL_CONNECTION_NAME}'
    DATABASES['default']['PORT'] = ''

if (
    DB_ENGINE == POSTGRESQL_ENGINE
    and not CLOUD_SQL_CONNECTION_NAME
    and os.getenv('PGSSLMODE', '').strip()
):
    DATABASES['default']['OPTIONS'] = {
        'sslmode': os.getenv('PGSSLMODE').strip(),
    }

# Password validation
# https://docs.djangoproject.com/en/6.0/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'api.authentication.PasswordAwareJWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.AllowAny', # Mặc định mở, nhưng ta sẽ khóa từng cái sau
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': int(os.getenv('API_PAGE_SIZE', '12')),
    'DEFAULT_THROTTLE_CLASSES': (
        'rest_framework.throttling.AnonRateThrottle',
        'rest_framework.throttling.UserRateThrottle',
    ),
    'DEFAULT_THROTTLE_RATES': {
        'anon': os.getenv('ANON_RATE_LIMIT', '60/min'),
        'user': os.getenv('USER_RATE_LIMIT', '600/hour'),
        'ai': os.getenv('AI_RATE_LIMIT', '10/hour'),
        'verification_link': os.getenv('EMAIL_VERIFICATION_LINK_RATE_LIMIT', '20/min'),
        'verification_resend': os.getenv('EMAIL_VERIFICATION_RATE_LIMIT', '3/hour'),
        'account_security': os.getenv('ACCOUNT_SECURITY_RATE_LIMIT', '10/hour'),
        'otp': os.getenv('OTP_RATE_LIMIT', '10/hour'),
    },
}
BULK_IMPORT_MAX_CARDS = int(os.getenv('BULK_IMPORT_MAX_CARDS', '500'))
BULK_IMPORT_MAX_CHARACTERS = int(os.getenv('BULK_IMPORT_MAX_CHARACTERS', '100000'))
BULK_IMPORT_MAX_TERM_LENGTH = int(os.getenv('BULK_IMPORT_MAX_TERM_LENGTH', '255'))
BULK_IMPORT_MAX_READING_LENGTH = int(os.getenv('BULK_IMPORT_MAX_READING_LENGTH', '255'))
BULK_IMPORT_MAX_MEANING_LENGTH = int(os.getenv('BULK_IMPORT_MAX_MEANING_LENGTH', '2000'))
BULK_IMPORT_PREVIEW_LIMIT = int(os.getenv('BULK_IMPORT_PREVIEW_LIMIT', '100'))
# Internationalization
# https://docs.djangoproject.com/en/6.0/topics/i18n/

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'UTC'

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/6.0/howto/static-files/

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'
PRIVATE_MEDIA_ROOT = Path(os.getenv('PRIVATE_MEDIA_ROOT', BASE_DIR / 'private_media'))
BOOK_COVER_MAX_BYTES = int(os.getenv('BOOK_COVER_MAX_BYTES', str(5 * 1024 * 1024)))
BOOK_COVER_MAX_PIXELS = int(os.getenv('BOOK_COVER_MAX_PIXELS', '20000000'))
AUTH_USER_MODEL = 'api.User'
CORS_ALLOWED_ORIGINS = env_list('CORS_ALLOWED_ORIGINS')
CSRF_TRUSTED_ORIGINS = env_list('CSRF_TRUSTED_ORIGINS')
AI_PROVIDER = os.getenv('AI_PROVIDER', 'failover').strip().lower()
LOCAL_AI_PROVIDER = os.getenv('LOCAL_AI_PROVIDER', AI_PROVIDER).strip().lower()

_SUPPORTED_REMOTE_AI_PROVIDERS = frozenset({
    'xkiro', 'deepseek', 'deepseek-v4-pro', 'nvidia', 'huggingface', 'hf',
})


def _remote_provider_order(environment_name):
    configured = env_list(environment_name) or ['xkiro', 'nvidia', 'huggingface']
    return [
        provider.strip().lower()
        for provider in configured
        if provider.strip().lower() in _SUPPORTED_REMOTE_AI_PROVIDERS
    ]


AI_TEXT_PROVIDER_ORDER = _remote_provider_order('AI_TEXT_PROVIDER_ORDER')
AI_VISION_PROVIDER_ORDER = _remote_provider_order('AI_VISION_PROVIDER_ORDER')
AI_DISTRACTOR_PROVIDER_ORDER = _remote_provider_order('AI_DISTRACTOR_PROVIDER_ORDER')
AI_TIMEOUT_SECONDS = int(os.getenv('AI_TIMEOUT_SECONDS', '180'))
AI_MAX_CONCURRENT_REQUESTS = int(os.getenv('AI_MAX_CONCURRENT_REQUESTS', '2'))
AI_QUEUE_TIMEOUT_SECONDS = float(os.getenv('AI_QUEUE_TIMEOUT_SECONDS', '5'))
AI_RATE_LIMIT = os.getenv('AI_RATE_LIMIT', '10/hour')
AI_JOB_LEASE_SECONDS = int(os.getenv('AI_JOB_LEASE_SECONDS', '300'))
AI_JOB_MAX_ATTEMPTS = int(os.getenv('AI_JOB_MAX_ATTEMPTS', '3'))
# MongoDB is optional and only stores expiring, sanitized AI telemetry. The
# configured relational database remains the system of record.
MONGODB_AI_EVENTS_ENABLED = env_bool('MONGODB_AI_EVENTS_ENABLED', default=False)
MONGODB_URI = os.getenv('MONGODB_URI', '').strip()
MONGODB_DATABASE = os.getenv('MONGODB_DATABASE', 'flashcard_observability').strip()
MONGODB_AI_EVENT_COLLECTION = os.getenv(
    'MONGODB_AI_EVENT_COLLECTION', 'ai_generation_events'
).strip()
MONGODB_SERVER_SELECTION_TIMEOUT_MS = int(
    os.getenv('MONGODB_SERVER_SELECTION_TIMEOUT_MS', '1000')
)
MONGODB_AI_EVENT_TTL_SECONDS = int(
    os.getenv('MONGODB_AI_EVENT_TTL_SECONDS', str(90 * 24 * 60 * 60))
)
XKIRO_API_KEY = os.getenv('XKIRO_API_KEY', '')
XKIRO_BASE_URL = os.getenv('XKIRO_BASE_URL', 'https://api.xkiro.com/v1')
XKIRO_MODEL = os.getenv('XKIRO_MODEL', 'deepseek/deepseek-v4-flash')
XKIRO_VISION_MODEL = os.getenv('XKIRO_VISION_MODEL', 'xiaomi/mimo-v2.5:free')
XKIRO_DISTRACTOR_MODEL = os.getenv('XKIRO_DISTRACTOR_MODEL', 'deepseek/deepseek-v4-flash')
XKIRO_TIMEOUT_SECONDS = int(os.getenv('XKIRO_TIMEOUT_SECONDS', '60'))
XKIRO_MAX_TOKENS = int(os.getenv('XKIRO_MAX_TOKENS', '2048'))
XKIRO_TEMPERATURE = float(os.getenv('XKIRO_TEMPERATURE', '0.2'))
NVIDIA_API_KEY = os.getenv('NVIDIA_API_KEY', '')
NVIDIA_BASE_URL = os.getenv('NVIDIA_BASE_URL', 'https://integrate.api.nvidia.com/v1')
NVIDIA_MODEL = os.getenv('NVIDIA_MODEL', 'google/gemma-4-31b-it')
NVIDIA_VISION_MODEL = os.getenv('NVIDIA_VISION_MODEL', 'google/gemma-4-31b-it')
NVIDIA_VISION_FALLBACK_MODEL = os.getenv(
    'NVIDIA_VISION_FALLBACK_MODEL', 'nvidia/nemotron-nano-12b-v2-vl'
)
NVIDIA_DISTRACTOR_MODEL = os.getenv('NVIDIA_DISTRACTOR_MODEL', 'google/gemma-4-31b-it')
NVIDIA_TIMEOUT_SECONDS = int(os.getenv('NVIDIA_TIMEOUT_SECONDS', '20'))
NVIDIA_MAX_TOKENS = int(os.getenv('NVIDIA_MAX_TOKENS', '2048'))
NVIDIA_TEMPERATURE = float(os.getenv('NVIDIA_TEMPERATURE', '0.2'))
HUGGINGFACE_API_KEY = os.getenv('HUGGINGFACE_API_KEY', '')
HUGGINGFACE_BASE_URL = os.getenv(
    'HUGGINGFACE_BASE_URL', 'https://router.huggingface.co/v1'
)
HUGGINGFACE_TEXT_MODEL = os.getenv(
    'HUGGINGFACE_TEXT_MODEL', 'google/gemma-4-31B-it:fastest'
)
HUGGINGFACE_TEXT_FALLBACK_MODEL = os.getenv(
    'HUGGINGFACE_TEXT_FALLBACK_MODEL',
    'meta-llama/Llama-3.3-70B-Instruct:fastest',
)
HUGGINGFACE_VISION_MODEL = os.getenv(
    'HUGGINGFACE_VISION_MODEL', 'google/gemma-4-31B-it:fastest'
)
HUGGINGFACE_VISION_FALLBACK_MODEL = os.getenv(
    'HUGGINGFACE_VISION_FALLBACK_MODEL',
    'Qwen/Qwen3-VL-30B-A3B-Instruct:fastest',
)
HUGGINGFACE_DISTRACTOR_MODEL = os.getenv(
    'HUGGINGFACE_DISTRACTOR_MODEL',
    'meta-llama/Llama-3.3-70B-Instruct:fastest',
)
HUGGINGFACE_DISTRACTOR_FALLBACK_MODEL = os.getenv(
    'HUGGINGFACE_DISTRACTOR_FALLBACK_MODEL',
    'Qwen/Qwen3-32B:fastest',
)
HUGGINGFACE_TIMEOUT_SECONDS = int(os.getenv('HUGGINGFACE_TIMEOUT_SECONDS', '20'))
HUGGINGFACE_MAX_TOKENS = int(os.getenv('HUGGINGFACE_MAX_TOKENS', '2048'))
HUGGINGFACE_TEMPERATURE = float(os.getenv('HUGGINGFACE_TEMPERATURE', '0.2'))
GOOGLE_CLIENT_ID = os.getenv('GOOGLE_CLIENT_ID', '')
N2_DUNG_MORI_BOOK_ID = 'n2-dung-mori'
N2_BOOK_CREATOR_EMAIL = os.getenv(
    'N2_BOOK_CREATOR_EMAIL',
    '',
).strip().lower()
OLLAMA_BASE_URL = os.getenv('OLLAMA_BASE_URL', 'http://127.0.0.1:11434')
OLLAMA_FAST_MODEL = os.getenv('OLLAMA_FAST_MODEL', 'qwen3.5:4b')
OLLAMA_QUALITY_MODEL = os.getenv('OLLAMA_QUALITY_MODEL', 'qwen3.5:9b')
OLLAMA_MODEL_TIER = os.getenv('OLLAMA_MODEL_TIER', 'fast').strip().lower()
OLLAMA_NUM_CTX = int(os.getenv('OLLAMA_NUM_CTX', '8192'))
OLLAMA_TEMPERATURE = float(os.getenv('OLLAMA_TEMPERATURE', '0.2'))
OLLAMA_TIMEOUT_SECONDS = int(os.getenv('OLLAMA_TIMEOUT_SECONDS', '180'))
DISTRACTOR_SOURCE = os.getenv('DISTRACTOR_SOURCE', 'failover').strip().lower()
DISTRACTOR_MODEL = os.getenv('DISTRACTOR_MODEL', 'qwen3.5:4b')
DISTRACTOR_DEFAULT_COUNT = int(os.getenv('DISTRACTOR_DEFAULT_COUNT', '5'))
DISTRACTOR_MAX_COUNT = int(os.getenv('DISTRACTOR_MAX_COUNT', '7'))
DISTRACTOR_AI_TIMEOUT_SECONDS = int(os.getenv('DISTRACTOR_AI_TIMEOUT_SECONDS', '60'))
DISTRACTOR_OLLAMA_TIMEOUT_SECONDS = int(os.getenv('DISTRACTOR_OLLAMA_TIMEOUT_SECONDS', '10'))
DISTRACTOR_CACHE_ENABLED = os.getenv('DISTRACTOR_CACHE_ENABLED', 'true').strip().lower() == 'true'
DISTRACTOR_ALLOW_PUBLIC_POOL = os.getenv('DISTRACTOR_ALLOW_PUBLIC_POOL', 'true').strip().lower() == 'true'
DISTRACTOR_CANDIDATE_POOL_LIMIT = int(os.getenv('DISTRACTOR_CANDIDATE_POOL_LIMIT', '300'))
DISTRACTOR_CACHE_MAX_CANDIDATES = int(os.getenv('DISTRACTOR_CACHE_MAX_CANDIDATES', '12'))
TEST_SESSION_SYNC_AI_DISTRACTORS = os.getenv(
    'TEST_SESSION_SYNC_AI_DISTRACTORS', 'false'
).strip().lower() == 'true'
DISTRACTOR_PRECOMPUTE_ENABLED = os.getenv('DISTRACTOR_PRECOMPUTE_ENABLED', 'true').strip().lower() == 'true'
DISTRACTOR_PRECOMPUTE_COUNT = int(os.getenv('DISTRACTOR_PRECOMPUTE_COUNT', '4'))
DISTRACTOR_PRECOMPUTE_DIFFICULTIES = os.getenv('DISTRACTOR_PRECOMPUTE_DIFFICULTIES', 'standard,hard')
DISTRACTOR_JOB_MAX_ATTEMPTS = int(os.getenv('DISTRACTOR_JOB_MAX_ATTEMPTS', '3'))
DISTRACTOR_DECK_JOB_MAX_ATTEMPTS = int(
    os.getenv('DISTRACTOR_DECK_JOB_MAX_ATTEMPTS', str(DISTRACTOR_JOB_MAX_ATTEMPTS))
)
DISTRACTOR_JOB_LEASE_SECONDS = int(os.getenv('DISTRACTOR_JOB_LEASE_SECONDS', '300'))
DISTRACTOR_LEXICON_PRECOMPUTE_ENABLED = os.getenv(
    'DISTRACTOR_LEXICON_PRECOMPUTE_ENABLED', 'true'
).strip().lower() == 'true'
DISTRACTOR_VNEXT_AI_ENABLED = os.getenv(
    'DISTRACTOR_VNEXT_AI_ENABLED', 'false'
).strip().lower() == 'true'
try:
    DISTRACTOR_VNEXT_CANARY_ROUTING = json.loads(
        os.getenv('DISTRACTOR_VNEXT_CANARY_ROUTING_JSON', '{}')
    )
except (TypeError, ValueError):
    DISTRACTOR_VNEXT_CANARY_ROUTING = {}
if not isinstance(DISTRACTOR_VNEXT_CANARY_ROUTING, dict):
    DISTRACTOR_VNEXT_CANARY_ROUTING = {}
DISTRACTOR_VNEXT_AI_MAX_ATTEMPTS = min(
    2,
    max(0, int(os.getenv('DISTRACTOR_VNEXT_AI_MAX_ATTEMPTS', '2'))),
)
DISTRACTOR_VNEXT_AI_CANDIDATES_PER_ATTEMPT = min(
    10,
    max(1, int(os.getenv('DISTRACTOR_VNEXT_AI_CANDIDATES_PER_ATTEMPT', '8'))),
)
LEARN_AI_READING_DISTRACTORS_ENABLED = os.getenv('LEARN_AI_READING_DISTRACTORS_ENABLED', 'false').strip().lower() == 'true'
K2H_PERSISTED_ACTIVATION_ENABLED = env_bool(
    'K2H_PERSISTED_ACTIVATION_ENABLED',
    default=True,
)
LEARN_AI_READING_MAX_ATTEMPTS = int(os.getenv('LEARN_AI_READING_MAX_ATTEMPTS', '2'))
LEARN_AI_READING_LEASE_SECONDS = int(os.getenv('LEARN_AI_READING_LEASE_SECONDS', '120'))
LEARN_AI_READING_FAILURE_COOLDOWN_SECONDS = int(
    os.getenv('LEARN_AI_READING_FAILURE_COOLDOWN_SECONDS', '60')
)
ANSWER_MATCH_MODE = os.getenv('ANSWER_MATCH_MODE', 'deterministic').strip().lower()
ANSWER_MATCH_AI_ENABLED = os.getenv('ANSWER_MATCH_AI_ENABLED', 'false').strip().lower() == 'true'
ANSWER_MATCH_AI_MODEL = os.getenv('ANSWER_MATCH_AI_MODEL', 'qwen3.5:4b')
ANSWER_MATCH_AI_TIMEOUT_SECONDS = int(os.getenv('ANSWER_MATCH_AI_TIMEOUT_SECONDS', '10'))
ANSWER_MATCH_AI_MIN_CONFIDENCE = float(os.getenv('ANSWER_MATCH_AI_MIN_CONFIDENCE', '0.95'))
ANSWER_MATCH_AI_CACHE_ENABLED = os.getenv('ANSWER_MATCH_AI_CACHE_ENABLED', 'true').strip().lower() == 'true'
ANSWER_MATCH_AI_CACHE_SECONDS = int(os.getenv('ANSWER_MATCH_AI_CACHE_SECONDS', '86400'))
REQUIRE_EMAIL_VERIFICATION = os.getenv('REQUIRE_EMAIL_VERIFICATION', 'false').strip().lower() == 'true'
EMAIL_VERIFICATION_TOKEN_TTL_SECONDS = int(os.getenv('EMAIL_VERIFICATION_TOKEN_TTL_SECONDS', '86400'))
EMAIL_VERIFICATION_FRONTEND_URL = os.getenv('EMAIL_VERIFICATION_FRONTEND_URL', 'http://localhost:5173/verify-email')
EMAIL_BACKEND = os.getenv('EMAIL_BACKEND', 'django.core.mail.backends.console.EmailBackend')
DEFAULT_FROM_EMAIL = os.getenv('DEFAULT_FROM_EMAIL', 'Flashcard AI <no-reply@localhost>')
EMAIL_HOST = os.getenv('EMAIL_HOST', '')
EMAIL_PORT = int(os.getenv('EMAIL_PORT', '587'))
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '')
EMAIL_USE_TLS = os.getenv('EMAIL_USE_TLS', 'true').strip().lower() == 'true'
OTP_LENGTH = int(os.getenv('OTP_LENGTH', '6'))
OTP_TTL_SECONDS = int(os.getenv('OTP_TTL_SECONDS', '600'))
OTP_MAX_ATTEMPTS = int(os.getenv('OTP_MAX_ATTEMPTS', '5'))
OTP_RESEND_COOLDOWN_SECONDS = int(os.getenv('OTP_RESEND_COOLDOWN_SECONDS', '60'))
OTP_MAX_REQUESTS_PER_HOUR = int(os.getenv('OTP_MAX_REQUESTS_PER_HOUR', '5'))
PASSWORD_ACTION_TOKEN_TTL_SECONDS = int(os.getenv('PASSWORD_ACTION_TOKEN_TTL_SECONDS', '600'))
MAX_UPLOAD_FILES = int(os.getenv('MAX_UPLOAD_FILES', '10'))
MAX_UPLOAD_FILE_BYTES = int(os.getenv('MAX_UPLOAD_FILE_BYTES', str(10 * 1024 * 1024)))
MAX_UPLOAD_TOTAL_BYTES = int(os.getenv('MAX_UPLOAD_TOTAL_BYTES', str(30 * 1024 * 1024)))
MAX_PDF_PAGES = int(os.getenv('MAX_PDF_PAGES', '100'))
MAX_IMAGE_PIXELS = int(os.getenv('MAX_IMAGE_PIXELS', '40000000'))
MAX_EXTRACTED_TEXT_CHARS = int(os.getenv('MAX_EXTRACTED_TEXT_CHARS', '100000'))
AI_TEXT_CHUNK_CHARS = int(os.getenv('AI_TEXT_CHUNK_CHARS', '12000'))
MAX_AI_CARD_CHARS = int(os.getenv('MAX_AI_CARD_CHARS', '2000'))
from datetime import timedelta
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(
        minutes=int(os.getenv('JWT_ACCESS_TOKEN_MINUTES', '15'))
    ),
    'REFRESH_TOKEN_LIFETIME': timedelta(
        days=int(os.getenv('JWT_REFRESH_TOKEN_DAYS', '7'))
    ),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': True,
}

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'safe_json': {
            '()': 'backend_NQN.logging_utils.SafeJsonFormatter',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'safe_json',
        },
    },
    'loggers': {
        'api.auth': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
        'api.requests': {
            'handlers': ['console'],
            'level': os.getenv('REQUEST_LOG_LEVEL', 'INFO'),
            'propagate': False,
        },
        'api.ai': {
            'handlers': ['console'],
            'level': os.getenv('DISTRACTOR_LOG_LEVEL', 'INFO'),
            'propagate': False,
        },
        'api.services.distractor_resolver': {
            'handlers': ['console'],
            'level': os.getenv('DISTRACTOR_LOG_LEVEL', 'INFO'),
            'propagate': False,
        },
        'api.services.reading_distractors': {
            'handlers': ['console'],
            'level': os.getenv('DISTRACTOR_LOG_LEVEL', 'INFO'),
            'propagate': False,
        },
    },
}
