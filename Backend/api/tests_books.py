from io import BytesIO
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from PIL import Image
from rest_framework.test import APITestCase

from api.models import Book, BookDeck, Card, Deck, User


def image_upload(name='cover.png', image_format='PNG', content_type='image/png'):
    content = BytesIO()
    Image.new('RGB', (8, 8), color='pink').save(content, format=image_format)
    return SimpleUploadedFile(name, content.getvalue(), content_type=content_type)


class BookApiTests(APITestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username='owner', password='safe-test-password')
        self.other = User.objects.create_user(username='other', password='safe-test-password')
        self.deck_one = Deck.objects.create(user=self.owner, title='Từ vựng N2', level=Deck.Level.N2)
        self.deck_two = Deck.objects.create(user=self.owner, title='Ngữ pháp N2', level=Deck.Level.N2)
        self.n5_deck = Deck.objects.create(user=self.owner, title='Kana N5', level=Deck.Level.N5)
        self.foreign_deck = Deck.objects.create(user=self.other, title='Không thuộc sở hữu', level=Deck.Level.N2)
        Card.objects.bulk_create([
            Card(deck=self.deck_one, front_content='一', back_content='một'),
            Card(deck=self.deck_one, front_content='二', back_content='hai'),
            Card(deck=self.deck_two, front_content='三', back_content='ba'),
        ])
        self.payload = {
            'name': '  Sách N2 Tổng Hợp  ',
            'description': 'Các bộ thẻ quan trọng',
            'level': 'n2',
            'cover': {'type': 'system', 'key': 'sakura_night_n2'},
            'deck_ids': [self.deck_two.id, self.deck_one.id],
        }

    def authenticate(self):
        self.client.force_authenticate(self.owner)

    def test_book_endpoints_require_authentication(self):
        for method, path, data in (
            ('get', '/api/my-decks/', None),
            ('get', '/api/book-covers/', None),
            ('get', '/api/books/', None),
            ('post', '/api/books/', self.payload),
            ('post', '/api/decks/bulk-public/', {'deck_ids': [self.deck_one.id], 'is_public': True}),
        ):
            with self.subTest(method=method, path=path):
                response = getattr(self.client, method)(path, data, format='json')
                self.assertEqual(response.status_code, 401)

    def test_bulk_publication_repairs_a_partially_published_38_deck_book(self):
        self.authenticate()
        decks = list(Deck.objects.bulk_create([
            Deck(
                user=self.owner,
                title=f'Bài {index + 1}',
                level=Deck.Level.N2,
                is_public=index < 26,
            )
            for index in range(38)
        ]))

        response = self.client.post(
            '/api/decks/bulk-public/',
            {'deck_ids': [deck.id for deck in decks], 'is_public': True},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data, {'status': 'success', 'is_public': True, 'updated_count': 38})
        self.assertEqual(Deck.objects.filter(id__in=[deck.id for deck in decks], is_public=True).count(), 38)

    @override_settings(N2_BOOK_CREATOR_EMAIL='legacy-owner@example.com')
    def test_legacy_book_publication_resolves_every_deck_on_the_server(self):
        legacy_owner = User.objects.create_user(
            username='legacy-owner',
            email='legacy-owner@example.com',
            password='safe-test-password',
        )
        decks = list(Deck.objects.bulk_create([
            Deck(
                user=legacy_owner,
                title=f'Bài {index + 1}',
                level=Deck.Level.N2,
                is_public=index < 12,
            )
            for index in range(38)
        ]))
        standalone = Deck.objects.create(
            user=legacy_owner,
            title='Bài 39 – chương 4',
            level=Deck.Level.N2,
            is_public=False,
        )
        self.client.force_authenticate(legacy_owner)

        responses = [
            self.client.post(
                '/api/decks/bulk-public/',
                {'book_id': 'n2-dung-mori', 'is_public': True},
                format='json',
            )
            for _ in range(2)
        ]

        for response in responses:
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(
                response.data,
                {'status': 'success', 'is_public': True, 'updated_count': 38},
            )
        self.assertEqual(
            Deck.objects.filter(id__in=[deck.id for deck in decks], is_public=True).count(),
            38,
        )
        standalone.refresh_from_db()
        self.assertFalse(standalone.is_public)

        self.client.force_authenticate(None)
        community = self.client.get('/api/community-decks/', {'level': 'n2'})
        self.assertEqual(community.status_code, 200, community.data)
        self.assertEqual(community.data['count'], 38)
        self.assertTrue(all(
            row['book_id'] == 'n2-dung-mori'
            for row in community.data['results']
        ))

    @override_settings(N2_BOOK_CREATOR_EMAIL='persisted-owner@example.com')
    def test_persisted_book_publication_does_not_publish_standalone_decks(self):
        owner = User.objects.create_user(
            username='persisted-owner',
            email='persisted-owner@example.com',
            password='safe-test-password',
        )
        linked = Deck.objects.create(
            user=owner,
            title='Bài 1',
            level=Deck.Level.N2,
            is_public=False,
        )
        standalone = Deck.objects.create(
            user=owner,
            title='Smoke test AI production 2',
            level=Deck.Level.N5,
            is_public=False,
        )
        book = Book.objects.create(
            owner=owner,
            name='Sách Từ Vựng N2',
            level=Book.Level.N2,
            cover_type=Book.CoverType.SYSTEM,
            cover_key='sakura_night_n2',
        )
        BookDeck.objects.create(book=book, deck=linked, position=0)
        self.client.force_authenticate(owner)

        response = self.client.post(
            '/api/decks/bulk-public/',
            {'book_id': 'n2-dung-mori', 'is_public': True},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['updated_count'], 1)
        linked.refresh_from_db()
        standalone.refresh_from_db()
        self.assertTrue(linked.is_public)
        self.assertFalse(standalone.is_public)

    def test_bulk_publication_rejects_foreign_decks_without_partial_updates(self):
        self.authenticate()
        self.deck_one.is_public = False
        self.deck_one.save(update_fields=['is_public'])

        response = self.client.post(
            '/api/decks/bulk-public/',
            {
                'deck_ids': [self.deck_one.id, self.foreign_deck.id],
                'is_public': True,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.deck_one.refresh_from_db()
        self.assertFalse(self.deck_one.is_public)

    def test_create_book_trims_name_deduplicates_decks_and_calculates_totals(self):
        self.authenticate()
        self.payload['deck_ids'] = [self.deck_two.id, self.deck_one.id, self.deck_two.id]

        response = self.client.post('/api/books/', self.payload, format='json')

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['name'], 'Sách N2 Tổng Hợp')
        self.assertEqual(response.data['deck_count'], 2)
        self.assertEqual(response.data['total_card_count'], 3)
        self.assertEqual(
            [row['id'] for row in response.data['ordered_decks']],
            [self.deck_two.id, self.deck_one.id],
        )
        self.assertEqual(
            list(BookDeck.objects.values_list('position', flat=True)),
            [0, 1],
        )

    def test_create_validation_rejects_blank_name_long_description_invalid_level_and_no_decks(self):
        self.authenticate()
        invalid_values = (
            ('name', '   '),
            ('description', 'x' * 201),
            ('level', 'n0'),
            ('deck_ids', []),
        )
        for field, value in invalid_values:
            with self.subTest(field=field):
                payload = {**self.payload, field: value}
                response = self.client.post('/api/books/', payload, format='json')
                self.assertEqual(response.status_code, 400)
        self.assertFalse(Book.objects.exists())

    def test_create_rejects_foreign_or_deleted_deck(self):
        self.authenticate()
        deleted_id = self.n5_deck.id
        self.n5_deck.delete()
        for deck_id in (self.foreign_deck.id, deleted_id):
            with self.subTest(deck_id=deck_id):
                payload = {**self.payload, 'deck_ids': [deck_id]}
                response = self.client.post('/api/books/', payload, format='json')
                self.assertEqual(response.status_code, 400)
        self.assertFalse(Book.objects.exists())

    def test_create_rejects_unknown_system_cover_key(self):
        self.authenticate()
        payload = {**self.payload, 'cover': {'type': 'system', 'key': 'https://attacker.invalid/a.png'}}

        response = self.client.post('/api/books/', payload, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Book.objects.exists())

    @patch('api.serializers.BookDeck.objects.bulk_create')
    def test_relation_failure_rolls_back_book(self, bulk_create):
        self.authenticate()
        bulk_create.side_effect = RuntimeError('database failure')

        with self.assertRaises(RuntimeError):
            self.client.post('/api/books/', self.payload, format='json')

        self.assertFalse(Book.objects.exists())
        self.assertFalse(BookDeck.objects.exists())

    def test_delete_book_does_not_delete_decks(self):
        self.authenticate()
        response = self.client.post('/api/books/', self.payload, format='json')
        book_id = response.data['id']

        response = self.client.delete(f'/api/books/{book_id}/')

        self.assertEqual(response.status_code, 204)
        self.assertFalse(Book.objects.filter(id=book_id).exists())
        self.assertEqual(Deck.objects.filter(id__in=[self.deck_one.id, self.deck_two.id]).count(), 2)

    def test_update_book_replaces_editable_fields_and_ordered_decks(self):
        self.authenticate()
        book_id = self.client.post('/api/books/', self.payload, format='json').data['id']
        update_payload = {
            'name': 'Sách N5 đã sửa',
            'description': 'Nội dung mới',
            'level': 'n5',
            'cover': {'type': 'system', 'key': 'fuji_sunrise'},
            'deck_ids': [self.n5_deck.id, self.deck_one.id],
        }

        response = self.client.put(f'/api/books/{book_id}/', update_payload, format='json')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['name'], 'Sách N5 đã sửa')
        self.assertEqual(response.data['level'], 'n5')
        self.assertEqual(
            [row['id'] for row in response.data['ordered_decks']],
            [self.n5_deck.id, self.deck_one.id],
        )

    def test_update_book_rejects_foreign_decks_without_changing_the_book(self):
        self.authenticate()
        book_id = self.client.post('/api/books/', self.payload, format='json').data['id']
        update_payload = {
            **self.payload,
            'name': 'Không được lưu',
            'deck_ids': [self.deck_one.id, self.foreign_deck.id],
        }

        response = self.client.put(f'/api/books/{book_id}/', update_payload, format='json')

        self.assertEqual(response.status_code, 400)
        book = Book.objects.get(id=book_id)
        self.assertEqual(book.name, 'Sách N2 Tổng Hợp')
        self.assertEqual(
            list(book.book_decks.order_by('position').values_list('deck_id', flat=True)),
            [self.deck_two.id, self.deck_one.id],
        )

    def test_delete_deck_removes_only_its_book_relation(self):
        self.authenticate()
        book_id = self.client.post('/api/books/', self.payload, format='json').data['id']

        self.deck_one.delete()

        self.assertTrue(Book.objects.filter(id=book_id).exists())
        self.assertEqual(
            list(BookDeck.objects.filter(book_id=book_id).values_list('deck_id', flat=True)),
            [self.deck_two.id],
        )

    def test_books_are_visible_only_to_their_owner(self):
        self.authenticate()
        book_id = self.client.post('/api/books/', self.payload, format='json').data['id']
        self.client.force_authenticate(self.other)

        detail = self.client.get(f'/api/books/{book_id}/')
        listed = self.client.get('/api/books/')

        self.assertEqual(detail.status_code, 404)
        self.assertEqual(listed.data['results'], [])

    def test_owner_can_publish_book_and_community_can_read_it(self):
        self.authenticate()
        book_id = self.client.post('/api/books/', self.payload, format='json').data['id']

        toggle = self.client.post(f'/api/books/{book_id}/toggle-public/')

        self.assertEqual(toggle.status_code, 200, toggle.data)
        self.assertTrue(toggle.data['is_public'])

        public_list = self.client.get('/api/community-books/', {'level': 'n2'})
        self.assertEqual(public_list.status_code, 200, public_list.data)
        self.assertEqual([item['id'] for item in public_list.data['results']], [book_id])
        self.assertTrue(public_list.data['results'][0]['is_public'])

        owner_detail = self.client.get(f'/api/books/{book_id}/')
        self.assertEqual(
            public_list.data['results'][0]['deck_count'],
            owner_detail.data['deck_count'],
        )
        self.assertEqual(
            public_list.data['results'][0]['total_card_count'],
            owner_detail.data['total_card_count'],
        )

        self.client.force_authenticate(None)
        public_detail = self.client.get(f'/api/community-books/{book_id}/')
        self.assertEqual(public_detail.status_code, 200, public_detail.data)
        self.assertEqual(public_detail.data['name'], self.payload['name'].strip())
        self.assertEqual(len(public_detail.data['ordered_decks']), 2)

    def test_public_book_makes_its_flashcards_readable_without_publishing_each_deck(self):
        self.authenticate()
        book_id = self.client.post('/api/books/', self.payload, format='json').data['id']
        self.client.post(f'/api/books/{book_id}/toggle-public/')
        self.client.force_authenticate(None)

        response = self.client.get(f'/api/decks/{self.deck_one.id}/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['cards'][0]['back_content'], Card.objects.get(deck=self.deck_one, id=self.deck_one.cards.order_by('id').first().id).back_content)

    def test_only_book_owner_can_toggle_public_state(self):
        self.authenticate()
        book_id = self.client.post('/api/books/', self.payload, format='json').data['id']
        self.client.force_authenticate(self.other)

        response = self.client.post(f'/api/books/{book_id}/toggle-public/')

        self.assertEqual(response.status_code, 404)

    def test_private_book_hides_previously_public_decks_and_denies_direct_access(self):
        Deck.objects.filter(pk__in=[self.deck_one.pk, self.n5_deck.pk]).update(is_public=True)
        self.authenticate()
        book_id = self.client.post('/api/books/', self.payload, format='json').data['id']
        self.client.post(f'/api/books/{book_id}/toggle-public/')
        response = self.client.post(f'/api/books/{book_id}/toggle-public/')
        self.assertFalse(response.data['is_public'])
        card = self.deck_one.cards.order_by('id').first()

        for viewer in (None, self.other, self.owner):
            self.client.force_authenticate(viewer)
            community = self.client.get('/api/community-decks/')
            self.assertEqual([row['id'] for row in community.data['results']], [self.n5_deck.id])
            detail = self.client.get(f'/api/decks/{self.deck_one.id}/')
            self.assertEqual(detail.status_code, 200 if viewer == self.owner else 404)
            self.assertEqual(self.client.get(f'/api/community-books/{book_id}/').status_code, 404)

        self.client.force_authenticate(self.other)
        for suffix in ('reviews/due/', 'progress/'):
            self.assertEqual(self.client.get(f'/api/decks/{self.deck_one.id}/{suffix}').status_code, 404)
        for suffix, payload in (('review', {'rating': 'good'}), ('progress', {'status': 'known'})):
            self.assertEqual(self.client.post(f'/api/cards/{card.id}/{suffix}/', payload).status_code, 404)

        self.authenticate()
        self.client.post(f'/api/books/{book_id}/toggle-public/')
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(f'/api/decks/{self.deck_one.id}/').status_code, 200)

    def test_adding_public_deck_to_private_book_immediately_hides_it(self):
        self.deck_one.is_public = True
        self.deck_one.save(update_fields=['is_public'])
        self.authenticate()
        self.client.post('/api/books/', self.payload, format='json')
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get('/api/community-decks/').data['results'], [])
        self.assertEqual(self.client.get(f'/api/decks/{self.deck_one.id}/').status_code, 404)

    def test_private_book_cards_are_excluded_from_public_distractor_pool(self):
        from api.services.test_mode import _candidate_cards, _candidate_pool_for_test
        from api.models import LearnSession

        self.deck_one.is_public = True
        self.deck_one.save(update_fields=['is_public'])
        self.authenticate()
        self.client.post('/api/books/', self.payload, format='json')
        own_card = Card.objects.create(deck=self.foreign_deck, front_content='四', back_content='bốn')
        direction = LearnSession.Direction.FRONT_TO_BACK
        with override_settings(DISTRACTOR_ALLOW_PUBLIC_POOL=True):
            candidates = _candidate_cards(self.other, own_card, direction)
            pool = _candidate_pool_for_test(self.other, [{'card': own_card, 'direction': direction}])
        self.assertFalse(any(card.deck_id == self.deck_one.id for card in candidates))
        self.assertFalse(any(card.deck_id == self.deck_one.id for card in pool))

    def test_my_decks_supports_level_filter_and_search(self):
        self.authenticate()

        filtered = self.client.get('/api/my-decks/', {'level': 'n2'})
        searched = self.client.get('/api/my-decks/', {'search': 'Kana'})

        self.assertEqual({row['level'] for row in filtered.data['results']}, {'n2'})
        self.assertEqual([row['name'] for row in searched.data['results']], ['Kana N5'])
        self.assertIn('icon_or_cover', searched.data['results'][0])

    def test_my_decks_can_return_oldest_decks_first_for_lesson_pagination(self):
        self.authenticate()

        response = self.client.get('/api/my-decks/', {'ordering': 'created_at,id'})

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            [row['id'] for row in response.data['results']],
            [self.deck_one.id, self.deck_two.id, self.n5_deck.id],
        )

    def test_book_list_filters_by_level_and_search_on_the_server(self):
        self.authenticate()
        matching = Book.objects.create(
            owner=self.owner,
            name='Sổ tay N2 cần tìm',
            description='Ôn từ vựng',
            level=Book.Level.N2,
            cover_type=Book.CoverType.SYSTEM,
            cover_key='sakura_night_n2',
        )
        Book.objects.create(
            owner=self.owner,
            name='Sổ tay N3',
            description='Không khớp',
            level=Book.Level.N3,
            cover_type=Book.CoverType.SYSTEM,
            cover_key='sakura_night_n2',
        )

        response = self.client.get('/api/books/', {'level': 'n2', 'search': 'cần tìm'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual([row['id'] for row in response.data['results']], [matching.id])

    def test_deck_listing_bounds_client_requested_page_size(self):
        self.authenticate()
        Deck.objects.bulk_create([
            Deck(user=self.owner, title=f'Paginated {index}')
            for index in range(30)
        ])

        response = self.client.get('/api/my-decks/', {'page_size': 999})

        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(response.data['results']), 24)
        self.assertIsNotNone(response.data['next'])

    def test_book_list_does_not_issue_per_book_or_per_deck_queries(self):
        self.authenticate()
        for index in range(6):
            book = Book.objects.create(
                owner=self.owner,
                name=f'Book {index}',
                level=Book.Level.N2,
                cover_type=Book.CoverType.SYSTEM,
                cover_key='sakura_night_n2',
            )
            BookDeck.objects.bulk_create([
                BookDeck(book=book, deck=self.deck_one, position=0),
                BookDeck(book=book, deck=self.deck_two, position=1),
            ])

        with CaptureQueriesContext(connection) as captured:
            response = self.client.get('/api/books/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data['results']), 6)
        self.assertLessEqual(len(captured), 4)

    def test_book_cover_catalog_is_an_allowlist(self):
        self.authenticate()
        response = self.client.get('/api/book-covers/')

        self.assertEqual(response.status_code, 200)
        self.assertIn('sakura_night_n2', {item['key'] for item in response.data['results']})
        self.assertTrue(all(set(item) == {'key', 'label'} for item in response.data['results']))


class CustomBookCoverTests(APITestCase):
    def setUp(self):
        self.private_directory = TemporaryDirectory()
        self.settings_override = override_settings(
            PRIVATE_MEDIA_ROOT=self.private_directory.name,
            BOOK_COVER_MAX_BYTES=1024 * 1024,
            BOOK_COVER_MAX_PIXELS=1000,
        )
        self.settings_override.enable()
        self.owner = User.objects.create_user(username='cover-owner', password='safe-test-password')
        self.other = User.objects.create_user(username='cover-other', password='safe-test-password')
        self.deck = Deck.objects.create(user=self.owner, title='Cover deck')
        self.client.force_authenticate(self.owner)

    def tearDown(self):
        self.settings_override.disable()
        self.private_directory.cleanup()

    def test_custom_cover_is_validated_stored_privately_and_owner_protected(self):
        response = self.client.post(
            '/api/books/',
            {
                'name': 'Custom cover',
                'description': '',
                'level': 'n5',
                'cover': '{"type":"custom"}',
                'cover_file': image_upload(),
                'deck_ids': [self.deck.id],
            },
            format='multipart',
        )

        self.assertEqual(response.status_code, 201, response.data)
        book = Book.objects.get(pk=response.data['id'])
        self.assertNotIn('cover.png', book.cover_image.name)
        self.assertTrue(book.cover_image.storage.exists(book.cover_image.name))
        cover_response = self.client.get(response.data['cover_url'])
        self.assertEqual(cover_response.status_code, 200)
        cover_response.close()
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(response.data['cover_url']).status_code, 404)
        book.cover_image.storage.delete(book.cover_image.name)

    def test_custom_cover_rejects_declared_mime_that_does_not_match_bytes(self):
        response = self.client.post(
            '/api/books/',
            {
                'name': 'Bad MIME',
                'level': 'n5',
                'cover': '{"type":"custom"}',
                'cover_file': image_upload(content_type='image/jpeg'),
                'deck_ids': [self.deck.id],
            },
            format='multipart',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Book.objects.exists())
