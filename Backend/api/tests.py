from django.test import SimpleTestCase
from django.urls import reverse


class ApiRoutingSmokeTests(SimpleTestCase):
    def test_core_api_routes_are_registered(self):
        self.assertEqual(reverse("register"), "/api/register/")
        self.assertEqual(reverse("my_decks"), "/api/my-decks/")
        self.assertEqual(reverse("community_decks"), "/api/community-decks/")
        self.assertEqual(reverse("community_books"), "/api/community-books/")
