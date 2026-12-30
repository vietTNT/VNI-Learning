from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from django.urls import Resolver404, resolve

from api.ai.exceptions import UnsupportedAIProvider
from api.ai.service import get_provider


BACKEND_ROOT = Path(settings.BASE_DIR)


class GeminiRemovalContractTests(SimpleTestCase):
    def test_gemini_provider_cannot_be_selected(self):
        with self.assertRaises(UnsupportedAIProvider):
            get_provider('gemini')

    def test_provider_orders_exclude_gemini(self):
        for setting_name in (
            'AI_TEXT_PROVIDER_ORDER',
            'AI_VISION_PROVIDER_ORDER',
            'AI_DISTRACTOR_PROVIDER_ORDER',
        ):
            with self.subTest(setting=setting_name):
                provider_order = getattr(settings, setting_name)
                self.assertNotIn(
                    'gemini',
                    {str(provider).strip().casefold() for provider in provider_order},
                )

    def test_gemini_environment_settings_are_not_loaded(self):
        for setting_name in (
            'GEMINI_API_KEY',
            'GEMINI_MODEL',
            'DISTRACTOR_GEMINI_TIMEOUT_SECONDS',
            'AI_FALLBACK_PROVIDER',
        ):
            with self.subTest(setting=setting_name):
                self.assertFalse(hasattr(settings, setting_name))

    def test_obsolete_gemini_runtime_modules_are_removed(self):
        for relative_path in (
            'api/ai/gemini_provider.py',
            'api/services/credentials.py',
            'check_ai.py',
            'backend_NQN/check_model.py',
        ):
            with self.subTest(path=relative_path):
                self.assertFalse((BACKEND_ROOT / relative_path).exists())

    def test_runtime_source_has_no_gemini_registration_or_fallback(self):
        for relative_path in (
            'api/ai/service.py',
            'api/services/test_mode.py',
            'api/views.py',
            'api/urls.py',
            'api/admin_console.py',
            'backend_NQN/settings.py',
        ):
            with self.subTest(path=relative_path):
                source = (BACKEND_ROOT / relative_path).read_text(encoding='utf-8')
                self.assertNotIn('gemini', source.casefold())

    def test_gemini_sdk_dependency_is_removed(self):
        requirements = (BACKEND_ROOT / 'requirements.txt').read_text(encoding='utf-8')

        self.assertNotIn('google-generativeai', requirements.casefold())
        self.assertNotIn('google-genai', requirements.casefold())

    def test_personal_gemini_credential_routes_are_removed(self):
        for path in (
            '/api/account/ai-credentials/',
            '/api/account/ai-credentials/gemini/',
        ):
            with self.subTest(path=path):
                with self.assertRaises(Resolver404):
                    resolve(path)
