import os
import subprocess
import sys
from importlib.util import find_spec
from unittest import skipUnless
from unittest.mock import patch

from django.db import OperationalError
from django.test import TestCase
from rest_framework.test import APIClient


def _production_environment(**overrides):
    environment = os.environ.copy()
    environment.update(
        {
            'DJANGO_ENV': 'production',
            'RENDER': 'false',
            'SUPABASE_S3_ENDPOINT': '',
            'SECRET_KEY': 'test-production-key-with-more-than-thirty-two-characters',
            'DEBUG': 'false',
            'ALLOWED_HOSTS': 'api.example.com',
            'CORS_ALLOWED_ORIGINS': 'https://app.example.com',
            'CSRF_TRUSTED_ORIGINS': 'https://app.example.com',
            'DB_ENGINE': 'django.db.backends.postgresql',
            'DB_NAME': 'vni_learning',
            'DB_USER': 'flashcard_app',
            'DB_PASSWORD': 'test-database-password',
            'DB_PORT': '5432',
            'INSTANCE_CONNECTION_NAME': 'vni-learning-production:asia-southeast1:vni-postgres',
            'GS_BUCKET_NAME': 'vni-learning-production-private-media',
            'GS_PROJECT_ID': 'vni-learning-production',
            'GS_SA_EMAIL': 'vni-runtime@vni-learning-production.iam.gserviceaccount.com',
            'AI_PROVIDER': 'failover',
            'LOCAL_AI_PROVIDER': 'failover',
            'DISTRACTOR_SOURCE': 'failover',
            'XKIRO_API_KEY': 'test-xkiro-key',
            'NVIDIA_API_KEY': '',
            'HUGGINGFACE_API_KEY': '',
            'ANSWER_MATCH_MODE': 'deterministic',
            'ANSWER_MATCH_AI_ENABLED': 'false',
        }
    )
    environment.pop('PGSSLMODE', None)
    environment.update(overrides)
    return environment


def _render_environment(**overrides):
    env = _production_environment(
        RENDER='true',
        ALLOWED_HOSTS='',
        RENDER_EXTERNAL_HOSTNAME='backend.onrender.com',
        INSTANCE_CONNECTION_NAME='',
        GS_BUCKET_NAME='',
        PGHOST='pooler.example.com',
        PGDATABASE='postgres',
        PGUSER='postgres.example',
        PGPASSWORD='test-only',
        PGPORT='5432',
        SUPABASE_S3_ENDPOINT='https://example.storage.supabase.co/storage/v1/s3',
        SUPABASE_S3_REGION='eu-west-1',
        SUPABASE_STORAGE_BUCKET='vni-media',
        SUPABASE_S3_ACCESS_KEY_ID='test-only',
        SUPABASE_S3_SECRET_ACCESS_KEY='test-only',
        EMAIL_BACKEND='django.core.mail.backends.dummy.EmailBackend',
    )
    env.pop('DB_ENGINE')
    env.pop('DB_CONN_MAX_AGE', None)
    env.update(overrides)
    return env


