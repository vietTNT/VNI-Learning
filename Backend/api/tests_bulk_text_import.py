from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from api.models import Card, Deck
from api.services.bulk_text_import import BulkImportError, parse_bulk_text


def payload(text, schema='japanese', column='tab', card='newline', **extra):
    return {
        'language_schema': schema, 'raw_text': text,
        'column_separator': column, 'card_separator': card, **extra,
    }


class BulkTextParserTests(SimpleTestCase):
    def test_missing_readings_do_not_reduce_95_importable_cards_to_59(self):
        rows = [f'単語{i}\t' + ('たんご' if i < 59 else '') + f'\tNghĩa {i}' for i in range(95)]
        result = parse_bulk_text(payload('\n'.join(rows)))
        self.assertEqual(result['summary']['valid'], 59)
        self.assertEqual(result['summary']['warning'], 36)
        self.assertEqual(result['summary']['importable'], 95)
        self.assertEqual(result['summary']['invalid'], 0)

    def test_alternative_spellings_without_reading_are_only_warnings(self):
        for term in ['レジ＜レジスター', 'かっこいい＜かっこうがいい']:
            with self.subTest(term=term):
                card = parse_bulk_text(payload(f'{term}\t\tnghĩa'))['cards'][0]
                self.assertEqual(card['status'], 'warning')
                self.assertEqual(card['errors'], [])

    def test_katakana_without_reading_is_importable(self):
        for term in ['チーム', 'クラスメート', 'アイデア／アイディア', 'プロフェッショナル ＞プロ', 'ｸﾞﾙｰﾌﾟ']:
            with self.subTest(term=term):
                card = parse_bulk_text(payload(f'{term}\t\tnghĩa'))['cards'][0]
                self.assertEqual(card['status'], 'warning')
                self.assertEqual(card['front_reading'], '')

    def test_mixed_kanji_without_reading_is_a_warning(self):
        card = parse_bulk_text(payload('チーム力\t\tnghĩa'))['cards'][0]
        self.assertEqual(card['status'], 'warning')

    def test_japanese_tab_newline_and_crlf(self):
        result = parse_bulk_text(payload('食べる\tたべる\tăn\r\n勉強\tべんきょう\thọc tập'))
        self.assertEqual(result['summary']['total'], 2)
        self.assertEqual(result['cards'][0]['front_reading'], 'たべる')

    def test_english_mapping_has_empty_reading(self):
        result = parse_bulk_text(payload('apple\tquả táo', schema='english'))
        self.assertEqual(result['cards'][0]['front_reading'], '')
        self.assertEqual(result['cards'][0]['back_content'], 'quả táo')

    def test_comma_quotes_and_unquoted_meaning_are_preserved(self):
        quoted = parse_bulk_text(payload('凹む,へこむ,"lõm, buồn, suy sụp"', column='comma'))
        unquoted = parse_bulk_text(payload('凹む,へこむ,lõm, buồn, suy sụp', column='comma'))
        self.assertEqual(quoted['cards'][0]['back_content'], 'lõm, buồn, suy sụp')
        self.assertEqual(unquoted['cards'][0]['back_content'], 'lõm,buồn,suy sụp')
        self.assertEqual(unquoted['cards'][0]['status'], 'warning')

    def test_custom_column_and_card_separators(self):
        result = parse_bulk_text(payload(
            'apple||quả táo###book||quyển sách', schema='english',
            column='custom', custom_column_separator='||',
            card='custom', custom_card_separator='###',
        ))
        self.assertEqual(result['summary']['total'], 2)

    def test_bom_header_and_empty_records_are_skipped(self):
        result = parse_bulk_text(payload('\ufeffKanji\tReading\tMeaning\n\n食べる\tたべる\tăn\n'))
        self.assertEqual(result['summary']['total'], 1)
        self.assertTrue(result['messages'])

    def test_first_data_row_is_not_mistaken_for_header(self):
        result = parse_bulk_text(payload('Word\tわーど\ttừ ngữ'))
        self.assertEqual(result['summary']['total'], 1)

    def test_missing_fields_and_unusual_reading_are_structured(self):
        result = parse_bulk_text(payload('食べる\t\tăn\n語\tKanji\tnghĩa'))
        self.assertEqual(result['cards'][0]['status'], 'warning')
        self.assertEqual(result['cards'][1]['status'], 'warning')

    def test_duplicate_uses_normalized_key_without_changing_display(self):
        result = parse_bulk_text(payload('Apple\tquả táo\n apple \ttrái táo', schema='english'))
        self.assertEqual(result['cards'][1]['status'], 'duplicate')
        self.assertEqual(result['cards'][0]['front_content'], 'Apple')

    def test_kana_only_japanese_term_is_valid(self):
        result = parse_bulk_text(payload('ありがとう\tありがとう\tcảm ơn'))
        self.assertEqual(result['cards'][0]['status'], 'valid')

    def test_malformed_quote_and_equal_separators_fail(self):
        with self.assertRaises(BulkImportError):
            parse_bulk_text(payload('a,"broken', schema='english', column='comma'))
        with self.assertRaises(BulkImportError):
            parse_bulk_text(payload('a,bro"ken"', schema='english', column='comma'))
        with self.assertRaises(BulkImportError):
            parse_bulk_text(payload('a|b', schema='english', column='custom', custom_column_separator='|', card='custom', custom_card_separator='|'))

    @override_settings(BULK_IMPORT_MAX_CHARACTERS=4)
    def test_character_limit_is_enforced(self):
        # Settings-backed limits are loaded at service import, so use a field limit here too.
        with self.assertRaises(BulkImportError):
            parse_bulk_text(payload('x' * 100_001, schema='english'))


