from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .authentication import refresh_token_for_user
from .models import UserVisit


class ActivityTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username='visitor', password='password')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_heartbeat_groups_visits_and_ignores_client_identity(self):
        now = timezone.now()
        for minutes in [0, 1, 32]:
            with patch('api.activity.timezone.now', return_value=now + timedelta(minutes=minutes)):
                response = self.client.post('/api/activity/heartbeat/', {'user_id': 999, 'started_at': '2000-01-01'})
                self.assertEqual(response.status_code, 204)
        self.assertEqual(UserVisit.objects.count(), 2)
        first = UserVisit.objects.order_by('started_at').first()
        self.assertEqual(first.user_id, self.user.pk)
        self.assertEqual(first.last_active_at, now + timedelta(minutes=1))
        self.user.refresh_from_db()
        self.assertEqual(self.user.last_active_at, now + timedelta(minutes=32))

    def test_duplicate_heartbeat_does_not_create_rows(self):
        self.client.post('/api/activity/heartbeat/')
        self.client.post('/api/activity/heartbeat/')
        self.assertEqual(UserVisit.objects.count(), 1)

    def test_permissions_and_admin_history(self):
        url = f'/api/admin-console/users/{self.user.pk}/visits/'
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.post('/api/activity/heartbeat/').status_code, 401)
        staff = get_user_model().objects.create_user(username='staff', is_staff=True)
        self.client.force_authenticate(staff)
        UserVisit.objects.create(user=self.user)
        UserVisit.objects.create(user=staff)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)

    def test_login_records_last_login(self):
        refresh_token_for_user(self.user)
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.last_login)
