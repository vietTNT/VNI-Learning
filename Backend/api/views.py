import logging
import mimetypes
from datetime import timedelta
from functools import partial
from io import BytesIO

from django.core import signing
from django.http import FileResponse

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status, permissions, generics, filters
from rest_framework.parsers import JSONParser, MultiPartParser, FormParser
from rest_framework.exceptions import ValidationError
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import DatabaseError, transaction
from django.db.models import Avg, Count, Prefetch, Q
from django.db.models.functions import TruncDate
from django.shortcuts import get_object_or_404
from django.utils import timezone
from .ai.exceptions import AIProviderError
from api.services.card_examples import examples_from_payload, bulk_store_examples
from .ai.service import generate_flashcards, get_ai_health, get_provider_for_user
from .models import Book, BookDeck, Card, CardProgress, Deck, LearnQuestion, LearnSession, LexiconSnapshot, LocalAIJob, LocalAIJobUpload, ReviewLog, TestQuestion, TestSession
from .serializers import (
    CardProgressSerializer,
    CardProgressStatusSerializer,
    CardSerializer,
    DeckListSerializer,
    DeckSerializer,
    RecentCardProgressSerializer,
    LearnSessionCreateSerializer,
    LearnSessionSerializer,
    LearnQuestionSerializer,
    LearnAnswerSerializer,
    ReviewLogSerializer,
    ReviewRatingSerializer,
    TestResponseInputSerializer,
    TestResultSerializer,
    TestSessionCreateSerializer,
    TestSessionSerializer,
    AccountSerializer,
    AvatarUploadSerializer,
    BookCreateSerializer,
    BookSerializer,
    ChangePasswordSerializer,
    EmailLoginSerializer,
    ProfileUpdateSerializer,
    RegisterSerializer,
)
from .services.upload_pipeline import (
    UploadValidationError,
    process_uploads,
    validate_uploads,
    validate_generated_cards,
)
from .services.book_covers import SYSTEM_BOOK_COVERS
from .services.deck_visibility import public_deck_filter, readable_deck_filter
from .services.bulk_text_import import BulkImportError, parse_bulk_text
from .services.legacy_books import (
    annotate_legacy_book_membership,
    is_legacy_n2_book_owner,
    resolve_legacy_n2_book_decks,
)
from .pagination import BoundedPageNumberPagination
from .services.reading_distractors import request_deck_rebuild
from .services.ai_guard import AIConcurrencyLimitError, ai_request_slot
from .services.spaced_repetition import review_card
from .services.learn import (
    QuestionAlreadyAnswered,
    build_question,
    create_learn_session,
    create_relearn_session,
    grade_question,
)
from .services.test_mode import (
    create_learn_from_incorrect,
    create_test_session,
    retry_incorrect_session,
    save_test_response,
    submit_test_session,
)
from .throttles import (
    AccountSecurityThrottle,
    AIRequestThrottle,
    VerificationLinkThrottle,
    VerificationResendThrottle,
    OtpThrottle,
)
from .services.accounts import (
    normalize_identity_email,
    read_email_verification_token,
    send_verification_email,
)
from .services.otp import OtpError, consume_password_action, request_otp, verify_otp
from .authentication import refresh_token_for_user
from .models import OneTimeCode


logger = logging.getLogger('api.ai')
from rest_framework.generics import RetrieveUpdateDestroyAPIView

from google.oauth2 import id_token
from google.auth import exceptions as google_auth_exceptions
from google.auth.transport import requests as google_requests

auth_logger = logging.getLogger('api.auth')


def _uses_japanese(front_lang, back_lang):
    japanese_aliases = {'japanese', 'ja', 'tiếng nhật'}
    return any(
        str(language or '').strip().lower() in japanese_aliases
        for language in (front_lang, back_lang)
    )


def _level_for_deck_languages(requested_level, front_lang, back_lang):
    """Keep JLPT levels exclusively on decks that contain Japanese content."""
    if not _uses_japanese(front_lang, back_lang):
        return Deck.Level.UNCLASSIFIED

    level = str(requested_level or Deck.Level.N5).strip().lower()
    if level == Deck.Level.UNCLASSIFIED or level not in Deck.Level.values:
        raise ValueError('Level không hợp lệ.')
    return level


User = get_user_model()


class AIHealthView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        return Response(get_ai_health())


class SourcesView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        snapshot = (
            LexiconSnapshot.objects.filter(
                source_dictionary=LexiconSnapshot.Source.JMDICT,
                status=LexiconSnapshot.Status.READY,
                is_active=True,
            )
            .order_by('-imported_at', '-id')
            .first()
        )
        jmdict = {
            'name': 'JMdict',
            'publisher': 'Electronic Dictionary Research and Development Group (EDRDG)',
            'project_url': 'https://www.edrdg.org/wiki/index.php/JMdict-EDICT_Dictionary_Project',
            'license_name': 'Creative Commons Attribution-ShareAlike 4.0',
            'license_url': 'https://www.edrdg.org/edrdg/licence.html',
            'source_version': None,
            'generated_on': None,
            'checksum_sha256': None,
            'imported_at': None,
        }
        if snapshot is not None:
            jmdict.update({
                'license_name': snapshot.license_name,
                'license_url': snapshot.license_url,
                'source_version': snapshot.source_version,
                'generated_on': snapshot.generated_on,
                'checksum_sha256': snapshot.checksum_sha256,
                'imported_at': snapshot.imported_at,
            })
        return Response({'dictionaries': [jmdict]})


class RegisterView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        if settings.REQUIRE_EMAIL_VERIFICATION:
            send_verification_email(user)
        return Response({
            'message': (
                'Hãy kiểm tra Gmail để xác minh tài khoản.'
                if settings.REQUIRE_EMAIL_VERIFICATION else 'Đăng ký thành công.'
            ),
            'verification_required': settings.REQUIRE_EMAIL_VERIFICATION,
        }, status=201)


