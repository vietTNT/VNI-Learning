from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from api.ai.schemas import normalize_flashcards
from api.models import Card, User


class ExampleNormalizationTests(SimpleTestCase):
    def test_bad_optional_examples_never_drop_a_valid_card(self):
        for value in (None, [], {}, 12, 'x' * 2001, 'bad\x00text'):
            for skip_invalid in (False, True):
                with self.subTest(value=type(value), skip_invalid=skip_invalid):
                    cards = normalize_flashcards([{
                        'front': '食べる', 'back': 'ăn', 'example': value,
                        'example_translation': 'Ăn bánh mì.',
                    }], skip_invalid=skip_invalid)
                    self.assertEqual(len(cards), 1)
                    self.assertEqual(cards[0]['example'], '')
                    self.assertEqual(cards[0]['example_translation'], '')

    def test_sentence_survives_bad_translation_and_inflection(self):
        cards = normalize_flashcards([{
            'front': '食べる', 'back': 'ăn', 'example': ' パンを食べます。 ',
            'example_translation': [],
        }])
        self.assertEqual(cards[0]['example'], 'パンを食べます。')
        self.assertEqual(cards[0]['example_translation'], '')


class ExampleApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user(username='examples-owner'))

    def create(self, **optional):
        return self.client.post('/api/decks/create-manual/', {
            'title': 'Examples', 'front_lang': 'English', 'back_lang': 'Vietnamese',
            'cards': [{'front': 'eat', 'back': 'ăn', **optional}],
        }, format='json')

    def test_optional_examples_round_trip_and_can_be_cleared(self):
        for optional in ({}, {'example': ' I eat bread. '}, {
            'example': 'I eat bread.', 'example_translation': ' Tôi ăn bánh mì. ',
        }):
            response = self.create(**optional)
            self.assertEqual(response.status_code, 201)
            deck_id = response.data['id']
            card = dict(response.data['cards'][0])
            card.pop('examples', None)  # Simulate an older client sending only the legacy fields.
            self.assertEqual(card['example_sentence'], optional.get('example', '').strip())
            self.assertEqual(card['example_translation'], optional.get('example_translation', '').strip())
            reread = self.client.get(f'/api/decks/{deck_id}/')
            self.assertEqual(reread.data['cards'][0]['example_sentence'], card['example_sentence'])
            card.update(example_sentence='We eat rice.', example_translation='Chúng tôi ăn cơm.')
            updated = self.client.put(f'/api/decks/{deck_id}/', {'title': 'Examples', 'cards': [card]}, format='json')
            self.assertEqual(updated.status_code, 200)
            self.assertEqual(Card.objects.get(pk=card['id']).example_sentence, 'We eat rice.')
            card.update(example_sentence='', example_translation='')
            cleared = self.client.put(f'/api/decks/{deck_id}/', {'title': 'Examples', 'cards': [card]}, format='json')
            self.assertEqual(cleared.status_code, 200)
            self.assertEqual(Card.objects.get(pk=card['id']).example_sentence, '')

    def test_manual_invalid_examples_are_rejected_without_creating_deck(self):
        for optional in ({'example': []}, {'example': 'x' * 2001}, {'example_translation': 'orphan'}):
            self.assertEqual(self.create(**optional).status_code, 400)

    def test_update_validates_examples_and_preserves_omitted_fields(self):
        response = self.create(example='I eat bread.', example_translation='Tôi ăn bánh mì.')
        deck_id = response.data['id']
        card = response.data['cards'][0]
        base = {key: card[key] for key in ('id', 'front_content', 'back_content')}
        for fields in ({'example_sentence': []}, {'example_translation': 123}, {'example_sentence': ''}):
            response = self.client.patch(f'/api/decks/{deck_id}/', {'cards': [{**base, **fields}]}, format='json')
            self.assertEqual(response.status_code, 400)
            self.assertEqual(Card.objects.get(pk=card['id']).example_sentence, 'I eat bread.')
        response = self.client.patch(f'/api/decks/{deck_id}/', {'cards': [base]}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Card.objects.get(pk=card['id']).example_sentence, 'I eat bread.')

    @patch('api.views.generate_flashcards')
    def test_ai_keeps_cards_with_missing_or_malformed_examples(self, generate):
        generate.return_value = [
            {'front': 'eat', 'back': 'ăn', 'example': 'I eat bread.', 'example_translation': 'Tôi ăn bánh mì.'},
            {'front': 'drink', 'back': 'uống'},
            {'front': 'sleep', 'back': 'ngủ', 'example': None, 'example_translation': 'orphan'},
        ]
        response = self.client.post('/api/decks/create-ai/', {
            'title': 'AI examples', 'front_lang': 'English', 'back_lang': 'Vietnamese',
            'files': [SimpleUploadedFile('words.txt', b'eat - I eat bread.\ndrink\nsleep', content_type='text/plain')],
        }, format='multipart')
        self.assertEqual(response.status_code, 201)
        cards = {card['front_content']: card for card in response.data['cards']}
        self.assertEqual(set(cards), {'eat', 'drink', 'sleep'})
        self.assertEqual(cards['eat']['example_sentence'], 'I eat bread.')
        for word in ('drink', 'sleep'):
            self.assertEqual(cards[word]['example_sentence'], '')
            self.assertEqual(cards[word]['example_translation'], '')
