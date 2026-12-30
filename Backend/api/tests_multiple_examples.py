from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from api.models import Card, User
from api.ai.schemas import normalize_flashcards
from api.services.upload_pipeline import validate_generated_cards


class MultipleExampleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = User.objects.create_user(username='multi-example-owner', is_staff=True)
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.examples = [
            {'sentence': 'I eat bread.', 'translation': 'Tôi ăn bánh mì.'},
            {'sentence': 'We eat rice.', 'translation': 'Chúng tôi ăn cơm.'},
            {'sentence': 'They eat here.', 'translation': ''},
        ]

    def create(self, examples=None):
        return self.client.post('/api/decks/create-manual/', {
            'title': 'Examples', 'front_lang': 'English', 'back_lang': 'Vietnamese',
            'cards': [{'front': 'eat', 'back': 'ăn', 'examples': self.examples if examples is None else examples}],
        }, format='json')

    def test_create_read_reorder_clear_and_legacy_mirror(self):
        response = self.create()
        self.assertEqual(response.status_code, 201)
        deck_id = response.data['id']
        card = response.data['cards'][0]
        self.assertEqual([e['sentence'] for e in card['examples']], [e['sentence'] for e in self.examples])
        self.assertEqual(card['example_sentence'], 'I eat bread.')
        updated = self.client.patch(f'/api/decks/{deck_id}/', {'cards': [{
            'id': card['id'], 'front_content': 'eat', 'back_content': 'ăn', 'examples': list(reversed(self.examples)),
        }]}, format='json')
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.data['cards'][0]['example_sentence'], 'They eat here.')
        reread = self.client.get(f'/api/decks/{deck_id}/')
        self.assertEqual(len(reread.data['cards'][0]['examples']), 3)
        cleared = self.client.patch(f'/api/decks/{deck_id}/', {'cards': [{
            'id': card['id'], 'front_content': 'eat', 'back_content': 'ăn', 'examples': [],
        }]}, format='json')
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(cleared.data['cards'][0]['examples'], [])
        self.assertEqual(Card.objects.get(pk=card['id']).example_sentence, '')

    def test_admin_version_includes_all_examples_and_legacy_edit_keeps_others(self):
        card_id = self.create().data['cards'][0]['id']
        url = f'/api/admin-console/card-examples/{card_id}/'
        original = self.client.get(url).data
        changed = [*self.examples[:2], {'sentence': 'They eat outside.', 'translation': ''}]
        saved = self.client.patch(url, {'version': original['version'], 'examples': changed}, format='json')
        self.assertEqual(saved.status_code, 200)
        self.assertNotEqual(saved.data['version'], original['version'])
        self.assertEqual(self.client.patch(url, {'version': original['version'], 'examples': []}, format='json').status_code, 409)
        legacy = self.client.patch(url, {'version': saved.data['version'], 'example_sentence': 'I eat fruit.'}, format='json')
        self.assertEqual(legacy.status_code, 200)
        self.assertEqual(len(legacy.data['examples']), 3)
        self.assertEqual(legacy.data['examples'][2]['sentence'], 'They eat outside.')

    def test_invalid_list_does_not_create_partial_deck(self):
        for examples in ({}, [{'sentence': '', 'translation': 'orphan'}], [{'sentence': 12}], self.examples * 8):
            self.assertEqual(self.create(examples).status_code, 400)
        self.assertFalse(Card.objects.exists())

    def test_ai_keeps_valid_sentences_and_merges_examples_for_duplicate_words(self):
        normalized = normalize_flashcards([{'front': 'eat', 'back': 'ăn', 'examples': [
            *self.examples, {'sentence': None}, {'sentence': 'I eat bread.', 'translation': 'Duplicate'},
        ]}])
        self.assertEqual(len(normalized[0]['examples']), 3)
        merged = validate_generated_cards([
            {'front': 'eat', 'back': 'ăn', 'examples': self.examples[:1]},
            {'front': 'eat', 'back': 'ăn', 'examples': self.examples[1:]},
        ])
        self.assertEqual(len(merged), 1)
        self.assertEqual(len(merged[0]['examples']), 3)

    def test_data_migration_copies_legacy_example_without_duplicates(self):
        from importlib import import_module
        from types import SimpleNamespace
        from django.apps import apps
        from django.db import connection
        from api.models import CardExample, Deck
        deck = Deck.objects.create(user=self.user, title='Legacy')
        card = Card.objects.create(deck=deck, front_content='eat', back_content='ăn', example_sentence='I eat bread.', example_translation='Tôi ăn bánh mì.')
        migrate = import_module('api.migrations.0043_copy_card_examples').copy_examples
        migrate(apps, SimpleNamespace(connection=connection))
        migrate(apps, SimpleNamespace(connection=connection))
        self.assertEqual(CardExample.objects.filter(card=card).count(), 1)
        self.assertEqual(card.examples.get().translation, 'Tôi ăn bánh mì.')