class EmailLoginView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = EmailLoginSerializer(data=request.data, context={'request': request})
        if not serializer.is_valid():
            return Response({'error': 'Gmail hoặc mật khẩu không chính xác.'}, status=401)
        user = serializer.validated_data['user']
        if settings.REQUIRE_EMAIL_VERIFICATION and not user.email_verified:
            return Response({'error': 'Vui lòng xác minh Gmail trước khi đăng nhập.'}, status=403)
        refresh = refresh_token_for_user(user)
        return Response({'refresh': str(refresh), 'access': str(refresh.access_token)})


class VerifyEmailView(APIView):
    permission_classes = [permissions.AllowAny]
    throttle_classes = [VerificationLinkThrottle]

    def post(self, request):
        try:
            payload = read_email_verification_token(request.data.get('token', ''))
            user = User.objects.get(pk=payload['user_id'])
        except (signing.BadSignature, signing.SignatureExpired, KeyError, User.DoesNotExist):
            return Response({'error': 'Liên kết xác minh không hợp lệ hoặc đã hết hạn.'}, status=400)
        if normalize_identity_email(user.email) != payload.get('email'):
            return Response({'error': 'Liên kết xác minh không hợp lệ hoặc đã hết hạn.'}, status=400)
        if not user.email_verified:
            user.email_verified = True
            user.save(update_fields=['email_verified'])
        return Response({'message': 'Gmail đã được xác minh.'})


class ResendVerificationView(APIView):
    permission_classes = [permissions.AllowAny]
    throttle_classes = [VerificationResendThrottle]

    def post(self, request):
        email = normalize_identity_email(request.data.get('email'))
        user = User.objects.filter(email__iexact=email, email_verified=False).first()
        if user and email.endswith('@gmail.com'):
            send_verification_email(user)
        return Response({'message': 'Nếu Gmail hợp lệ và chưa xác minh, email mới đã được gửi.'})


class AccountView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        return Response(AccountSerializer(request.user, context={'request': request}).data)


class AccountProfileView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def patch(self, request):
        serializer = ProfileUpdateSerializer(request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(AccountSerializer(request.user, context={'request': request}).data)


class AccountAvatarView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        serializer = AvatarUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        avatar = serializer.validated_data['avatar']
        request.user.avatar.save(avatar.name, avatar, save=True)
        return Response(AccountSerializer(request.user, context={'request': request}).data)


class AccountChangePasswordView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AccountSecurityThrottle]

    def post(self, request):
        return Response(
            {'error': 'Hãy sử dụng luồng đổi mật khẩu bằng OTP.', 'code': 'otp_required'},
            status=status.HTTP_410_GONE,
        )


def _otp_error_response(exc, *, forbidden_password=False):
    response_status = status.HTTP_403_FORBIDDEN if exc.code == 'password_auth_not_enabled' else status.HTTP_400_BAD_REQUEST
    return Response({'error': exc.message, 'code': exc.code}, status=response_status)


class PasswordChangeRequestOtpView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [OtpThrottle]

    def post(self, request):
        try:
            request_otp(
                request.user, OneTimeCode.Purpose.PASSWORD_CHANGE,
                request_ip=request.META.get('REMOTE_ADDR', ''),
            )
        except OtpError as exc:
            return _otp_error_response(exc)
        except Exception:
            return Response({'error': 'Không thể gửi mã xác minh lúc này.', 'code': 'email_unavailable'}, status=503)
        return Response({'message': 'Mã xác minh đã được gửi đến Gmail của bạn.'})


class PasswordChangeVerifyOtpView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [OtpThrottle]

    def post(self, request):
        if not request.user.has_usable_password():
            return Response({'error': 'Tài khoản không hỗ trợ mật khẩu.', 'code': 'password_auth_not_enabled'}, status=403)
        try:
            token = verify_otp(request.user.email, OneTimeCode.Purpose.PASSWORD_CHANGE, request.data.get('otp'))
        except OtpError as exc:
            return _otp_error_response(exc)
        return Response({'action_token': token})


class PasswordChangeConfirmView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AccountSecurityThrottle]

    def post(self, request):
        try:
            user = consume_password_action(
                request.data.get('action_token'), OneTimeCode.Purpose.PASSWORD_CHANGE,
                request.data.get('new_password', ''), request.data.get('confirm_password', ''),
                expected_user=request.user,
            )
        except OtpError as exc:
            return _otp_error_response(exc)
        return Response({'message': 'Mật khẩu đã được đổi. Vui lòng đăng nhập lại.'})


FORGOT_PASSWORD_MESSAGE = 'Nếu Gmail hợp lệ và hỗ trợ đăng nhập bằng mật khẩu, mã xác minh đã được gửi.'


class ForgotPasswordRequestOtpView(APIView):
    permission_classes = [permissions.AllowAny]
    throttle_classes = [OtpThrottle]

    def post(self, request):
        email = normalize_identity_email(request.data.get('email'))
        user = User.objects.filter(email__iexact=email).first()
        if user and user.has_usable_password():
            try:
                request_otp(user, OneTimeCode.Purpose.PASSWORD_RESET, request_ip=request.META.get('REMOTE_ADDR', ''))
            except Exception:
                pass
        return Response({'message': FORGOT_PASSWORD_MESSAGE})


class ForgotPasswordVerifyOtpView(APIView):
    permission_classes = [permissions.AllowAny]
    throttle_classes = [OtpThrottle]

    def post(self, request):
        try:
            token = verify_otp(
                request.data.get('email'), OneTimeCode.Purpose.PASSWORD_RESET, request.data.get('otp')
            )
        except OtpError as exc:
            return _otp_error_response(exc)
        return Response({'action_token': token})


class ForgotPasswordResetView(APIView):
    permission_classes = [permissions.AllowAny]
    throttle_classes = [AccountSecurityThrottle]

    def post(self, request):
        try:
            consume_password_action(
                request.data.get('action_token'), OneTimeCode.Purpose.PASSWORD_RESET,
                request.data.get('new_password', ''), request.data.get('confirm_password', ''),
            )
        except OtpError as exc:
            return _otp_error_response(exc)
        return Response({'message': 'Mật khẩu đã được đặt lại. Vui lòng đăng nhập.'})


