import re
from datetime import timedelta

from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from api.models import OneTimeCode, PasswordActionToken, User


SECURITY_SETTINGS = override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    OTP_RESEND_COOLDOWN_SECONDS=0,
)


def otp_from_email():
    return re.search(r'\b\d{6}\b', mail.outbox[-1].body).group(0)


@SECURITY_SETTINGS
class PasswordOtpTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            username='owner@gmail.com', email='owner@gmail.com',
            password='Strong-pass-812!', google_linked=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_account_reports_actual_auth_methods(self):
        response = self.client.get('/api/account/')
        self.assertTrue(response.data['has_password_auth'])
        self.assertTrue(response.data['has_google_auth'])
        self.assertEqual(response.data['auth_methods'], ['password', 'google'])

    def test_google_only_cannot_request_change_or_forgot_reset(self):
        self.user.set_unusable_password()
        self.user.save(update_fields=['password'])
        changed = self.client.post('/api/account/password/change/request-otp/', {}, format='json')
        self.assertEqual(changed.status_code, 403)
        self.assertEqual(changed.data['code'], 'password_auth_not_enabled')
        public = APIClient().post(
            '/api/auth/password/forgot/request-otp/', {'email': self.user.email}, format='json'
        )
        self.assertEqual(public.status_code, 200)
        self.assertEqual(len(mail.outbox), 0)

    def test_change_password_otp_is_hashed_single_use_and_revokes_tokens(self):
        old_access = AccessToken.for_user(self.user)
        old_refresh = RefreshToken.for_user(self.user)
        requested = self.client.post('/api/account/password/change/request-otp/', {}, format='json')
        self.assertEqual(requested.status_code, 200)
        otp = otp_from_email()
        record = OneTimeCode.objects.get()
        self.assertNotEqual(record.code_hash, otp)
        verified = self.client.post(
            '/api/account/password/change/verify-otp/', {'otp': otp}, format='json'
        )
        self.assertEqual(verified.status_code, 200)
        action_token = verified.data['action_token']
        confirmed = self.client.post('/api/account/password/change/confirm/', {
            'action_token': action_token,
            'new_password': 'New-strong-pass-912!',
            'confirm_password': 'New-strong-pass-912!',
        }, format='json')
        self.assertEqual(confirmed.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('New-strong-pass-912!'))
        reused = self.client.post('/api/account/password/change/confirm/', {
            'action_token': action_token,
            'new_password': 'Another-pass-912!',
            'confirm_password': 'Another-pass-912!',
        }, format='json')
        self.assertEqual(reused.status_code, 400)
        self.assertEqual(APIClient().post('/api/token/refresh/', {'refresh': str(old_refresh)}).status_code, 401)
        self.assertEqual(APIClient().get('/api/account/', HTTP_AUTHORIZATION=f'Bearer {old_access}').status_code, 401)

    def test_wrong_expired_attempt_limit_and_purpose_are_rejected(self):
        self.client.post('/api/account/password/change/request-otp/', {}, format='json')
        otp = otp_from_email()
        for _ in range(5):
            failed = self.client.post('/api/account/password/change/verify-otp/', {'otp': '000000'}, format='json')
        self.assertEqual(failed.status_code, 400)
        self.assertIsNotNone(OneTimeCode.objects.get().invalidated_at)
        blocked = self.client.post('/api/account/password/change/verify-otp/', {'otp': otp}, format='json')
        self.assertEqual(blocked.status_code, 400)
        OneTimeCode.objects.all().delete()
        self.client.post('/api/account/password/change/request-otp/', {}, format='json')
        record = OneTimeCode.objects.get()
        record.expires_at = timezone.now() - timedelta(seconds=1)
        record.save(update_fields=['expires_at'])
        self.assertEqual(self.client.post('/api/account/password/change/verify-otp/', {'otp': otp_from_email()}, format='json').status_code, 400)

    def test_resend_invalidates_previous_code(self):
        self.client.post('/api/account/password/change/request-otp/', {}, format='json')
        old = otp_from_email()
        self.client.post('/api/account/password/change/request-otp/', {}, format='json')
        new = otp_from_email()
        self.assertEqual(self.client.post('/api/account/password/change/verify-otp/', {'otp': old}, format='json').status_code, 400)
        self.assertEqual(self.client.post('/api/account/password/change/verify-otp/', {'otp': new}, format='json').status_code, 200)

    @override_settings(OTP_RESEND_COOLDOWN_SECONDS=60)
    def test_otp_resend_cooldown(self):
        first = self.client.post('/api/account/password/change/request-otp/', {}, format='json')
        second = self.client.post('/api/account/password/change/request-otp/', {}, format='json')
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 400)
        self.assertEqual(second.data['code'], 'otp_cooldown')

    @override_settings(OTP_MAX_REQUESTS_PER_HOUR=2)
    def test_otp_hourly_limit(self):
        self.assertEqual(self.client.post('/api/account/password/change/request-otp/', {}, format='json').status_code, 200)
        self.assertEqual(self.client.post('/api/account/password/change/request-otp/', {}, format='json').status_code, 200)
        limited = self.client.post('/api/account/password/change/request-otp/', {}, format='json')
        self.assertEqual(limited.status_code, 400)
        self.assertEqual(limited.data['code'], 'otp_rate_limited')

    def test_otp_purpose_and_expired_action_token_are_rejected(self):
        self.client.post('/api/account/password/change/request-otp/', {}, format='json')
        otp = otp_from_email()
        wrong_purpose = APIClient().post(
            '/api/auth/password/forgot/verify-otp/',
            {'email': self.user.email, 'otp': otp}, format='json',
        )
        self.assertEqual(wrong_purpose.status_code, 400)
        verified = self.client.post(
            '/api/account/password/change/verify-otp/', {'otp': otp}, format='json'
        )
        action = PasswordActionToken.objects.get()
        action.expires_at = timezone.now() - timedelta(seconds=1)
        action.save(update_fields=['expires_at'])
        expired = self.client.post('/api/account/password/change/confirm/', {
            'action_token': verified.data['action_token'],
            'new_password': 'New-strong-pass-912!',
            'confirm_password': 'New-strong-pass-912!',
        }, format='json')
        self.assertEqual(expired.status_code, 400)

    def test_forgot_password_is_non_enumerating_and_resets_password(self):
        public = APIClient()
        missing = public.post('/api/auth/password/forgot/request-otp/', {'email': 'missing@gmail.com'}, format='json')
        existing = public.post('/api/auth/password/forgot/request-otp/', {'email': self.user.email}, format='json')
        self.assertEqual(missing.data, existing.data)
        otp = otp_from_email()
        verified = public.post('/api/auth/password/forgot/verify-otp/', {'email': self.user.email, 'otp': otp}, format='json')
        reset = public.post('/api/auth/password/forgot/reset/', {
            'action_token': verified.data['action_token'],
            'new_password': 'Reset-strong-pass-912!',
            'confirm_password': 'Reset-strong-pass-912!',
        }, format='json')
        self.assertEqual(reset.status_code, 200)
        login = public.post('/api/auth/login/', {'email': self.user.email, 'password': 'Reset-strong-pass-912!'}, format='json')
        self.assertEqual(login.status_code, 200)
