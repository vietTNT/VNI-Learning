from datetime import timedelta
from unittest.mock import ANY, patch

from django.test import TestCase, override_settings
from django.db import OperationalError
from django.utils import timezone
from google.auth.exceptions import GoogleAuthError, TransportError
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from api.models import Card, Deck, User


class JwtLifecycleTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="jwt-user", password="safe-test-password")
        self.client = APIClient()

    def test_expired_access_token_is_rejected(self):
        token = AccessToken.for_user(self.user)
        token.set_exp(from_time=timezone.now() - timedelta(minutes=5), lifetime=timedelta(seconds=1))

        response = self.client.get(
            "/api/my-decks/",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )

        self.assertEqual(response.status_code, 401)

    def test_valid_refresh_token_returns_new_access_token(self):
        refresh = RefreshToken.for_user(self.user)

        response = self.client.post("/api/token/refresh/", {"refresh": str(refresh)}, format="json")

        self.assertEqual(response.status_code, 200)
        self.assertIn("access", response.data)

    def test_invalid_refresh_token_is_rejected(self):
        response = self.client.post(
            "/api/token/refresh/",
            {"refresh": "not-a-token"},
            format="json",
        )

        self.assertEqual(response.status_code, 401)

    def test_logout_blacklists_refresh_token(self):
        refresh = RefreshToken.for_user(self.user)
        self.client.force_authenticate(self.user)

        response = self.client.post("/api/logout/", {"refresh": str(refresh)}, format="json")
        reused = self.client.post("/api/token/refresh/", {"refresh": str(refresh)}, format="json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(reused.status_code, 401)

    def test_logout_accepts_refresh_token_without_valid_access_token(self):
        refresh = RefreshToken.for_user(self.user)

        response = self.client.post("/api/logout/", {"refresh": str(refresh)}, format="json")
        reused = self.client.post("/api/token/refresh/", {"refresh": str(refresh)}, format="json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(reused.status_code, 401)


@override_settings(GOOGLE_CLIENT_ID="expected-client-id.apps.googleusercontent.com")
class GoogleLoginSecurityTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    @patch("api.views.id_token.verify_oauth2_token")
    def test_google_token_is_verified_for_configured_audience(self, verify):
        verify.return_value = {
            "email": "learner@example.com",
            "email_verified": True,
            "name": "Learner",
        }

        response = self.client.post(
            "/api/google-login/",
            {"token": "google-credential"},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("refresh", response.data)
        verify.assert_called_once_with("google-credential", ANY, "expected-client-id.apps.googleusercontent.com")

    @patch("api.views.id_token.verify_oauth2_token")
    def test_wrong_audience_is_rejected(self, verify):
        verify.side_effect = ValueError("wrong audience")

        response = self.client.post(
            "/api/google-login/",
            {"token": "wrong-audience-token"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(User.objects.exists())

    @patch("api.views.id_token.verify_oauth2_token")
    def test_unverified_google_email_is_rejected(self, verify):
        verify.return_value = {
            "email": "unverified@example.com",
            "email_verified": False,
            "name": "Unverified",
        }

        response = self.client.post(
            "/api/google-login/",
            {"token": "google-credential"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(User.objects.exists())

    @patch("api.views.id_token.verify_oauth2_token")
    def test_invalid_issuer_is_rejected_without_server_error(self, verify):
        verify.side_effect = GoogleAuthError("Wrong issuer")

        response = self.client.post(
            "/api/google-login/", {"token": "credential"}, format="json"
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(User.objects.exists())

    @patch("api.views.id_token.verify_oauth2_token")
    def test_google_transport_failure_is_retryable_and_does_not_leak_details(self, verify):
        verify.side_effect = TransportError("sensitive-upstream-details")

        with self.assertLogs("api.auth", level="WARNING") as logs:
            response = self.client.post(
                "/api/google-login/", {"token": "credential"}, format="json"
            )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data["code"], "google_verification_unavailable")
        self.assertNotIn("sensitive-upstream-details", response.content.decode())
        self.assertNotIn("sensitive-upstream-details", " ".join(logs.output))
        self.assertFalse(User.objects.exists())

    @patch("api.views.id_token.verify_oauth2_token")
    def test_non_string_credential_is_rejected_before_contacting_google(self, verify):
        for token in (123, ["credential"], {"value": "credential"}, "   "):
            with self.subTest(token=token):
                response = self.client.post(
                    "/api/google-login/", {"token": token}, format="json"
                )
                self.assertEqual(response.status_code, 400)
        verify.assert_not_called()

    @patch("api.views.id_token.verify_oauth2_token")
    def test_google_login_ignores_expired_access_header(self, verify):
        verify.return_value = {
            "email": "learner@example.com", "email_verified": True, "name": "Learner",
        }

        response = self.client.post(
            "/api/google-login/", {"token": "credential"}, format="json",
            HTTP_AUTHORIZATION="Bearer expired-access-token",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get(
            "/api/my-decks/", HTTP_AUTHORIZATION=f"Bearer {response.data['access']}"
        ).status_code, 200)
        self.assertEqual(self.client.get(
            "/api/my-decks/", HTTP_AUTHORIZATION="Bearer expired-access-token"
        ).status_code, 401)

    @patch("api.views.google_requests.Request")
    @patch("api.views.id_token.verify_oauth2_token")
    def test_certificate_fetch_has_bounded_timeout(self, verify, request_factory):
        verify.side_effect = ValueError("invalid credential")

        self.client.post("/api/google-login/", {"token": "credential"}, format="json")
        transport = verify.call_args.args[1]
        transport("https://www.googleapis.com/oauth2/v1/certs")

        request_factory.return_value.assert_called_once_with(
            "https://www.googleapis.com/oauth2/v1/certs", timeout=10,
        )

    @patch("api.views.User.objects.filter")
    @patch("api.views.id_token.verify_oauth2_token")
    def test_unavailable_database_returns_service_error_without_tokens(self, verify, users):
        verify.return_value = {
            "email": "learner@example.com", "email_verified": True, "name": "Learner",
        }
        users.side_effect = OperationalError("sensitive-db-details")

        with self.assertLogs("api.auth", level="ERROR") as logs:
            response = self.client.post(
                "/api/google-login/", {"token": "credential"}, format="json"
            )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data["code"], "auth_database_unavailable")
        self.assertNotIn("access", response.data)
        self.assertNotIn("refresh", response.data)
        self.assertNotIn("sensitive-db-details", response.content.decode())
        self.assertNotIn("sensitive-db-details", " ".join(logs.output))

    @patch("api.views.id_token.verify_oauth2_token")
    def test_inactive_google_user_is_not_issued_tokens_or_updated(self, verify):
        user = User.objects.create_user(
            username="learner@example.com", email="learner@example.com", is_active=False,
        )
        verify.return_value = {
            "email": user.email, "email_verified": True, "name": "Learner",
        }

        response = self.client.post(
            "/api/google-login/", {"token": "credential"}, format="json"
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["code"], "account_suspended")
        self.assertNotIn("access", response.data)
        self.assertNotIn("refresh", response.data)
        user.refresh_from_db()
        self.assertFalse(user.google_linked)
        self.assertIsNone(user.last_login)


class DeckAuthorizationTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="owner", password="safe-test-password")
        self.other = User.objects.create_user(username="other", password="safe-test-password")
        self.private_deck = Deck.objects.create(user=self.owner, title="Private", is_public=False)
        self.public_deck = Deck.objects.create(user=self.owner, title="Public", is_public=True)
        Card.objects.create(deck=self.public_deck, front_content="Hello", back_content="Xin chào")
        self.client = APIClient()

    def test_other_user_cannot_read_private_deck(self):
        self.client.force_authenticate(self.other)

        response = self.client.get(f"/api/decks/{self.private_deck.pk}/")

        self.assertEqual(response.status_code, 404)

    def test_public_deck_can_be_learned_without_authentication(self):
        response = self.client.get(f"/api/decks/{self.public_deck.pk}/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["cards"][0]["front_content"], "Hello")

    def test_other_user_cannot_edit_or_delete_public_deck(self):
        self.client.force_authenticate(self.other)

        update = self.client.patch(
            f"/api/decks/{self.public_deck.pk}/",
            {"title": "Stolen"},
            format="json",
        )
        delete = self.client.delete(f"/api/decks/{self.public_deck.pk}/")

        self.assertEqual(update.status_code, 404)
        self.assertEqual(delete.status_code, 404)
        self.public_deck.refresh_from_db()
        self.assertEqual(self.public_deck.title, "Public")

    def test_other_user_cannot_toggle_public_state(self):
        self.client.force_authenticate(self.other)

        response = self.client.post(f"/api/deck/{self.public_deck.pk}/toggle-public/")

        self.assertEqual(response.status_code, 404)

    def test_owner_can_edit_and_delete_own_deck(self):
        self.client.force_authenticate(self.owner)

        update = self.client.patch(
            f"/api/decks/{self.private_deck.pk}/",
            {"title": "Updated"},
            format="json",
        )
        delete = self.client.delete(f"/api/decks/{self.private_deck.pk}/")

        self.assertEqual(update.status_code, 200)
        self.assertEqual(delete.status_code, 204)

    def test_create_route_requires_authentication(self):
        response = self.client.post(
            "/api/decks/create-manual/",
            {"title": "Unauthorized", "cards": [{"front": "A", "back": "B"}]},
            format="json",
        )

        self.assertEqual(response.status_code, 401)
