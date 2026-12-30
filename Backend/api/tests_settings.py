import os
import importlib
import subprocess
import sys
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase

from backend_NQN.environment import env_bool, env_list


class EnvironmentParsingTests(SimpleTestCase):
    def test_boolean_values_are_read_from_environment(self):
        with patch.dict(os.environ, {"FEATURE_FLAG": "true"}):
            self.assertTrue(env_bool("FEATURE_FLAG", default=False))

        with patch.dict(os.environ, {"FEATURE_FLAG": "0"}):
            self.assertFalse(env_bool("FEATURE_FLAG", default=True))

    def test_comma_separated_values_are_trimmed(self):
        with patch.dict(os.environ, {"HOST_LIST": "api.example.com, localhost, "}):
            self.assertEqual(
                env_list("HOST_LIST"),
                ["api.example.com", "localhost"],
            )


class TestSettingsSafetyTests(SimpleTestCase):
    def test_test_environment_uses_safe_settings(self):
        self.assertFalse(settings.DEBUG)
        self.assertFalse(getattr(settings, "CORS_ALLOW_ALL_ORIGINS", False))
        self.assertEqual(settings.CORS_ALLOWED_ORIGINS, [])
        self.assertEqual(settings.ALLOWED_HOSTS, ["testserver"])
        self.assertEqual(settings.DATABASES["default"]["ENGINE"], "django.db.backends.sqlite3")
        self.assertEqual(
            settings.PASSWORD_HASHERS,
            ["django.contrib.auth.hashers.MD5PasswordHasher"],
        )

    def test_production_requires_secret_and_allowed_hosts(self):
        environment = os.environ.copy()
        environment.update(
            {
                "SECRET_KEY": "",
                "ALLOWED_HOSTS": "",
                "DB_PASSWORD": "",
            }
        )

        result = subprocess.run(
            [sys.executable, "-c", "import backend_NQN.settings_production"],
            cwd=settings.BASE_DIR,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SECRET_KEY is required in production", result.stderr)

    def test_production_forces_debug_off(self):
        environment = os.environ.copy()
        environment.update(
            {
                "SECRET_KEY": "test-production-key",
                "DEBUG": "true",
                "ALLOWED_HOSTS": "flashcards.example.com",
                "DB_PASSWORD": "test-database-password",
                "GS_BUCKET_NAME": "test-private-media",
                "GS_PROJECT_ID": "test-project",
                "GS_SA_EMAIL": "test-runtime@test-project.iam.gserviceaccount.com",
                "AI_PROVIDER": "failover",
                "LOCAL_AI_PROVIDER": "failover",
                "DISTRACTOR_SOURCE": "failover",
                "XKIRO_API_KEY": "test-xkiro-key",
                "ANSWER_MATCH_AI_ENABLED": "false",
            }
        )

        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from backend_NQN import settings_production as s; assert s.DEBUG is False",
            ],
            cwd=settings.BASE_DIR,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)


class DependencyImportTests(SimpleTestCase):
    def test_required_runtime_dependencies_can_be_imported(self):
        modules = [
            "corsheaders",
            "docx",
            "google.auth",
            "MySQLdb",
            "pdfplumber",
            "PIL",
            "psycopg",
            "rest_framework",
            "rest_framework_simplejwt",
            "gunicorn",
            "storages",
            "google.cloud.storage",
            "waitress",
            "whitenoise",
        ]

        for module in modules:
            with self.subTest(module=module):
                importlib.import_module(module)