def _import_production_settings(environment, assertion):
    return subprocess.run(
        [
            sys.executable,
            '-c',
            f'from backend_NQN import settings_production as settings; {assertion}',
        ],
        cwd=os.path.dirname(os.path.dirname(__file__)),
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


class HealthEndpointTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_liveness_does_not_depend_on_the_database(self):
        response = self.client.get('/health/live/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'ok'})

    def test_readiness_checks_the_database(self):
        response = self.client.get('/health/ready/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'ready'})

    @patch('api.health.connection.cursor', side_effect=OperationalError('offline'))
    def test_readiness_returns_503_without_leaking_database_details(self, _cursor):
        response = self.client.get('/health/ready/')

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {'status': 'unavailable'})
        self.assertNotIn('offline', response.content.decode())

    @patch('api.health.connection.cursor', side_effect=OperationalError('private-db-password'))
    def test_readiness_logs_failure_without_exposing_database_details(self, _cursor):
        with self.assertLogs('api.requests', level='ERROR') as logs:
            response = self.client.get('/health/ready/')

        self.assertEqual(response.status_code, 503)
        self.assertEqual(logs.records[0].getMessage(), 'database_readiness_failed')
        self.assertEqual(logs.records[0].event_data['error_type'], 'OperationalError')
        self.assertNotIn('private-db-password', ' '.join(logs.output))
        self.assertNotIn('private-db-password', response.content.decode())


class RenderProductionSettingsTests(TestCase):
    def test_render_rejects_unsafe_database_settings(self):
        for changes, reason in [
            ({'PGHOST': ''}, 'PGHOST'),
            ({'INSTANCE_CONNECTION_NAME': 'old-instance'}, 'INSTANCE_CONNECTION_NAME'),
            ({'PGPORT': '6543'}, '5432'),
            ({'PGSSLMODE': 'disable'}, 'TLS'),
        ]:
            with self.subTest(reason=reason):
                result = _import_production_settings(_render_environment(**changes), 'assert False')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(reason, result.stderr)

    @skipUnless(find_spec('boto3'), 'Install requirements-render.txt for S3 tests')
    def test_render_uses_tls_signed_urls_and_private_covers(self):
        result = _import_production_settings(
            _render_environment(),
            "from backend_NQN.wsgi import application; "
            "from django.core.files.storage import storages; "
            "from api.storage import private_book_cover_storage; "
            "from urllib.parse import urlsplit; "
            "db = settings.DATABASES['default']; "
            "assert db['HOST'] == 'pooler.example.com' and db['PORT'] == '5432'; "
            "assert db['ENGINE'] == 'django.db.backends.postgresql'; "
            "assert db['OPTIONS']['sslmode'] == 'require' and db['CONN_MAX_AGE'] == 0; "
            "assert settings.ALLOWED_HOSTS == ['backend.onrender.com']; "
            "assert private_book_cover_storage._backend() is storages['private_media']; "
            "assert storages['private_media'].location == 'private'; "
            "url = urlsplit(storages['default'].url('avatars/sample.png')); "
            "assert url.path == '/storage/v1/s3/vni-media/media/avatars/sample.png'; "
            "assert 'X-Amz-Signature=' in url.query",
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    @skipUnless(find_spec('boto3'), 'Install requirements-render.txt for S3 tests')
    def test_render_never_falls_back_to_local_files(self):
        result = _import_production_settings(
            _render_environment(SUPABASE_S3_SECRET_ACCESS_KEY=''), 'assert False',
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('SUPABASE_S3_SECRET_ACCESS_KEY is required', result.stderr)


class GcpProductionSettingsTests(TestCase):
    def test_cloud_run_uses_cloud_sql_socket_and_gcs_storage(self):
        result = _import_production_settings(
            _production_environment(),
            "assert settings.DATABASES['default']['HOST'] == "
            "'/cloudsql/vni-learning-production:asia-southeast1:vni-postgres'; "
            "assert settings.DATABASES['default']['PORT'] == ''; "
            "assert settings.STORAGES['default']['BACKEND'] == "
            "'storages.backends.gcloud.GoogleCloudStorage'; "
            "assert settings.STORAGES['private_media']['BACKEND'] == "
            "'storages.backends.gcloud.GoogleCloudStorage'; "
            "assert settings.STORAGES['staticfiles']['BACKEND'] == "
            "'whitenoise.storage.CompressedManifestStaticFilesStorage'; "
            "assert 'whitenoise.middleware.WhiteNoiseMiddleware' in settings.MIDDLEWARE",
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_production_requires_a_private_media_bucket(self):
        result = _import_production_settings(
            _production_environment(GS_BUCKET_NAME=''),
            'assert False',
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn('GS_BUCKET_NAME is required in production', result.stderr)

    def test_production_rejects_every_local_ollama_route(self):
        invalid_routes = (
            ('AI_PROVIDER', 'hybrid'),
            ('AI_PROVIDER', 'ollama'),
            ('LOCAL_AI_PROVIDER', 'local-only'),
            ('LOCAL_AI_PROVIDER', 'quality'),
            ('DISTRACTOR_SOURCE', 'local-only'),
        )

        for setting_name, value in invalid_routes:
            with self.subTest(setting_name=setting_name, value=value):
                result = _import_production_settings(
                    _production_environment(**{setting_name: value}),
                    'assert False',
                )

                self.assertNotEqual(result.returncode, 0)
                self.assertIn('Remote AI providers are required in production', result.stderr)

    def test_production_requires_at_least_one_remote_ai_key(self):
        result = _import_production_settings(
            _production_environment(
                XKIRO_API_KEY='',
                NVIDIA_API_KEY='',
                HUGGINGFACE_API_KEY='',
            ),
            'assert False',
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn('At least one remote AI API key is required in production', result.stderr)

    def test_production_requires_the_key_for_an_explicit_provider(self):
        result = _import_production_settings(
            _production_environment(
                AI_PROVIDER='nvidia',
                LOCAL_AI_PROVIDER='nvidia',
                DISTRACTOR_SOURCE='nvidia',
                XKIRO_API_KEY='test-xkiro-key',
                NVIDIA_API_KEY='',
            ),
            'assert False',
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn('NVIDIA_API_KEY is required for AI_PROVIDER=nvidia', result.stderr)

    def test_production_requires_a_configured_provider_in_every_failover_order(self):
        result = _import_production_settings(
            _production_environment(
                XKIRO_API_KEY='test-xkiro-key',
                NVIDIA_API_KEY='',
                HUGGINGFACE_API_KEY='',
                AI_TEXT_PROVIDER_ORDER='xkiro',
                AI_VISION_PROVIDER_ORDER='nvidia,huggingface',
                AI_DISTRACTOR_PROVIDER_ORDER='xkiro',
            ),
            'assert False',
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            'AI_VISION_PROVIDER_ORDER must include a configured remote provider',
            result.stderr,
        )