class AccountStatsView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    @staticmethod
    def _current_learning_streak(user):
        current_timezone = timezone.get_current_timezone()
        activity_days = set()
        activity_queries = (
            ReviewLog.objects.filter(progress__user=user).annotate(
                activity_day=TruncDate('reviewed_at', tzinfo=current_timezone)
            ),
            LearnQuestion.objects.filter(session__user=user, answered_at__isnull=False).annotate(
                activity_day=TruncDate('answered_at', tzinfo=current_timezone)
            ),
            TestSession.objects.filter(user=user, submitted_at__isnull=False).annotate(
                activity_day=TruncDate('submitted_at', tzinfo=current_timezone)
            ),
        )
        for query in activity_queries:
            activity_days.update(
                day for day in query.values_list('activity_day', flat=True).distinct() if day
            )

        today = timezone.localdate()
        if today in activity_days:
            cursor = today
        elif today - timedelta(days=1) in activity_days:
            cursor = today - timedelta(days=1)
        else:
            return 0

        streak = 0
        while cursor in activity_days:
            streak += 1
            cursor -= timedelta(days=1)
        return streak

    def get(self, request):
        user = request.user
        decks = Deck.objects.filter(user=user)
        card_count = Card.objects.filter(deck__user=user).count()
        known_count = CardProgress.objects.filter(
            user=user, card__deck__user=user, status=CardProgress.Status.KNOWN
        ).values('card_id').distinct().count()
        tests = TestSession.objects.filter(user=user, status=TestSession.Status.SUBMITTED)
        return Response({
            'deck_count': decks.count(),
            'card_count': card_count,
            'known_card_count': known_count,
            'not_known_card_count': max(card_count - known_count, 0),
            'completed_learn_sessions': LearnSession.objects.filter(
                user=user, status=LearnSession.Status.COMPLETED
            ).count(),
            'completed_tests': tests.count(),
            'average_test_score': tests.aggregate(value=Avg('score'))['value'] or 0,
            'public_deck_count': decks.filter(is_public=True).count(),
            'current_streak_days': self._current_learning_streak(user),
        })


class GoogleLoginView(APIView):
    permission_classes = [permissions.AllowAny]
    # A stale application JWT must not prevent verifying a fresh Google identity.
    authentication_classes = []

    def post(self, request):
        token = request.data.get('token')
        if not isinstance(token, str) or not token.strip():
            return Response({'error': 'Không tìm thấy token'}, status=400)
        if not settings.GOOGLE_CLIENT_ID:
            return Response({'error': 'Google login chưa được cấu hình'}, status=503)

        try:
            id_info = id_token.verify_oauth2_token(
                token,
                partial(google_requests.Request(), timeout=10),
                settings.GOOGLE_CLIENT_ID,
            )
            email = normalize_identity_email(id_info.get('email'))
            name = id_info.get('name')
            if not email or not id_info.get('email_verified'):
                return Response({'error': 'Email Google chưa được xác minh'}, status=400)

            matches = list(
                User.objects.filter(Q(username__iexact=email) | Q(email__iexact=email))
                .distinct()[:2]
            )
            if len(matches) > 1:
                return Response({'error': 'Không thể liên kết tài khoản tự động.'}, status=409)
            created = not matches
            if created:
                user = User.objects.create_user(
                    username=email,
                    email=email,
                    display_name=(name or email.split('@', 1)[0])[:100],
                    email_verified=True,
                    google_linked=True,
                )
                user.set_unusable_password()
                user.save()
            else:
                user = matches[0]
                if not user.is_active:
                    return Response({
                        'error': 'Tài khoản của bạn đã bị khóa.',
                        'code': 'account_suspended',
                    }, status=403)
                update_fields = []
                if not user.email:
                    user.email = email
                    update_fields.append('email')
                if not user.display_name:
                    user.display_name = (name or email.split('@', 1)[0])[:100]
                    update_fields.append('display_name')
                if not user.email_verified:
                    user.email_verified = True
                    update_fields.append('email_verified')
                if not user.google_linked:
                    user.google_linked = True
                    update_fields.append('google_linked')
                if update_fields:
                    user.save(update_fields=update_fields)

            refresh = refresh_token_for_user(user)
            return Response({
                'refresh': str(refresh),
                'access': str(refresh.access_token),
                'username': user.username
            }, status=200)

        except DatabaseError as exc:
            cause = exc.__cause__
            auth_logger.error(
                'google_login_database_unavailable',
                extra={'event_data': {
                    'error_type': type(exc).__name__,
                    'cause_type': type(cause).__name__ if cause else None,
                    'sqlstate': getattr(cause, 'sqlstate', None),
                }},
            )
            return Response({
                'error': 'Dịch vụ đăng nhập tạm thời không khả dụng. Vui lòng thử lại sau.',
                'code': 'auth_database_unavailable',
            }, status=503)
        except google_auth_exceptions.TransportError as exc:
            auth_logger.warning(
                'google_verification_unavailable',
                extra={'event_data': {'error_type': type(exc).__name__}},
            )
            return Response({
                'error': 'Tạm thời không thể xác minh đăng nhập Google. Vui lòng thử lại.',
                'code': 'google_verification_unavailable',
            }, status=503)
        except (ValueError, google_auth_exceptions.GoogleAuthError):
            return Response({'error': 'Token Google không hợp lệ'}, status=400)


class LogoutView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        refresh_token = request.data.get('refresh')
        if not refresh_token:
            return Response({'error': 'Thiếu refresh token'}, status=400)
        try:
            RefreshToken(refresh_token).blacklist()
        except TokenError:
            return Response({'error': 'Refresh token không hợp lệ'}, status=400)
        return Response({'message': 'Đăng xuất thành công'}, status=200)

class MyDecksView(generics.ListAPIView):
    serializer_class = DeckListSerializer
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = BoundedPageNumberPagination
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['title', 'front_lang', 'back_lang']
    ordering_fields = ['created_at', 'id']

    def get_queryset(self):
        queryset = annotate_legacy_book_membership(
            Deck.objects.filter(user=self.request.user)
            .select_related('user')
            .annotate(card_count=Count('cards'))
        ).order_by('-created_at', '-id')
        level = self.request.query_params.get('level')
        if level:
            if level not in Deck.Level.values:
                raise ValidationError({'level': 'Level không hợp lệ.'})
            queryset = queryset.filter(level=level)
        return queryset


