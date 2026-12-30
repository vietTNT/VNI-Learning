import re
from unittest.mock import Mock

from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from api.ai.openai_compatible_provider import OpenAICompatibleProvider
from api.ai.ollama_provider import OllamaProvider
from api.ai.service import get_provider
from api.models import AIConfiguration, AIUsageEvent, User


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    OTP_RESEND_COOLDOWN_SECONDS=0,
    AI_PROVIDER='nvidia',
    NVIDIA_API_KEY='test-nvidia-secret',
    NVIDIA_MODEL='env-model',
    NVIDIA_VISION_MODEL='env-vision-model',
    NVIDIA_DISTRACTOR_MODEL='env-distractor-model',
)
class AdminAIConfigurationApiTests(TestCase):
    def setUp(self):
        cache.clear()
        mail.outbox = []
        self.staff = User.objects.create_user(
            username='staff@gmail.com', email='staff@gmail.com', password='Strong-pass-812!',
            is_staff=True, email_verified=True,
        )
        self.superuser = User.objects.create_superuser(
            username='root@gmail.com', email='root@gmail.com', password='Strong-pass-812!',
        )
        self.client = APIClient()

    def auth(self, user):
        self.client.force_authenticate(user)

    def get_update_token(self):
        self.auth(self.superuser)
        requested = self.client.post(
            '/api/admin-console/sensitive-action/request-otp/',
            {'action': 'update_ai_config', 'target_user_id': self.superuser.pk},
            format='json',
        )
        self.assertEqual(requested.status_code, 200)
        otp = re.search(r'\b\d{6}\b', mail.outbox[-1].body).group(0)
        verified = self.client.post(
            '/api/admin-console/sensitive-action/verify-otp/',
            {'challenge_id': requested.data['challenge_id'], 'otp': otp},
            format='json',
        )
        self.assertEqual(verified.status_code, 200)
        return verified.data['action_token']

    def test_staff_can_view_effective_models_and_usage_without_secret(self):
        AIConfiguration.objects.create(
            model_overrides={'nvidia': {'text': 'admin-selected-model'}},
            updated_by=self.superuser,
        )
        AIUsageEvent.objects.create(
            provider='NVIDIA', model='admin-selected-model', task='text',
            prompt_tokens=11, completion_tokens=7, total_tokens=18,
        )
        self.auth(self.staff)

        response = self.client.get('/api/admin-console/ai/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['provider_mode'], 'nvidia')
        self.assertEqual(response.data['usage']['all_time']['total_tokens'], 18)
        nvidia_text = next(
            row for row in response.data['models']
            if row['provider'] == 'nvidia' and row['slot'] == 'text'
        )
        self.assertEqual(nvidia_text['effective_model'], 'admin-selected-model')
        self.assertFalse(response.data['can_edit'])
        self.assertNotIn('test-nvidia-secret', str(response.data))
        self.assertNotIn('api_key', str(response.data).lower())

    def test_only_superuser_can_change_model_and_requires_step_up(self):
        self.auth(self.staff)
        staff_response = self.client.put(
            '/api/admin-console/ai/',
            {'models': {'nvidia': {'text': 'staff-must-not-change'}}, 'reason_code': 'x'},
            format='json',
        )
        self.assertEqual(staff_response.status_code, 403)

        self.auth(self.superuser)
        missing_token = self.client.put(
            '/api/admin-console/ai/',
            {'models': {'nvidia': {'text': 'missing-token'}}, 'reason_code': 'change'},
            format='json',
        )
        self.assertEqual(missing_token.status_code, 400)
        self.assertFalse(AIConfiguration.objects.exists())

        action_token = self.get_update_token()
        response = self.client.put(
            '/api/admin-console/ai/',
            {
                'models': {'nvidia': {'text': 'admin-new-model'}},
                'reason_code': 'quality_review',
                'action_token': action_token,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            AIConfiguration.objects.get().model_overrides,
            {'nvidia': {'text': 'admin-new-model'}},
        )
        provider = get_provider('nvidia')
        self.assertEqual(provider.model_name, 'admin-new-model')

    def test_model_update_rejects_secret_fields(self):
        self.auth(self.superuser)

        response = self.client.put(
            '/api/admin-console/ai/',
            {
                'models': {'nvidia': {'text': 'safe-model'}},
                'api_key': 'must-never-be-accepted',
                'reason_code': 'invalid-payload',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(AIConfiguration.objects.exists())
        self.assertNotIn('must-never-be-accepted', str(response.data))


class AIUsageRecordingTests(TestCase):
    def test_openai_compatible_usage_is_recorded_without_response_content_or_key(self):
        response = Mock(status_code=200)
        response.json.return_value = {
            'choices': [{'message': {'content': '{"cards":[{"front":"A","back":"B"}]}'}}],
            'usage': {'prompt_tokens': 13, 'completion_tokens': 5, 'total_tokens': 18},
        }
        session = Mock()
        session.post.return_value = response
        provider = OpenAICompatibleProvider(
            provider_name='NVIDIA', api_key='secret-api-key', base_url='https://example.test/v1',
            model_name='usage-model', vision_model='usage-vision-model',
            distractor_model='usage-distractor-model', timeout=5, max_tokens=100,
            temperature=0.2, session=session,
        )

        provider.generate_flashcards('private source', 'English', 'Vietnamese')

        event = AIUsageEvent.objects.get()
        self.assertEqual(event.provider, 'NVIDIA')
        self.assertEqual(event.model, 'usage-model')
        self.assertEqual(event.task, 'text')
        self.assertEqual(event.prompt_tokens, 13)
        self.assertEqual(event.completion_tokens, 5)
        self.assertEqual(event.total_tokens, 18)
        self.assertNotIn('secret-api-key', str(event.__dict__))
        self.assertNotIn('private source', str(event.__dict__))

    @override_settings(
        OLLAMA_BASE_URL='http://ollama.test',
        OLLAMA_FAST_MODEL='ollama-fast',
        OLLAMA_NUM_CTX=8192,
        OLLAMA_TEMPERATURE=0.2,
        OLLAMA_TIMEOUT_SECONDS=5,
    )
    def test_ollama_usage_fields_are_recorded(self):
        response = Mock(status_code=200)
        response.raise_for_status.return_value = None
        response.json.return_value = {
            'response': '{"cards":[{"front":"A","back":"B"}]}',
            'prompt_eval_count': 21,
            'eval_count': 9,
        }
        session = Mock()
        session.post.return_value = response
        provider = OllamaProvider(model_tier='fast', session=session)

        provider.generate_flashcards('private source', 'English', 'Vietnamese')

        event = AIUsageEvent.objects.get()
        self.assertEqual(event.provider, 'Ollama')
        self.assertEqual(event.model, 'ollama-fast')
        self.assertEqual(event.task, 'text')
        self.assertEqual(event.prompt_tokens, 21)
        self.assertEqual(event.completion_tokens, 9)
        self.assertEqual(event.total_tokens, 30)
