from .settings import *  # noqa: F403


SECRET_KEY = 'test-only-key-that-is-longer-than-thirty-two-bytes'
DEBUG = False
ALLOWED_HOSTS = []
CORS_ALLOW_ALL_ORIGINS = False
CORS_ALLOWED_ORIGINS = []
CSRF_TRUSTED_ORIGINS = []
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': ':memory:',
    }
}
PASSWORD_HASHERS = [
    'django.contrib.auth.hashers.MD5PasswordHasher',
]
MONGODB_AI_EVENTS_ENABLED = False
MONGODB_URI = ''
LEARN_AI_READING_DISTRACTORS_ENABLED = False
READING_DISTRACTOR_ENV = 'test'
K2H_PERSISTED_ACTIVATION_ENABLED = False