def _book_queryset_for_user(user):
    ordered_decks = (
        BookDeck.objects.select_related('deck')
        .annotate(card_count=Count('deck__cards'))
        .order_by('position', 'id')
    )
    return Book.objects.filter(owner=user).select_related('owner').prefetch_related(
        Prefetch('book_decks', queryset=ordered_decks, to_attr='ordered_book_decks')
    )


def _book_queryset_for_public():
    ordered_decks = (
        BookDeck.objects.select_related('deck')
        .annotate(card_count=Count('deck__cards'))
        .order_by('position', 'id')
    )
    return Book.objects.filter(is_public=True).select_related('owner').prefetch_related(
        Prefetch('book_decks', queryset=ordered_decks, to_attr='ordered_book_decks')
    )


def _readable_deck_filter(user):
    return readable_deck_filter(user)


class BookCoversView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        return Response({'results': list(SYSTEM_BOOK_COVERS)})


class BookListCreateView(generics.ListCreateAPIView):
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    pagination_class = BoundedPageNumberPagination

    def get_queryset(self):
        queryset = _book_queryset_for_user(self.request.user)
        level = self.request.query_params.get('level')
        if level in Book.Level.values:
            queryset = queryset.filter(level=level)
        search = str(self.request.query_params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(name__icontains=search) | Q(description__icontains=search)
            )
        return queryset

    def get_serializer_class(self):
        return BookCreateSerializer if self.request.method == 'POST' else BookSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        book = serializer.save()
        book = self.get_queryset().get(pk=book.pk)
        output = BookSerializer(book, context=self.get_serializer_context())
        return Response(output.data, status=status.HTTP_201_CREATED)


class BookDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get_queryset(self):
        return _book_queryset_for_user(self.request.user)

    def get_serializer_class(self):
        return BookCreateSerializer if self.request.method in {'PUT', 'PATCH'} else BookSerializer

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        book = serializer.save()
        book = self.get_queryset().get(pk=book.pk)
        output = BookSerializer(book, context=self.get_serializer_context())
        return Response(output.data)


class ToggleBookPublicView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        book = get_object_or_404(Book, pk=pk, owner=request.user)
        book.is_public = not book.is_public
        book.save(update_fields=['is_public', 'updated_at'])
        return Response({'status': 'success', 'is_public': book.is_public})


class CommunityBooksView(generics.ListAPIView):
    serializer_class = BookSerializer
    permission_classes = [permissions.AllowAny]
    pagination_class = BoundedPageNumberPagination
    filter_backends = [filters.SearchFilter]
    search_fields = ['name', 'description', 'owner__username', 'owner__email']

    def get_queryset(self):
        queryset = _book_queryset_for_public()
        level = self.request.query_params.get('level')
        if level in Book.Level.values:
            queryset = queryset.filter(level=level)
        return queryset


class CommunityBookDetailView(generics.RetrieveAPIView):
    serializer_class = BookSerializer
    permission_classes = [permissions.AllowAny]

    def get_queryset(self):
        return _book_queryset_for_public()


class BookCoverFileView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request, pk):
        queryset = Book.objects.filter(
            Q(owner=request.user) | Q(is_public=True)
        ) if request.user.is_authenticated else Book.objects.filter(is_public=True)
        book = get_object_or_404(queryset, pk=pk)
        if book.cover_type != Book.CoverType.CUSTOM or not book.cover_image:
            return Response({'detail': 'Không tìm thấy ảnh bìa.'}, status=status.HTTP_404_NOT_FOUND)
        content_type = mimetypes.guess_type(book.cover_image.name)[0] or 'application/octet-stream'
        # Read into memory before returning so the private storage file handle is
        # closed immediately.  This is important on Windows where an open
        # handle prevents cleanup/rotation of a user's cover file.
        with book.cover_image.open('rb') as cover_file:
            response = FileResponse(BytesIO(cover_file.read()), content_type=content_type)
        response['Content-Disposition'] = 'inline'
        response['X-Content-Type-Options'] = 'nosniff'
        return response

class CreateDeckManualView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        data = request.data
        title = data.get('title')
        front_lang = data.get('front_lang')
        back_lang = data.get('back_lang')
        try:
            level = _level_for_deck_languages(data.get('level'), front_lang, back_lang)
        except ValueError as exc:
            return Response({'error': str(exc)}, status=400)
        cards_data = data.get('cards')

        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 200 or not isinstance(cards_data, list) or not cards_data:
            return Response({'error': 'Thiếu tên bộ thẻ hoặc danh sách thẻ'}, status=400)

        if len(cards_data) > settings.BULK_IMPORT_MAX_CARDS:
            return Response({'error': 'Danh sách thẻ vượt quá giới hạn.'}, status=400)
        japanese = str(front_lang or '').strip().lower() in {'japanese', 'ja', 'tiếng nhật'}
        validated_cards = []
        for index, item in enumerate(cards_data, start=1):
            if not isinstance(item, dict):
                return Response({'error': f'Thẻ {index} không hợp lệ.'}, status=400)
            try:
                examples = examples_from_payload(item, sentence_key='example')
                first = examples[0] if examples else {'sentence': '', 'translation': ''}
                example, example_translation = first['sentence'], first['translation']
            except ValueError as exc:
                return Response({'error': f'Thẻ {index}: {exc}'}, status=400)
            item = {**item, 'examples': examples, 'example': example, 'example_translation': example_translation}
            front = str(item.get('front') or '').strip()
            reading = str(item.get('reading') or '').strip()
            back = str(item.get('back') or '').strip()
            if not front or not back:
                return Response({'error': f'Thẻ {index} thiếu dữ liệu bắt buộc.'}, status=400)
            if len(front) > settings.BULK_IMPORT_MAX_TERM_LENGTH or len(reading) > settings.BULK_IMPORT_MAX_READING_LENGTH or len(back) > settings.BULK_IMPORT_MAX_MEANING_LENGTH:
                return Response({'error': f'Thẻ {index} vượt quá độ dài cho phép.'}, status=400)
            if any('\x00' in value for value in (front, reading, back)):
                return Response({'error': f'Thẻ {index} chứa ký tự không hợp lệ.'}, status=400)
            # English cards never carry a reading.  Do not allow stale or
            # attacker-supplied values to leak into front_reading.
            validated_cards.append({**item, 'front': front, 'reading': reading if japanese else '', 'back': back})

        with transaction.atomic():
            deck = Deck.objects.create(
                user=request.user,
                title=title.strip(),
                front_lang=front_lang,
                back_lang=back_lang,
                level=level,
            )
            cards_objects = [
                Card(
                    deck=deck,
                    front_content=c['front'],
                    back_content=c['back'],
                    front_reading=c.get('reading', ''),
                    example_sentence=c.get('example', ''),
                    example_translation=c.get('example_translation', ''),
                )
                for c in validated_cards
            ]
            Card.objects.bulk_create(cards_objects)
            bulk_store_examples(cards_objects, validated_cards)
            request_deck_rebuild(deck.pk)

        return Response(DeckSerializer(deck).data, status=201)


