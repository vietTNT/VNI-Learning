from django.test import TestCase
from rest_framework.test import APIClient
from api.models import User, Deck, Card
from api.services.card_examples import replace_examples


class AdminExampleReadingsTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username='reading-owner')
        self.admin = User.objects.create_user(username='reading-admin', is_staff=True)
        self.card = Card.objects.create(deck=Deck.objects.create(user=self.owner, title='Words'), front_content='剥く', back_content='Bóc')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.url = f'/api/admin-console/card-examples/{self.card.pk}/'

    def test_admin_saves_reading_and_version_includes_it(self):
        original = self.client.get(self.url).data
        payload = {'version': original['version'], 'examples': [{'sentence': '皮を剥く。', 'reading': 'かわをむく。', 'translation': 'Bóc vỏ.'}]}
        result = self.client.patch(self.url, payload, format='json')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.card.examples.get().reading, 'かわをむく。')
        self.assertEqual(self.client.get(self.url).data['examples'][0]['reading'], 'かわをむく。')
        self.assertNotEqual(original['version'], result.data['version'])
        payload['version'] = result.data['version']
        payload['examples'][0]['reading'] = 'bad\x00text'
        self.assertEqual(self.client.patch(self.url, payload, format='json').status_code, 400)
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.patch(self.url, payload, format='json').status_code, 403)

    def test_ordinary_editor_cannot_overwrite_admin_reading(self):
        replace_examples(self.card, [{'sentence': '皮を剥く。', 'reading': 'かわをむく。', 'translation': ''}])
        self.client.force_authenticate(self.owner)
        response = self.client.patch(f'/api/decks/{self.card.deck_id}/', {'cards': [{'id': self.card.pk, 'front_content': '剥く', 'back_content': 'Bóc', 'examples': [{'sentence': '皮を剥く。', 'reading': 'invalid', 'translation': 'Bóc vỏ.'}]}]}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.card.examples.get().reading, 'かわをむく。')

    def test_mixed_japanese_reading_is_accepted_and_preserved(self):
        reading = 'コンビニで パンを3つ買います。'
        version = self.client.get(self.url).data['version']
        response = self.client.patch(self.url, {'version': version, 'examples': [{
            'sentence': 'コンビニでパンを3つ買います。', 'reading': reading, 'translation': '',
        }]}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.card.examples.get().reading, reading)
