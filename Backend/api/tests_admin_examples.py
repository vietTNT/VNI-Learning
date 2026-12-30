from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from api.models import AdminAuditLog, Card, Deck, User


class AdminExamplesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.staff = User.objects.create_user(username='example-editor', is_staff=True)
        self.owner = User.objects.create_user(username='example-owner')
        self.deck = Deck.objects.create(user=self.owner, title='Từ vựng')
        self.card = Card.objects.create(deck=self.deck, front_content='eat', back_content='ăn')
        self.other = Card.objects.create(deck=self.deck, front_content='drink', back_content='uống', example_sentence='I drink water.')
        self.client = APIClient()
        self.client.force_authenticate(self.staff)
        self.url = f'/api/admin-console/card-examples/{self.card.pk}/'

    def test_staff_only_and_missing_filter(self):
        response = self.client.get('/api/admin-console/card-examples/?status=missing')
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row['id'] for row in response.data['results']], [self.card.pk])
        for user in (None, self.owner):
            self.client.force_authenticate(user)
            self.assertIn(self.client.get('/api/admin-console/card-examples/').status_code, (401, 403))
            self.assertIn(self.client.patch(self.url, {}, format='json').status_code, (401, 403))

    def test_edit_persists_audit_and_rejects_lost_update(self):
        original = self.client.get(self.url).data
        payload = {'version': original['version'], 'example_sentence': ' I eat bread. ', 'example_translation': 'Tôi ăn bánh mì.'}
        response = self.client.patch(self.url, payload, format='json')
        self.assertEqual(response.status_code, 200)
        self.card.refresh_from_db()
        self.assertEqual(self.card.example_sentence, 'I eat bread.')
        self.assertEqual(AdminAuditLog.objects.get(action='edit_card_example').actor, self.staff)
        self.assertEqual(self.client.patch(self.url, payload, format='json').status_code, 409)
        response = self.client.patch(self.url, {**payload, 'version': response.data['version'], 'example_sentence': '', 'example_translation': ''}, format='json')
        self.assertEqual(response.status_code, 200)
        self.card.refresh_from_db()
        self.assertEqual(self.card.example_sentence, '')

    def test_rejects_bad_text_and_does_not_modify_vocabulary(self):
        version = self.client.get(self.url).data['version']
        for fields in ({'example_sentence': []}, {'example_sentence': 'x' * 2001}, {'example_sentence': '', 'example_translation': 'orphan'}):
            self.assertEqual(self.client.patch(self.url, {'version': version, **fields}, format='json').status_code, 400)
        response = self.client.patch(self.url, {'version': version, 'example_sentence': 'I eat.', 'front_content': 'changed'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.card.refresh_from_db()
        self.assertEqual(self.card.front_content, 'eat')
