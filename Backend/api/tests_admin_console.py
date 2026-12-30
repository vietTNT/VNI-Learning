import re
from datetime import timedelta

from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from api.models import AdminAuditLog, User, UserModeration


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    OTP_RESEND_COOLDOWN_SECONDS=0,
)
class AdminConsoleApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            username='user@gmail.com', email='user@gmail.com', password='Strong-pass-812!',
            display_name='Regular User', email_verified=True,
        )
        self.other = User.objects.create_user(
            username='other@gmail.com', email='other@gmail.com', password='Strong-pass-812!',
        )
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

    def admin_action_token(self, action, target):
        self.auth(self.superuser)
        requested = self.client.post('/api/admin-console/sensitive-action/request-otp/', {
            'action': action, 'target_user_id': target.pk,
        }, format='json')
        self.assertEqual(requested.status_code, 200)
        otp = re.search(r'\b\d{6}\b', mail.outbox[-1].body).group(0)
        verified = self.client.post('/api/admin-console/sensitive-action/verify-otp/', {
            'challenge_id': requested.data['challenge_id'], 'otp': otp,
        }, format='json')
        self.assertEqual(verified.status_code, 200)
        return verified.data['action_token']

    def test_permissions_and_safe_paginated_user_list(self):
        self.assertEqual(self.client.get('/api/admin-console/users/').status_code, 401)
        self.auth(self.user)
        self.assertEqual(self.client.get('/api/admin-console/users/').status_code, 403)
        self.auth(self.staff)
        response = self.client.get('/api/admin-console/users/?search=regular&ordering=deck_count')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)
        item = response.data['results'][0]
        self.assertEqual(item['id'], self.user.pk)
        for secret in ('password', 'token', 'encrypted_api_key', 'api_key'):
            self.assertNotIn(secret, item)

    def test_user_list_prioritizes_activity_and_hides_virtual_accounts_by_default(self):
        virtual = User.objects.create_user(
            username='visual-qa@example.in', email='visual-qa@example.in', password='Strong-pass-812!',
        )
        older_active = User.objects.create_user(
            username='older@gmail.com', email='older@gmail.com', password='Strong-pass-812!',
            last_active_at=timezone.now() - timedelta(hours=2),
        )
        newer_active = User.objects.create_user(
            username='newer@gmail.com', email='newer@gmail.com', password='Strong-pass-812!',
            last_active_at=timezone.now() - timedelta(minutes=5),
        )
        self.auth(self.staff)

        response = self.client.get('/api/admin-console/users/')

        self.assertEqual(response.status_code, 200)
        ids = [item['id'] for item in response.data['results']]
        self.assertNotIn(virtual.pk, ids)
        self.assertLess(ids.index(newer_active.pk), ids.index(older_active.pk))

        visible = self.client.get('/api/admin-console/users/?include_virtual=true')
        self.assertIn(virtual.pk, [item['id'] for item in visible.data['results']])

    def test_dashboard_and_detail_metrics_are_real(self):
        self.auth(self.staff)
        dashboard = self.client.get('/api/admin-console/dashboard/')
        self.assertEqual(dashboard.status_code, 200)
        self.assertEqual(dashboard.data['total_users'], 4)
        detail = self.client.get(f'/api/admin-console/users/{self.user.pk}/')
        self.assertTrue(detail.data['security']['has_password_auth'])
        self.assertNotIn('encrypted_api_key', str(detail.data))

    def test_staff_can_suspend_normal_user_revoke_access_and_reactivate(self):
        old_access = AccessToken.for_user(self.user)
        self.auth(self.staff)
        missing_reason = self.client.post(f'/api/admin-console/users/{self.user.pk}/suspend/', {}, format='json')
        self.assertEqual(missing_reason.status_code, 400)
        suspended = self.client.post(
            f'/api/admin-console/users/{self.user.pk}/suspend/',
            {'reason_code': 'policy_violation', 'note': 'Vi phạm quy định'}, format='json',
        )
        self.assertEqual(suspended.status_code, 200)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_active)
        self.assertEqual(UserModeration.objects.get(user=self.user).status, 'suspended')
        self.assertEqual(
            APIClient().get('/api/account/', HTTP_AUTHORIZATION=f'Bearer {old_access}').status_code, 401
        )
        rejected_access = APIClient().get(
            '/api/account/', HTTP_AUTHORIZATION=f'Bearer {old_access}'
        )
        self.assertEqual(rejected_access.data['code'], 'account_suspended')
        self.assertEqual(rejected_access.data['detail'], 'Tài khoản của bạn đã bị khóa.')
        self.assertTrue(AdminAuditLog.objects.filter(action='suspend', target_user=self.user).exists())
        reactivated = self.client.post(
            f'/api/admin-console/users/{self.user.pk}/reactivate/',
            {'reason_code': 'review_complete'}, format='json',
        )
        self.assertEqual(reactivated.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_active)

    def test_staff_cannot_self_suspend_touch_superuser_or_grant_staff(self):
        self.auth(self.staff)
        payload = {'reason_code': 'policy_violation'}
        self.assertEqual(self.client.post(f'/api/admin-console/users/{self.staff.pk}/suspend/', payload).status_code, 403)
        self.assertEqual(self.client.post(f'/api/admin-console/users/{self.superuser.pk}/suspend/', payload).status_code, 403)
        self.assertEqual(self.client.post(f'/api/admin-console/users/{self.user.pk}/grant-staff/', payload).status_code, 403)

    def test_superuser_staff_role_requires_bound_single_use_step_up(self):
        token = self.admin_action_token('grant_staff', self.user)
        granted = self.client.post(f'/api/admin-console/users/{self.user.pk}/grant-staff/', {
            'reason_code': 'support_team', 'action_token': token,
        }, format='json')
        self.assertEqual(granted.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_staff)
        reused = self.client.post(f'/api/admin-console/users/{self.other.pk}/grant-staff/', {
            'reason_code': 'support_team', 'action_token': token,
        }, format='json')
        self.assertEqual(reused.status_code, 400)

    def test_google_only_superuser_can_grant_and_revoke_staff(self):
        self.superuser.set_unusable_password()
        self.superuser.google_linked = True
        self.superuser.email_verified = True
        self.superuser.save(update_fields=['password', 'google_linked', 'email_verified'])
        for action, endpoint, expected in (
            ('grant_staff', 'grant-staff', True),
            ('revoke_staff', 'revoke-staff', False),
        ):
            token = self.admin_action_token(action, self.user)
            self.assertEqual(mail.outbox[-1].to, [self.superuser.email])
            response = self.client.post(f'/api/admin-console/users/{self.user.pk}/{endpoint}/', {
                'reason_code': 'support_team', 'action_token': token,
            }, format='json')
            self.assertEqual(response.status_code, 200)
            self.user.refresh_from_db()
            self.assertEqual(self.user.is_staff, expected)

    def test_reset_trigger_never_returns_otp_and_skips_google_only(self):
        self.auth(self.staff)
        sent = self.client.post(
            f'/api/admin-console/users/{self.user.pk}/trigger-password-reset/',
            {'reason_code': 'user_request'}, format='json',
        )
        self.assertEqual(sent.status_code, 200)
        self.assertNotIn('otp', sent.data)
        before = len(mail.outbox)
        self.other.set_unusable_password(); self.other.google_linked = True
        self.other.save(update_fields=['password', 'google_linked'])
        skipped = self.client.post(
            f'/api/admin-console/users/{self.other.pk}/trigger-password-reset/',
            {'reason_code': 'user_request'}, format='json',
        )
        self.assertEqual(skipped.status_code, 200)
        self.assertEqual(len(mail.outbox), before)

    def test_audit_log_is_read_only_and_scoped(self):
        AdminAuditLog.objects.create(actor=self.staff, action='revoke_sessions', target_user=self.user)
        self.auth(self.staff)
        response = self.client.get('/api/admin-console/audit-logs/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(self.client.patch('/api/admin-console/audit-logs/', {'note': 'x'}).status_code, 405)