class BulkImportApiTests(TestCase):
    def test_manual_save_keeps_all_95_cards_with_missing_readings(self):
        self.client.force_authenticate(self.user)
        cards = [{'front': f'単語{i}', 'reading': 'たんご' if i < 59 else '', 'back': f'Nghĩa {i}'} for i in range(95)]
        response = self.client.post('/api/decks/create-manual/', {
            'title': '95 thẻ', 'front_lang': 'Japanese', 'back_lang': 'Vietnamese', 'cards': cards,
        }, format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Deck.objects.get().cards.count(), 95)
        self.assertEqual(Deck.objects.get().cards.filter(front_reading='').count(), 36)

    def test_manual_save_accepts_katakana_without_reading(self):
        self.client.force_authenticate(self.user)
        response = self.client.post('/api/decks/create-manual/', {
            'title': 'Katakana', 'front_lang': 'Japanese', 'back_lang': 'Vietnamese',
            'cards': [{'front': 'チーム', 'reading': '', 'back': 'Đội'}],
        }, format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Deck.objects.get().cards.get().front_reading, '')

    def setUp(self):
        self.user = get_user_model().objects.create_user(username='bulk', email='bulk@example.com', password='Pass1234!')
        self.client = APIClient()

    def test_preview_requires_auth_and_never_writes_database(self):
        request = payload('apple\tquả táo', schema='english')
        self.assertEqual(self.client.post('/api/decks/bulk-import/preview/', request, format='json').status_code, 401)
        self.client.force_authenticate(self.user)
        response = self.client.post('/api/decks/bulk-import/preview/', {**request, 'owner': 999}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['schema']['column_count'], 2)
        self.assertFalse(Deck.objects.exists())
        self.assertFalse(Card.objects.exists())

    def test_manual_save_maps_japanese_reading_and_owner(self):
        self.client.force_authenticate(self.user)
        response = self.client.post('/api/decks/create-manual/', {
            'title': 'Nhật', 'front_lang': 'Japanese', 'back_lang': 'Vietnamese', 'owner': 999,
            'cards': [{'front': '食べる', 'reading': 'たべる', 'back': 'ăn'}],
        }, format='json')
        self.assertEqual(response.status_code, 201)
        deck = Deck.objects.get()
        self.assertEqual(deck.user, self.user)
        self.assertEqual(deck.cards.get().front_reading, 'たべる')

    def test_japanese_manual_save_persists_the_selected_level(self):
        self.client.force_authenticate(self.user)
        response = self.client.post('/api/decks/create-manual/', {
            'title': 'Japanese level', 'front_lang': 'Japanese', 'back_lang': 'Vietnamese', 'level': 'n3',
            'cards': [{'front': 'term', 'reading': 'reading', 'back': 'meaning'}],
        }, format='json')

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Deck.objects.get().level, Deck.Level.N3)

    def test_english_manual_save_remains_unclassified_when_a_level_is_supplied(self):
        self.client.force_authenticate(self.user)
        response = self.client.post('/api/decks/create-manual/', {
            'title': 'English', 'front_lang': 'English', 'back_lang': 'Vietnamese', 'level': 'n3',
            'cards': [{'front': 'apple', 'back': 'apple'}],
        }, format='json')

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Deck.objects.get().level, Deck.Level.UNCLASSIFIED)

    def test_japanese_manual_save_accepts_missing_reading(self):
        self.client.force_authenticate(self.user)
        response = self.client.post('/api/decks/create-manual/', {
            'title': 'Nhật', 'front_lang': 'Japanese', 'back_lang': 'Vietnamese',
            'cards': [{'front': '食べる', 'back': 'ăn'}],
        }, format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Deck.objects.get().cards.get().front_reading, '')

    @patch('api.views.Card.objects.bulk_create', side_effect=RuntimeError('db failed'))
    def test_manual_transaction_rolls_back(self, _bulk_create):
        self.client.force_authenticate(self.user)
        with self.assertRaises(RuntimeError):
            self.client.post('/api/decks/create-manual/', {
                'title': 'English', 'front_lang': 'English', 'back_lang': 'Vietnamese',
                'cards': [{'front': 'apple', 'back': 'quả táo'}],
            }, format='json')
        self.assertFalse(Deck.objects.exists())
