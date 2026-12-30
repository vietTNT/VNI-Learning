from .settings import *  # noqa: F403


SECRET_KEY = 'container-build-only-key-not-used-at-runtime'
DEBUG = False
ALLOWED_HOSTS = ['build.invalid']
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': ':memory:',
    }
}
STORAGES = {
    'default': {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
    },
    'staticfiles': {
        'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage',
    },
}