class BulkImportPreviewView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        try:
            result = parse_bulk_text(request.data)
        except BulkImportError as exc:
            return Response({'error': exc.message, 'code': exc.code}, status=400)
        return Response(result)

# --- SỬA VIEW NÀY ĐỂ HỖ TRỢ NHIỀU ẢNH ---
class CreateDeckFromAIView(APIView):
    parser_classes = (MultiPartParser, FormParser)
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AIRequestThrottle]

    def post(self, request, *args, **kwargs):
        title = request.data.get('title')
        front_lang = request.data.get('front_lang')
        back_lang = request.data.get('back_lang')
        try:
            level = _level_for_deck_languages(
                request.data.get('level'), front_lang, back_lang
            )
        except ValueError as exc:
            return Response({'error': str(exc)}, status=400)
        uploaded_files = request.FILES.getlist('files')
        furigana_front = str(request.data.get('furigana_front')).lower() == 'true'
        furigana_back = str(request.data.get('furigana_back')).lower() == 'true'
        provider_name = request.data.get('ai_provider', 'failover')

        if provider_name not in {
            'queued', 'failover', 'xkiro', 'deepseek', 'nvidia', 'huggingface', 'hf',
        }:
            return Response(
                {"error": "AI provider không hợp lệ", "code": "invalid_ai_provider"},
                status=400,
            )
        if provider_name == 'queued':
            try:
                validate_uploads(uploaded_files)
            except UploadValidationError as exc:
                return Response({"error": exc.message, "code": exc.code}, status=400)
            with transaction.atomic():
                job = LocalAIJob.objects.create(
                    user=request.user,
                    title=title or '',
                    front_lang=front_lang or '',
                    back_lang=back_lang or '',
                    level=level,
                    furigana_front=furigana_front,
                    furigana_back=furigana_back,
                )
                for uploaded_file in uploaded_files:
                    LocalAIJobUpload.objects.create(
                        job=job,
                        file=uploaded_file,
                        original_name=uploaded_file.name[:255],
                    )
                queue_position = LocalAIJob.objects.filter(
                    status=LocalAIJob.Status.QUEUED,
                    created_at__lte=job.created_at,
                ).count()
            return Response({
                'job_id': str(job.id),
                'status': job.status,
                'queue_position': queue_position,
            }, status=status.HTTP_202_ACCEPTED)
        provider = get_provider_for_user(request.user, provider_name)

        try:
            batch = process_uploads(uploaded_files)
        except UploadValidationError as exc:
            return Response({"error": exc.message, "code": exc.code}, status=400)

        all_flashcards = []
        failed_sources = []
        try:
            with ai_request_slot():
                sources = [(image, True) for image in batch.images]
                sources.extend((chunk, False) for chunk in batch.text_chunks)
                for source_index, (source, is_image) in enumerate(sources):
                    try:
                        generated = generate_flashcards(
                            source,
                            front_lang,
                            back_lang,
                            is_image=is_image,
                            furigana_front=furigana_front,
                            furigana_back=furigana_back,
                            provider=provider,
                        )
                        all_flashcards.extend(generated)
                    except AIProviderError as exc:
                        failed_sources.append(exc)
                        logger.warning(
                            'ai_source_failed',
                            extra={'event_data': {
                                'provider': provider_name,
                                'source_index': source_index,
                                'source_type': 'image' if is_image else 'text',
                                'error_type': type(exc).__name__,
                            }},
                        )

                if failed_sources and not all_flashcards:
                    raise failed_sources[0]

            all_flashcards = validate_generated_cards(all_flashcards)
        except AIConcurrencyLimitError:
            return Response(
                {"error": "AI service is busy", "code": "ai_busy"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except AIProviderError:
            return Response({"error": "AI provider is unavailable"}, status=502)

        if not all_flashcards:
            return Response(
                {"error": "AI không tìm thấy từ vựng nào từ các file này."},
                status=400,
            )

        with transaction.atomic():
            deck = Deck.objects.create(
                user=request.user,
                title=title,
                front_lang=front_lang,
                back_lang=back_lang,
                level=level,
            )
            cards = [
                Card(
                    deck=deck,
                    front_content=item['front'],
                    back_content=item['back'],
                    front_reading=item.get('reading', ''),
                    example_sentence=item.get('example', ''),
                    example_translation=item.get('example_translation', ''),
                )
                for item in all_flashcards
            ]
            Card.objects.bulk_create(cards)
            bulk_store_examples(cards, all_flashcards)
            request_deck_rebuild(deck.pk)

        response_data = dict(DeckSerializer(deck).data)
        response_data["content_truncated"] = batch.truncated
        response_data["skipped_ai_sources"] = len(failed_sources)
        return Response(response_data, status=201)


class LocalAIJobDetailView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        job = get_object_or_404(LocalAIJob, pk=pk, user=request.user)
        data = {
            'job_id': str(job.id),
            'status': job.status,
            'queue_position': 0,
            'error': job.error_message or None,
            'error_code': job.error_code or None,
        }
        if job.status == LocalAIJob.Status.QUEUED:
            data['queue_position'] = LocalAIJob.objects.filter(
                status=LocalAIJob.Status.QUEUED,
                created_at__lte=job.created_at,
            ).count()
        if job.deck_id:
            data['deck'] = DeckSerializer(job.deck).data
        return Response(data)

class ToggleDeckPublicView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        try:
            deck = Deck.objects.get(pk=pk, user=request.user)
            deck.is_public = not deck.is_public
            deck.save()
            return Response({'status': 'success', 'is_public': deck.is_public})
        except Deck.DoesNotExist:
            return Response({'error': 'Không tìm thấy bộ thẻ'}, status=404)

class BulkDeckPublicView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        deck_ids = request.data.get('deck_ids')
        book_id = request.data.get('book_id')
        is_public = request.data.get('is_public')

        if book_id is not None:
            if (
                book_id != settings.N2_DUNG_MORI_BOOK_ID
                or deck_ids is not None
                or not isinstance(is_public, bool)
                or not is_legacy_n2_book_owner(request.user)
            ):
                return Response({'error': 'Dữ liệu cập nhật không hợp lệ.'}, status=400)

            with transaction.atomic():
                locked_decks = list(
                    Deck.objects.select_for_update()
                    .filter(user=request.user)
                    .only('id', 'user_id', 'title', 'is_public')
                    .order_by('id')
                )
                book_decks = resolve_legacy_n2_book_decks(
                    locked_decks,
                    owner=request.user,
                )
                if not book_decks:
                    return Response({'error': 'Không tìm thấy bộ thẻ trong sách.'}, status=404)

                book_deck_ids = [deck.id for deck in book_decks]
                Deck.objects.filter(id__in=book_deck_ids).update(
                    is_public=is_public,
                    updated_at=timezone.now(),
                )

            return Response({
                'status': 'success',
                'is_public': is_public,
                'updated_count': len(book_deck_ids),
            })

        if (
            not isinstance(deck_ids, list)
            or not deck_ids
            or len(deck_ids) > 200
            or any(
                not isinstance(deck_id, int) or isinstance(deck_id, bool) or deck_id <= 0
                for deck_id in deck_ids
            )
            or not isinstance(is_public, bool)
        ):
            return Response({'error': 'Dữ liệu cập nhật không hợp lệ.'}, status=400)

        unique_deck_ids = list(dict.fromkeys(deck_ids))
        with transaction.atomic():
            owned_deck_ids = list(
                Deck.objects.select_for_update()
                .filter(id__in=unique_deck_ids, user=request.user)
                .order_by('id')
                .values_list('id', flat=True)
            )
            if len(owned_deck_ids) != len(unique_deck_ids):
                return Response(
                    {'error': 'Một hoặc nhiều bộ thẻ không thuộc quyền sở hữu của bạn.'},
                    status=400,
                )
            Deck.objects.filter(id__in=owned_deck_ids).update(
                is_public=is_public,
                updated_at=timezone.now(),
            )

        return Response({
            'status': 'success',
            'is_public': is_public,
            'updated_count': len(unique_deck_ids),
        })


class CommunityDecksView(generics.ListAPIView):
    serializer_class = DeckListSerializer
    permission_classes = [permissions.AllowAny]
    pagination_class = BoundedPageNumberPagination
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['title', 'front_lang', 'back_lang', 'user__email', 'user__username']
    ordering_fields = ['created_at', 'id']

    def get_queryset(self):
        queryset = annotate_legacy_book_membership(
            Deck.objects.filter(public_deck_filter(), is_public=True)
            .select_related('user')
            .annotate(card_count=Count('cards')),
            public_only=True,
        ).order_by('-created_at', '-id')
        level = self.request.query_params.get('level')
        if level in Deck.Level.values:
            queryset = queryset.filter(level=level)
        return queryset

class DeckDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = DeckSerializer
    permission_classes = [permissions.IsAuthenticatedOrReadOnly]

    def get_queryset(self):
        if self.request.method in permissions.SAFE_METHODS:
            public_filter = public_deck_filter()
            queryset = Deck.objects.filter(
                Q(user=self.request.user) | public_filter
                if self.request.user.is_authenticated
                else public_filter
            )
            return queryset.distinct().select_related('user').prefetch_related('cards__examples')
        if self.request.user.is_authenticated:
            return Deck.objects.filter(user=self.request.user).select_related(
                'user'
            ).prefetch_related('cards__examples')
        return Deck.objects.none()


class DeckDueCardsView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        deck = get_object_or_404(
            Deck.objects.filter(_readable_deck_filter(request.user)).distinct(),
            pk=pk,
        )
        cards = list(deck.cards.all().order_by('id'))
        progress_by_card = {
            progress.card_id: progress
            for progress in CardProgress.objects.filter(
                user=request.user,
                card_id__in=[card.id for card in cards],
            )
        }
        now = timezone.now()
        due_cards = []
        for card in cards:
            progress = progress_by_card.get(card.id)
            if progress is not None and progress.next_review_at > now:
                continue
            due_cards.append(
                {
                    'card': CardSerializer(card).data,
                    'status': progress.status if progress else CardProgress.Status.NEW,
                    'interval_days': progress.interval_days if progress else 0,
                    'review_count': progress.review_count if progress else 0,
                    'next_review_at': progress.next_review_at if progress else None,
                }
            )
        return Response(due_cards)


class CardReviewView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        card = get_object_or_404(
            Card.objects.select_related('deck').filter(
                readable_deck_filter(request.user, 'deck__')
            ).distinct(),
            pk=pk,
        )
        serializer = ReviewRatingSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        progress = review_card(request.user, card, serializer.validated_data['rating'])
        return Response(CardProgressSerializer(progress).data)


class CardProgressView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        card = get_object_or_404(
            Card.objects.select_related('deck').filter(
                readable_deck_filter(request.user, 'deck__')
            ).distinct(),
            pk=pk,
        )
        serializer = CardProgressStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        selected_status = serializer.validated_data['status']

        with transaction.atomic():
            progress, _ = CardProgress.objects.select_for_update().get_or_create(
                user=request.user,
                card=card,
                defaults={'status': selected_status},
            )
            progress.status = selected_status
            if selected_status == CardProgress.Status.KNOWN:
                progress.known_count += 1
            else:
                progress.unknown_count += 1
            progress.last_reviewed_at = timezone.now()
            progress.save()

        return Response(CardProgressSerializer(progress).data)


class DeckProgressView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get_deck(self, request, pk):
        return get_object_or_404(
            Deck.objects.filter(_readable_deck_filter(request.user)).distinct(),
            pk=pk,
        )

    def get(self, request, pk):
        deck = self.get_deck(request, pk)
        progress_rows = list(
            CardProgress.objects.filter(user=request.user, card__deck=deck).values(
                'card_id', 'status'
            )
        )
        cards = {str(row['card_id']): row['status'] for row in progress_rows}
        known_cards = sum(
            row['status'] == CardProgress.Status.KNOWN for row in progress_rows
        )
        unknown_cards = sum(
            row['status'] == CardProgress.Status.UNKNOWN for row in progress_rows
        )
        return Response(
            {
                'deck_id': deck.pk,
                'total_cards': deck.cards.count(),
                'reviewed_cards': len(progress_rows),
                'known_cards': known_cards,
                'unknown_cards': unknown_cards,
                'cards': cards,
            }
        )

    def delete(self, request, pk):
        deck = self.get_deck(request, pk)
        CardProgress.objects.filter(user=request.user, card__deck=deck).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class LearnSessionCreateView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        deck = get_object_or_404(
            Deck.objects.filter(_readable_deck_filter(request.user)).distinct(),
            pk=pk,
        )
        selection = LearnSessionCreateSerializer(data={
            'deck_ids': request.query_params.get('deck_ids', str(pk)).split(','),
        })
        selection.is_valid(raise_exception=True)
        deck_ids = sorted(set(selection.validated_data['deck_ids']))
        selection_filter = Q(source_deck_ids=deck_ids)
        if deck_ids == [deck.pk]:
            selection_filter |= Q(source_deck_ids=[])
        session = (
            LearnSession.objects.filter(
                selection_filter,
                user=request.user,
                deck=deck,
                status=LearnSession.Status.ACTIVE,
            )
            .order_by('-updated_at', '-id')
            .first()
        )
        if session is None:
            return Response(status=status.HTTP_204_NO_CONTENT)
        return Response(LearnSessionSerializer(session).data)

    def post(self, request, pk):
        deck = get_object_or_404(
            Deck.objects.filter(_readable_deck_filter(request.user)).distinct(),
            pk=pk,
        )
        serializer = LearnSessionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        options = serializer.validated_data

        deck_ids = sorted(set(options.get('deck_ids', [deck.pk])))
        decks = list(Deck.objects.filter(_readable_deck_filter(request.user), pk__in=deck_ids).distinct())
        if deck.pk not in deck_ids or len(decks) != len(deck_ids):
            return Response({'detail': 'Một hoặc nhiều bộ thẻ không còn khả dụng.'}, status=status.HTTP_400_BAD_REQUEST)
        session = create_learn_session(user=request.user, deck=deck, options=options, decks=decks)
        if session is None:
            return Response(
                {'detail': 'No cards match the selected scope.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(LearnSessionSerializer(session).data, status=status.HTTP_201_CREATED)


class LearnSessionDetailView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        session = get_object_or_404(
            LearnSession.objects.select_related('deck').filter(user=request.user),
            pk=pk,
        )
        return Response(LearnSessionSerializer(session).data)

    def delete(self, request, pk):
        session = get_object_or_404(LearnSession.objects.filter(user=request.user), pk=pk)
        session.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


def _owned_learn_session(request, pk):
    from api.services.learn import require_cloze_access

    session = get_object_or_404(
        LearnSession.objects.select_related('deck').filter(user=request.user),
        pk=pk,
    )
    require_cloze_access(request.user, session.enabled_question_types)
    return session


def _answer_response(question):
    from api.services.learn_choice_ids import public_correct_choice_id

    session = LearnSession.objects.get(pk=question.session_id)
    return {
        'question_id': question.pk,
        'is_correct': question.is_correct,
        'submitted_answer': question.submitted_answer,
        'correct_answer': question.correct_answer_snapshot,
        'correct_choice_id': public_correct_choice_id(question),
        'reading': question.card.front_reading,
        'word': question.card.front_content,
        'meaning': question.card.back_content,
        'session': LearnSessionSerializer(session).data,
    }


class LearnQuestionView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        session = _owned_learn_session(request, pk)
        if session.status == LearnSession.Status.COMPLETED:
            return Response({
                'session_complete': True,
                'session': LearnSessionSerializer(session).data,
            })
        question = build_question(session)
        if question is None:
            return Response({'detail': 'No question is available.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(LearnQuestionSerializer(question).data)


class LearnAnswerView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        session = _owned_learn_session(request, pk)
        serializer = LearnAnswerSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            question = grade_question(session=session, **serializer.validated_data)
        except QuestionAlreadyAnswered:
            return Response({'detail': 'Question was already answered.'}, status=status.HTTP_409_CONFLICT)
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        if question is None:
            return Response({'detail': 'Question not found.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(_answer_response(question))


class LearnSkipView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        session = _owned_learn_session(request, pk)
        pending = session.questions.filter(status='pending').order_by('-created_at', '-id').first()
        if pending is None:
            return Response({'detail': 'No pending question.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            question = grade_question(session=session, question_id=pending.pk, skipped=True)
        except QuestionAlreadyAnswered:
            return Response({'detail': 'Question was already answered.'}, status=status.HTTP_409_CONFLICT)
        return Response(_answer_response(question))


class LearnPauseView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        session = _owned_learn_session(request, pk)
        session.updated_at = timezone.now()
        session.save(update_fields=['updated_at'])
        return Response(LearnSessionSerializer(session).data)


class LearnRelearnView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        session = _owned_learn_session(request, pk)
        repeated = create_relearn_session(session)
        if repeated is None:
            return Response(
                {'detail': 'No unmastered cards remain.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(
            LearnSessionSerializer(repeated).data,
            status=status.HTTP_201_CREATED,
        )


def _test_session_queryset(request):
    return TestSession.objects.filter(user=request.user).filter(
        Q(exam__isnull=True) | Q(exam__owner=request.user) | Q(exam__is_public=True)
    ).select_related('deck', 'source_session', 'exam').prefetch_related(
        'questions__response'
    )


def _owned_test_session(request, pk):
    return get_object_or_404(_test_session_queryset(request), pk=pk)


class TestSessionCreateView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        deck = get_object_or_404(
            Deck.objects.filter(_readable_deck_filter(request.user)).distinct(), pk=pk
        )
        draft = _test_session_queryset(request).filter(
            deck=deck, status=TestSession.Status.DRAFT
        ).order_by('-updated_at', '-id').first()
        latest = TestSession.objects.filter(
            user=request.user, deck=deck, status=TestSession.Status.SUBMITTED
        ).order_by('-submitted_at', '-id').values_list('id', flat=True).first()
        if draft is None:
            return Response({'draft': None, 'latest_submitted_id': latest})
        return Response({'draft': TestSessionSerializer(draft).data, 'latest_submitted_id': latest})

    def post(self, request, pk):
        deck = get_object_or_404(
            Deck.objects.filter(_readable_deck_filter(request.user)).distinct(), pk=pk
        )
        serializer = TestSessionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        options = dict(serializer.validated_data)
        source_session_id = options.pop('source_session_id', None)
        source_session = None
        if source_session_id is not None:
            source_session = get_object_or_404(
                TestSession.objects.filter(
                    user=request.user,
                    deck=deck,
                    status=TestSession.Status.SUBMITTED,
                ),
                pk=source_session_id,
            )
        session = create_test_session(
            user=request.user, deck=deck, options=options, source_session=source_session
        )
        if session is None:
            return Response(
                {'detail': 'Không có thẻ phù hợp với phạm vi đã chọn.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        session = _test_session_queryset(request).get(pk=session.pk)
        return Response(TestSessionSerializer(session).data, status=status.HTTP_201_CREATED)


class TestSessionDetailView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        session = _owned_test_session(request, pk)
        if session.status == TestSession.Status.SUBMITTED:
            return Response(TestResultSerializer(session).data)
        return Response(TestSessionSerializer(session).data)

    def delete(self, request, pk):
        session = _owned_test_session(request, pk)
        if session.status != TestSession.Status.DRAFT:
            return Response(
                {'detail': 'Chỉ có thể hủy bài kiểm tra đang làm.'},
                status=status.HTTP_409_CONFLICT,
            )
        session.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class TestResponseView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def put(self, request, pk, question_id):
        session = _owned_test_session(request, pk)
        question = get_object_or_404(TestQuestion.objects.filter(session=session), pk=question_id)
        serializer = TestResponseInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            response = save_test_response(
                session=session, question=question, data=serializer.validated_data
            )
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except TypeError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({
            'question_id': question.pk,
            'submitted_text': response.submitted_text,
            'selected_choice_id': response.selected_choice_id,
            'selected_boolean': response.selected_boolean,
            'answered_at': response.answered_at,
        })


class TestSubmitView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        session = _owned_test_session(request, pk)
        submitted = submit_test_session(session)
        submitted = _test_session_queryset(request).get(pk=submitted.pk)
        return Response(TestResultSerializer(submitted).data)


class TestResultsView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        session = _owned_test_session(request, pk)
        if session.status != TestSession.Status.SUBMITTED:
            return Response(
                {'detail': 'Bài kiểm tra chưa được nộp.'},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(TestResultSerializer(session).data)


class TestRetryIncorrectView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        session = _owned_test_session(request, pk)
        if session.exam_id:
            return Response({'detail': 'Hãy bắt đầu lượt mới từ trang bài kiểm tra.'}, status=400)
        if session.status != TestSession.Status.SUBMITTED:
            return Response(
                {'detail': 'Bài kiểm tra chưa được nộp.'},
                status=status.HTTP_409_CONFLICT,
            )
        retry = retry_incorrect_session(session)
        if retry is None:
            return Response(
                {'detail': 'Không có câu sai để làm lại.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        retry = _test_session_queryset(request).get(pk=retry.pk)
        return Response(TestSessionSerializer(retry).data, status=status.HTTP_201_CREATED)


class TestLearnIncorrectView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        session = _owned_test_session(request, pk)
        if session.exam_id:
            return Response({'detail': 'Hãy bắt đầu lượt mới từ trang bài kiểm tra.'}, status=400)
        if session.status != TestSession.Status.SUBMITTED:
            return Response({'detail': 'Bài kiểm tra chưa được nộp.'}, status=status.HTTP_409_CONFLICT)
        learn = create_learn_from_incorrect(session)
        if learn is None:
            return Response({'detail': 'Không có câu sai để học lại.'}, status=status.HTTP_400_BAD_REQUEST)
        return Response(LearnSessionSerializer(learn).data, status=status.HTTP_201_CREATED)


class ReviewSummaryView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        progress = CardProgress.objects.filter(user=request.user)
        status_counts = {status: 0 for status in CardProgress.Status.values}
        for row in progress.values('status').annotate(total=Count('id')):
            status_counts[row['status']] = row['total']

        own_cards = Card.objects.filter(deck__user=request.user)
        own_progress_count = progress.filter(card__deck__user=request.user).count()
        new_count = max(0, own_cards.count() - own_progress_count)
        status_counts[CardProgress.Status.NEW] += new_count
        due_count = progress.filter(next_review_at__lte=timezone.now()).count() + new_count
        return Response(
            {
                'due_count': due_count,
                'status_counts': status_counts,
                'total_reviews': ReviewLog.objects.filter(progress__user=request.user).count(),
            }
        )


class ReviewHistoryView(generics.ListAPIView):
    serializer_class = RecentCardProgressSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return CardProgress.objects.filter(
            user=self.request.user,
            last_reviewed_at__isnull=False,
        ).select_related('card__deck').order_by('-last_reviewed_at', '-id')
