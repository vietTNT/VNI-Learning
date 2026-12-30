from django.test import TestCase
from rest_framework.test import APIClient
from api.models import Card, Deck, User, AdminAuditLog


class DeckExampleImportTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username='bulk-owner')
        self.staff = User.objects.create_user(username='bulk-staff', is_staff=True)
        self.deck = Deck.objects.create(user=self.owner, title='N3')
        self.first = Card.objects.create(deck=self.deck, front_content='剥く', back_content='Bóc')
        self.second = Card.objects.create(deck=self.deck, front_content='積もる', back_content='Tích tụ')
        self.client = APIClient()
        self.client.force_authenticate(self.staff)
        self.url = f'/api/admin-console/decks/{self.deck.pk}/example-import/'

    def preview(self, text):
        response = self.client.post(self.url, {'action': 'preview', 'text': text}, format='json')
        self.assertEqual(response.status_code, 200)
        return response.data['groups']

    def test_maps_all_words_and_saves_exact_conjugated_highlight(self):
        groups = self.preview('剥く\nCâu: 皮を剥く。\nĐọc: かわをむく。\nNghĩa: Bóc vỏ.\n---\n積もる\nCâu: 雪が[[積もった]]。')
        self.assertEqual(groups[0]['card_id'], self.first.pk)
        self.assertEqual(groups[1]['examples'][0]['sentence'], '雪が積もった。')
        self.assertEqual(groups[1]['examples'][0]['highlight'], {'start': 2, 'end': 6, 'text': '積もった'})
        self.assertFalse(self.first.examples.exists())
        saved = self.client.post(self.url, {'action': 'save', 'groups': groups}, format='json')
        self.assertEqual([row['status'] for row in saved.data['results']], ['saved', 'saved'])
        self.assertEqual(self.first.examples.get().highlight['text'], '剥く')
        self.assertEqual(AdminAuditLog.objects.filter(action='bulk_import_card_examples').count(), 2)
        retry = self.client.post(self.url, {'action': 'save', 'groups': groups}, format='json')
        self.assertTrue(all(row['status'] == 'error' for row in retry.data['results']))
        self.assertEqual(self.first.examples.count(), 1)

    def test_ambiguous_missing_and_bad_markers_require_review(self):
        Card.objects.create(deck=self.deck, front_content='剥く', back_content='Khác')
        groups = self.preview('剥く\nCâu: 皮を剥く。\n---\n不明\nCâu: 文です。\n---\n積もる\nCâu: 雪が[[積もる。')
        self.assertTrue(all(group['errors'] for group in groups))
        self.assertIsNone(groups[0]['card_id'])

    def test_partial_save_conflict_and_wrong_deck_cannot_write(self):
        groups = self.preview('剥く\nCâu: 皮を剥く。\n---\n積もる\nCâu: 雪が積もる。')
        Card.objects.filter(pk=self.first.pk).update(back_content='Changed')
        result = self.client.post(self.url, {'action': 'save', 'groups': groups}, format='json')
        self.assertEqual([row['status'] for row in result.data['results']], ['error', 'saved'])
        other = Card.objects.create(deck=Deck.objects.create(user=self.owner, title='Other'), front_content='別', back_content='Khác')
        groups[0]['card_id'] = other.pk
        result = self.client.post(self.url, {'action': 'save', 'groups': groups[:1]}, format='json')
        self.assertEqual(result.data['results'][0]['status'], 'error')
        self.assertFalse(other.examples.exists())
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.post(self.url, {'action': 'preview', 'text': 'x'}, format='json').status_code, 403)

    def test_append_duplicate_skip_and_supplement_preserve_existing(self):
        from api.services.card_examples import replace_examples
        replace_examples(self.first, [{'sentence': '皮を剥く。', 'translation': 'Giữ nghĩa này'}])
        groups = self.preview('剥く\nCâu: 皮を剥く。\nĐọc: かわをむく。\nNghĩa: Nghĩa mới')
        self.assertEqual(groups[0]['skipped'], 1)
        response = self.client.post(self.url, {'action': 'save', 'groups': groups, 'supplement': True}, format='json')
        self.assertEqual(response.data['results'][0]['updated'], 1)
        example = self.first.examples.get()
        self.assertEqual(example.translation, 'Giữ nghĩa này')
        self.assertEqual(example.reading, 'かわをむく。')
        self.assertEqual(example.highlight['text'], '剥く')

    def test_matches_beyond_first_page_and_rejects_overflow(self):
        added = Card.objects.bulk_create([Card(deck=self.deck, front_content=f'語{i}', back_content='Từ') for i in range(100)])
        groups = self.preview('語99\nCâu: 語99です。')
        self.assertEqual(groups[0]['card_id'], added[-1].pk)
        from api.services.card_examples import replace_examples
        replace_examples(self.first, [{'sentence': f'Câu {i}', 'translation': ''} for i in range(20)])
        groups = self.preview('剥く\nCâu: 皮を剥く。')
        self.assertTrue(groups[0]['errors'])
        response = self.client.post(self.url, {'action': 'save', 'groups': groups}, format='json')
        self.assertEqual(response.data['results'][0]['status'], 'error')
        self.assertEqual(self.first.examples.count(), 20)
