from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework.test import APITestCase

from api.models import Book, BookDeck, Deck


User = get_user_model()


class DeckSearchApiTests(APITestCase):
    @staticmethod
    def response_items(response):
        return response.data.get("results", []) if isinstance(response.data, dict) else response.data

    def setUp(self):
        self.owner = User.objects.create_user(
            username="search-owner",
            email="search-owner@gmail.com",
            password="safe-test-password",
        )
        self.other = User.objects.create_user(
            username="community-author",
            email="community-author@gmail.com",
            password="safe-test-password",
        )
        self.n2_owner = User.objects.create_user(
            username="n2-author",
            email="n2-author@gmail.com",
            password="safe-test-password",
        )
        Deck.objects.create(
            user=self.owner,
            title="Japanese N2",
            front_lang="Japanese",
            back_lang="Vietnamese",
        )
        Deck.objects.create(
            user=self.owner,
            title="English Basics",
            front_lang="English",
            back_lang="Vietnamese",
        )
        Deck.objects.create(
            user=self.other,
            title="Shared Korean",
            front_lang="Korean",
            back_lang="Vietnamese",
            is_public=True,
        )
        Deck.objects.create(
            user=self.n2_owner,
            title="Shared N2",
            level=Deck.Level.N2,
            front_lang="Japanese",
            back_lang="Vietnamese",
            is_public=True,
        )

    def test_personal_deck_search_is_scoped_to_the_authenticated_owner(self):
        self.client.force_authenticate(self.owner)

        response = self.client.get("/api/my-decks/", {"search": "Japanese"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual([deck["title"] for deck in self.response_items(response)], ["Japanese N2"])

    def test_community_search_supports_title_language_and_author(self):
        for keyword in ("Korean", "community-author"):
            with self.subTest(keyword=keyword):
                response = self.client.get("/api/community-decks/", {"search": keyword})
                self.assertEqual(response.status_code, 200)
                self.assertEqual([deck["title"] for deck in self.response_items(response)], ["Shared Korean"])

    def test_community_level_filter_is_applied_before_pagination(self):
        response = self.client.get("/api/community-decks/", {"level": "n2"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual([deck["title"] for deck in self.response_items(response)], ["Shared N2"])

    @override_settings(N2_BOOK_CREATOR_EMAIL="")
    def test_unconfigured_legacy_owner_does_not_match_blank_email(self):
        self.other.email = ""
        self.other.save(update_fields=["email"])
        response = self.client.get("/api/community-decks/")
        items = self.response_items(response)
        self.assertTrue(items)
        self.assertTrue(all(not deck["book_id"] for deck in items))

    @override_settings(N2_BOOK_CREATOR_EMAIL="legacy-owner@example.com")
    def test_community_decks_expose_book_membership_without_merging_decks(self):
        book_owner = User.objects.create_user(
            username="book-owner",
            email="legacy-owner@example.com",
            password="safe-test-password",
        )
        book_deck = Deck.objects.create(
            user=book_owner,
            title="Bài 1 – Từ vựng N2",
            is_public=True,
        )
        standalone_deck = Deck.objects.create(
            user=book_owner,
            title="Bài 39 – chương 4",
            is_public=True,
        )
        unrelated_deck = Deck.objects.create(
            user=self.other,
            title="Bài 1 – Bộ khác",
            is_public=True,
        )

        response = self.client.get("/api/community-decks/")
        items = {item["id"]: item for item in self.response_items(response)}

        self.assertEqual(items[book_deck.pk]["book_id"], "n2-dung-mori")
        self.assertEqual(items[standalone_deck.pk]["book_id"], "")
        self.assertEqual(items[unrelated_deck.pk]["book_id"], "")

    @override_settings(N2_BOOK_CREATOR_EMAIL="persisted-owner@gmail.com")
    def test_persisted_book_membership_does_not_hide_new_standalone_decks(self):
        owner = User.objects.create_user(
            username="persisted-owner",
            email="persisted-owner@gmail.com",
            password="safe-test-password",
        )
        linked_deck = Deck.objects.create(
            user=owner,
            title="Bài 1 – Từ vựng N2",
            level=Deck.Level.N2,
        )
        standalone_deck = Deck.objects.create(
            user=owner,
            title="Smoke test AI production 2",
            level=Deck.Level.N5,
        )
        book = Book.objects.create(
            owner=owner,
            name="Sách Từ Vựng N2",
            level=Book.Level.N2,
            cover_type=Book.CoverType.SYSTEM,
            cover_key="sakura_night_n2",
        )
        BookDeck.objects.create(book=book, deck=linked_deck, position=0)
        self.client.force_authenticate(owner)

        response = self.client.get("/api/my-decks/")
        items = {item["id"]: item for item in self.response_items(response)}

        self.assertEqual(items[linked_deck.pk]["book_id"], "n2-dung-mori")
        self.assertEqual(items[standalone_deck.pk]["book_id"], "")

    def test_custom_n2_book_is_not_classified_as_the_legacy_book(self):
        deck = Deck.objects.create(
            user=self.other,
            title="Custom N2 deck",
            level=Deck.Level.N2,
            is_public=True,
        )
        book = Book.objects.create(
            owner=self.other,
            name="My custom N2 book",
            level=Book.Level.N2,
            cover_type=Book.CoverType.SYSTEM,
            cover_key="sakura_night_n2",
            is_public=True,
        )
        BookDeck.objects.create(book=book, deck=deck, position=0)

        response = self.client.get("/api/community-decks/")
        items = {item["id"]: item for item in self.response_items(response)}

        self.assertEqual(items[deck.pk]["book_id"], "")

    @override_settings(N2_BOOK_CREATOR_EMAIL="private-owner@gmail.com")
    def test_private_legacy_book_hides_public_deck_from_community(self):
        owner = User.objects.create_user(
            username="private-owner",
            email="private-owner@gmail.com",
            password="safe-test-password",
        )
        deck = Deck.objects.create(
            user=owner,
            title="Bài 1",
            level=Deck.Level.N2,
            is_public=True,
        )
        book = Book.objects.create(
            owner=owner,
            name="Sách Từ Vựng N2",
            level=Book.Level.N2,
            cover_type=Book.CoverType.SYSTEM,
            cover_key="sakura_night_n2",
            is_public=False,
        )
        BookDeck.objects.create(book=book, deck=deck, position=0)

        response = self.client.get("/api/community-decks/")
        items = {item["id"]: item for item in self.response_items(response)}

        self.assertNotIn(deck.pk, items)
