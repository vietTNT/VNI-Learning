from django.test import TestCase
from rest_framework.test import APIClient
from api.models import Card, Deck, User


class ExampleHighlightTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='highlight-owner')
        self.staff = User.objects.create_user(username='highlight-admin', is_staff=True)
        self.card = Card.objects.create(deck=Deck.objects.create(user=self.user, title='Words'), front_content='剥く', back_content='Bóc')
        self.client = APIClient()
        self.client.force_authenticate(self.staff)
        self.url = f'/api/admin-console/card-examples/{self.card.pk}/'
        self.sentence = '🍎皮を剥きます。'
        self.highlight = {'start': 3, 'end': 7, 'text': '剥きます'}

    def save(self, highlight, sentence=None):
        version = self.client.get(self.url).data['version']
        return self.client.patch(self.url, {'version': version, 'examples': [{
            'sentence': sentence or self.sentence, 'translation': '', 'highlight': highlight,
        }]}, format='json')

    def test_round_trip_and_clear(self):
        saved = self.save(self.highlight)
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(self.card.examples.get().highlight, self.highlight)
        self.assertEqual(self.client.get(self.url).data['examples'][0]['highlight'], self.highlight)
        old_version = saved.data['version']
        cleared = self.save(None)
        self.assertEqual(cleared.status_code, 200)
        self.assertIsNone(self.card.examples.get().highlight)
        self.assertNotEqual(old_version, cleared.data['version'])

    def test_invalid_ranges_and_changed_sentences_rejected(self):
        for mark in ({'start': -1, 'end': 7, 'text': '剥きます'}, {'start': 3, 'end': 99, 'text': '剥きます'},
                     {'start': True, 'end': 7, 'text': '剥きます'}, {'start': 3, 'end': 7, 'text': 'wrong'}):
            self.assertEqual(self.save(mark).status_code, 400)
        self.assertEqual(self.save(self.highlight, '違う文。').status_code, 400)

    def test_ordinary_editor_preserves_mark_only_for_unchanged_sentence(self):
        self.assertEqual(self.save(self.highlight).status_code, 200)
        self.client.force_authenticate(self.user)
        self.assertEqual(self.client.patch(self.url, {}, format='json').status_code, 403)
        url = f'/api/decks/{self.card.deck_id}/'
        for sentence, expected in ((self.sentence, self.highlight), ('新しい文。', None)):
            response = self.client.patch(url, {'cards': [{'id': self.card.pk, 'front_content': '剥く', 'back_content': 'Bóc',
                'examples': [{'sentence': sentence, 'translation': 'Nghĩa mới', 'highlight': {'start': 0, 'end': 1, 'text': 'x'}}]}]}, format='json')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(self.card.examples.get().highlight, expected)
