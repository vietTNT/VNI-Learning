from io import BytesIO
from datetime import timedelta
from urllib.parse import unquote
from unittest.mock import ANY, patch

from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from api.models import Card, CardProgress, Deck, LearnSession, ReviewLog, TestSession, User


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class GmailRegistrationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def test_register_requires_only_email_and_password_and_hashes_password(self):
        response = self.client.post(
            '/api/auth/register/',
            {'email': '  Example@GMAIL.COM ', 'password': 'Strong-pass-812!'},
            format='json',
        )
        self.assertEqual(response.status_code, 201)
        self.assertNotIn('password', response.data)
        user = User.objects.get()
        self.assertEqual(user.username, 'example@gmail.com')
        self.assertEqual(user.email, 'example@gmail.com')
        self.assertEqual(user.display_name, 'example')
        self.assertTrue(user.check_password('Strong-pass-812!'))

    def test_rejects_non_gmail_invalid_duplicate_and_weak_password(self):
        cases = [
            ({'email': 'not-an-email', 'password': 'Strong-pass-812!'}, 'Gmail không hợp lệ.'),
            ({'email': 'person@gmai.com', 'password': 'Strong-pass-812!'}, 'Ứng dụng hiện chỉ hỗ trợ địa chỉ @gmail.com.'),
            ({'email': 'person@gmail.com', 'password': '12345678'}, None),
        ]
        for payload, message in cases:
            with self.subTest(payload=payload):
                response = self.client.post('/api/auth/register/', payload, format='json')
                self.assertEqual(response.status_code, 400)
                if message:
                    self.assertIn(message, str(response.data))
        User.objects.create_user(username='duplicate@gmail.com', email='duplicate@gmail.com', password='safe-pass-912!')
        duplicate = self.client.post(
            '/api/auth/register/',
            {'email': 'DUPLICATE@GMAIL.COM', 'password': 'Strong-pass-812!'}, format='json',
        )
        self.assertEqual(duplicate.status_code, 400)
        self.assertIn('Gmail này đã được đăng ký.', str(duplicate.data))

    def test_login_uses_normalized_gmail_and_returns_generic_error(self):
        User.objects.create_user(
            username='learner@gmail.com', email='learner@gmail.com', password='Strong-pass-812!'
        )
        success = self.client.post(
            '/api/auth/login/', {'email': ' LEARNER@GMAIL.COM ', 'password': 'Strong-pass-812!'}, format='json'
        )
        self.assertEqual(success.status_code, 200)
        self.assertIn('access', success.data)
        for payload in (
            {'email': 'missing@gmail.com', 'password': 'Strong-pass-812!'},
            {'email': 'learner@gmail.com', 'password': 'wrong'},
        ):
            failed = self.client.post('/api/auth/login/', payload, format='json')
            self.assertEqual(failed.status_code, 401)
            self.assertEqual(failed.data['error'], 'Gmail hoặc mật khẩu không chính xác.')


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    REQUIRE_EMAIL_VERIFICATION=True,
    EMAIL_VERIFICATION_FRONTEND_URL='http://localhost:5173/verify-email',
)
class EmailVerificationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def register(self):
        return self.client.post(
            '/api/auth/register/',
            {'email': 'verify@gmail.com', 'password': 'Strong-pass-812!'}, format='json',
        )

    def test_register_sends_verification_and_valid_token_verifies_once(self):
        response = self.register()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(mail.outbox), 1)
        token = unquote(mail.outbox[0].body.rsplit('token=', 1)[1].strip())
        verified = self.client.post('/api/auth/verify-email/', {'token': token}, format='json')
        self.assertEqual(verified.status_code, 200)
        user = User.objects.get()
        self.assertTrue(user.email_verified)
        repeated = self.client.post('/api/auth/verify-email/', {'token': token}, format='json')
        self.assertEqual(repeated.status_code, 200)

    @override_settings(EMAIL_VERIFICATION_TOKEN_TTL_SECONDS=-1)
    def test_expired_token_is_rejected(self):
        self.register()
        token = unquote(mail.outbox[0].body.rsplit('token=', 1)[1].strip())
        response = self.client.post('/api/auth/verify-email/', {'token': token}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_resend_is_rate_limited(self):
        self.register()
        for _ in range(3):
            response = self.client.post(
                '/api/auth/resend-verification/', {'email': 'verify@gmail.com'}, format='json'
            )
            self.assertEqual(response.status_code, 200)
        response = self.client.post(
            '/api/auth/resend-verification/', {'email': 'verify@gmail.com'}, format='json'
        )
        self.assertEqual(response.status_code, 429)


class AccountApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='owner@gmail.com', email='owner@gmail.com', password='Strong-pass-812!',
            display_name='Owner', email_verified=True,
        )
        self.other = User.objects.create_user(username='legacy-user', password='legacy-password-812!')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def tearDown(self):
        self.user.refresh_from_db()
        if self.user.avatar:
            self.user.avatar.delete(save=False)

    def _image(self, *, size=(800, 400), image_format='PNG'):
        content = BytesIO()
        Image.new('RGB', size, 'blue').save(content, format=image_format)
        return SimpleUploadedFile('avatar.png', content.getvalue(), content_type='image/png')

    def test_library_owner_flag_uses_the_authenticated_account(self):
        with override_settings(N2_BOOK_CREATOR_EMAIL=self.user.email):
            self.assertIs(self.client.get('/api/account/').data['is_n2_book_creator'], True)
        with override_settings(N2_BOOK_CREATOR_EMAIL=''):
            self.assertIs(self.client.get('/api/account/').data['is_n2_book_creator'], False)

    def test_profile_is_private_email_read_only_and_display_name_editable(self):
        profile = self.client.get('/api/account/')
        self.assertEqual(profile.status_code, 200)
        self.assertEqual(profile.data['email'], 'owner@gmail.com')
        self.assertNotIn('password', profile.data)
        updated = self.client.patch(
            '/api/account/profile/', {'display_name': 'New Name', 'email': 'stolen@gmail.com'}, format='json'
        )
        self.assertEqual(updated.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.display_name, 'New Name')
        self.assertEqual(self.user.email, 'owner@gmail.com')
        anonymous = APIClient().get('/api/account/')
        self.assertEqual(anonymous.status_code, 401)

    def test_avatar_is_validated_and_resized(self):
        success = self.client.post('/api/account/avatar/', {'avatar': self._image()}, format='multipart')
        self.assertEqual(success.status_code, 200)
        self.user.refresh_from_db()
        with Image.open(self.user.avatar.path) as image:
            self.assertLessEqual(max(image.size), 512)
        corrupt = self.client.post(
            '/api/account/avatar/',
            {'avatar': SimpleUploadedFile('bad.png', b'not-an-image', content_type='image/png')},
            format='multipart',
        )
        self.assertEqual(corrupt.status_code, 400)
        oversized = self.client.post(
            '/api/account/avatar/',
            {'avatar': SimpleUploadedFile('large.png', b'x' * (2 * 1024 * 1024 + 1), content_type='image/png')},
            format='multipart',
        )
        self.assertEqual(oversized.status_code, 400)

    def test_stats_only_count_current_users_data(self):
        deck = Deck.objects.create(user=self.user, title='Mine', is_public=True)
        cards = [Card.objects.create(deck=deck, front_content=str(i), back_content=str(i)) for i in range(3)]
        CardProgress.objects.create(user=self.user, card=cards[0], status='known')
        progress = CardProgress.objects.get(user=self.user, card=cards[0])
        for days_ago in range(3):
            ReviewLog.objects.create(
                progress=progress,
                rating=ReviewLog.Rating.GOOD,
                reviewed_at=timezone.now() - timedelta(days=days_ago),
                previous_interval_days=days_ago,
                next_interval_days=days_ago + 1,
                next_review_at=timezone.now() + timedelta(days=1),
            )
        LearnSession.objects.create(
            user=self.user, deck=deck, scope='all', direction='front_to_back',
            enabled_question_types=['written'], total_cards=3, status='completed',
        )
        TestSession.objects.create(
            user=self.user, deck=deck, scope='all', direction='front_to_back',
            enabled_question_types=['written'], actual_question_count=5, status='submitted', score=80,
        )
        other_deck = Deck.objects.create(user=self.other, title='Other')
        Card.objects.create(deck=other_deck, front_content='x', back_content='y')
        stats = self.client.get('/api/account/stats/')
        self.assertEqual(stats.status_code, 200)
        self.assertEqual(stats.data['deck_count'], 1)
        self.assertEqual(stats.data['card_count'], 3)
        self.assertEqual(stats.data['known_card_count'], 1)
        self.assertEqual(stats.data['not_known_card_count'], 2)
        self.assertEqual(stats.data['completed_learn_sessions'], 1)
        self.assertEqual(stats.data['completed_tests'], 1)
        self.assertEqual(stats.data['average_test_score'], 80.0)
        self.assertEqual(stats.data['public_deck_count'], 1)
        self.assertEqual(stats.data['current_streak_days'], 3)

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_password_change_requires_otp_and_google_only_cannot_create_password(self):
        requested = self.client.post('/api/account/password/change/request-otp/', {}, format='json')
        self.assertEqual(requested.status_code, 200)
        self.user.set_unusable_password()
        self.user.save(update_fields=['password'])
        cache.clear()
        rejected = self.client.post('/api/account/password/change/request-otp/', {}, format='json')
        self.assertEqual(rejected.status_code, 403)
        self.assertEqual(rejected.data['code'], 'password_auth_not_enabled')

    def test_legacy_user_remains_usable(self):
        self.assertTrue(self.other.check_password('legacy-password-812!'))


@override_settings(GOOGLE_CLIENT_ID='expected-client-id.apps.googleusercontent.com')
class GoogleAccountLinkingTests(TestCase):
    @patch('api.views.id_token.verify_oauth2_token')
    def test_verified_google_email_links_existing_user_without_duplicate(self, verify):
        existing = User.objects.create_user(
            username='linked@gmail.com', email='linked@gmail.com', password='Strong-pass-812!'
        )
        verify.return_value = {'email': 'LINKED@GMAIL.COM', 'email_verified': True, 'name': 'Linked'}
        response = APIClient().post('/api/google-login/', {'token': 'credential'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.count(), 1)
        existing.refresh_from_db()
        self.assertTrue(existing.google_linked)
        self.assertTrue(existing.email_verified)
        verify.assert_called_once_with('credential', ANY, 'expected-client-id.apps.googleusercontent.com')
