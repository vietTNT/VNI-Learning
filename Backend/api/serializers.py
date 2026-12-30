from io import BytesIO
import json
import warnings

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.base import ContentFile
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, prefetch_related_objects
from PIL import Image, ImageOps, UnidentifiedImageError
from rest_framework import serializers
from .models import (
    Book, BookDeck, Card, CardProgress, Deck, LearnQuestion, LearnSession, ReviewLog,
    TestQuestion, TestResponse, TestSession,
)
from api.services.book_covers import SYSTEM_BOOK_COVER_KEYS, validate_book_cover
from api.services.accounts import normalize_identity_email
from api.services.card_examples import clean_example, clean_examples, read_examples, examples_from_payload, replace_examples
from api.services.legacy_books import is_legacy_n2_book_owner, legacy_book_id_for_deck
from api.services.reading_distractors import defer_reading_distractor_rebuilds

User = get_user_model()


def _deck_book_id(deck):
    return legacy_book_id_for_deck(deck)


class GmailField(serializers.CharField):
    default_error_messages = {
        'invalid': 'Gmail không hợp lệ.',
        'domain': 'Ứng dụng hiện chỉ hỗ trợ địa chỉ @gmail.com.',
    }

    def to_internal_value(self, data):
        value = normalize_identity_email(super().to_internal_value(data))
        try:
            validate_email(value)
        except DjangoValidationError:
            self.fail('invalid')
        if value.rsplit('@', 1)[-1] != 'gmail.com':
            self.fail('domain')
        return value


class RegisterSerializer(serializers.Serializer):
    email = GmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate(self, attrs):
        if set(self.initial_data) - {'email', 'password'}:
            raise serializers.ValidationError('Đăng ký chỉ nhận Gmail và mật khẩu.')
        email = attrs['email']
        if User.objects.filter(Q(username__iexact=email) | Q(email__iexact=email)).exists():
            raise serializers.ValidationError({'email': 'Gmail này đã được đăng ký.'})
        candidate = User(username=email, email=email)
        try:
            validate_password(attrs['password'], user=candidate)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({'password': list(exc.messages)}) from exc
        return attrs

    def create(self, validated_data):
        email = validated_data['email']
        try:
            with transaction.atomic():
                return User.objects.create_user(
                    username=email,
                    email=email,
                    password=validated_data['password'],
                    display_name=email.split('@', 1)[0],
                )
        except IntegrityError as exc:
            raise serializers.ValidationError({'email': 'Gmail này đã được đăng ký.'}) from exc


class EmailLoginSerializer(serializers.Serializer):
    email = GmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate(self, attrs):
        user = authenticate(
            request=self.context.get('request'),
            username=attrs['email'],
            password=attrs['password'],
        )
        if user is None or not user.is_active:
            raise serializers.ValidationError('Gmail hoặc mật khẩu không chính xác.')
        attrs['user'] = user
        return attrs


class AccountSerializer(serializers.ModelSerializer):
    avatar_url = serializers.SerializerMethodField()
    joined_at = serializers.DateTimeField(source='date_joined', read_only=True)
    has_usable_password = serializers.SerializerMethodField()
    has_password_auth = serializers.SerializerMethodField()
    has_google_auth = serializers.BooleanField(source='google_linked', read_only=True)
    auth_methods = serializers.SerializerMethodField()
    is_n2_book_creator = serializers.SerializerMethodField()

    def get_is_n2_book_creator(self, instance):
        return is_legacy_n2_book_owner(instance)

    def get_avatar_url(self, instance):
        if not instance.avatar:
            return ''
        request = self.context.get('request')
        return request.build_absolute_uri(instance.avatar.url) if request else instance.avatar.url

    def get_has_usable_password(self, instance):
        return instance.has_usable_password()

    def get_has_password_auth(self, instance):
        return instance.has_usable_password()

    def get_auth_methods(self, instance):
        methods = []
        if instance.has_usable_password():
            methods.append('password')
        if instance.google_linked:
            methods.append('google')
        return methods

    class Meta:
        model = User
        fields = [
            'id', 'email', 'display_name', 'bio', 'avatar_url', 'email_verified',
            'google_linked', 'joined_at', 'has_usable_password', 'has_password_auth',
            'has_google_auth', 'auth_methods', 'is_n2_book_creator',
            'is_staff', 'is_superuser',
        ]
        read_only_fields = ['id', 'email', 'avatar_url', 'email_verified', 'google_linked', 'joined_at', 'has_usable_password', 'is_staff', 'is_superuser']


class ProfileUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['display_name', 'bio']

    def validate_display_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError('Tên hiển thị không được để trống.')
        return value


class AvatarUploadSerializer(serializers.Serializer):
    avatar = serializers.FileField()

    def validate_avatar(self, uploaded):
        if uploaded.size > 2 * 1024 * 1024:
            raise serializers.ValidationError('Avatar không được vượt quá 2MB.')
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error', Image.DecompressionBombWarning)
                image = Image.open(uploaded)
                if image.width * image.height > min(settings.MAX_IMAGE_PIXELS, 20_000_000):
                    raise serializers.ValidationError('Kích thước ảnh quá lớn.')
                image.verify()
                uploaded.seek(0)
                image = Image.open(uploaded)
                image_format = image.format
                image = ImageOps.exif_transpose(image)
            if image_format not in {'JPEG', 'PNG', 'WEBP'}:
                raise serializers.ValidationError('Avatar chỉ hỗ trợ JPEG, PNG hoặc WEBP.')
            image.thumbnail((512, 512), Image.Resampling.LANCZOS)
            output = BytesIO()
            output_format = 'JPEG' if image_format == 'JPEG' else image_format
            if output_format == 'JPEG' and image.mode not in {'RGB', 'L'}:
                image = image.convert('RGB')
            image.save(output, format=output_format, quality=88, optimize=True)
            extension = {'JPEG': 'jpg', 'PNG': 'png', 'WEBP': 'webp'}[output_format]
            return ContentFile(output.getvalue(), name=f'avatar.{extension}')
        except serializers.ValidationError:
            raise
        except (
            UnidentifiedImageError,
            OSError,
            ValueError,
            Image.DecompressionBombError,
            Image.DecompressionBombWarning,
        ) as exc:
            raise serializers.ValidationError('Tệp avatar không hợp lệ.') from exc


class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(required=False, write_only=True, trim_whitespace=False)
    new_password = serializers.CharField(write_only=True, trim_whitespace=False)
    confirm_password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate(self, attrs):
        user = self.context['request'].user
        if attrs['new_password'] != attrs['confirm_password']:
            raise serializers.ValidationError({'confirm_password': 'Mật khẩu xác nhận không khớp.'})
        if user.has_usable_password() and not user.check_password(attrs.get('current_password', '')):
            raise serializers.ValidationError({'current_password': 'Mật khẩu hiện tại không chính xác.'})
        try:
            validate_password(attrs['new_password'], user=user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({'new_password': list(exc.messages)}) from exc
        return attrs

class CardSerializer(serializers.ModelSerializer):
    # Quan trọng: Khai báo id để backend nhận diện được thẻ cũ khi update
    id = serializers.IntegerField(required=False)
    examples = serializers.JSONField(required=False, write_only=True)

    def to_representation(self, instance):
        result = super().to_representation(instance)
        result['examples'] = read_examples(instance)
        return result

    def to_internal_value(self, data):
        data = data.copy()
        if 'examples' in data:
            try:
                data['examples'] = clean_examples(data['examples'])
            except ValueError as exc:
                raise serializers.ValidationError({'examples': str(exc)}) from exc
        for field in ('example_sentence', 'example_translation'):
            if field in data:
                try:
                    data[field] = clean_example(data[field])
                except ValueError as exc:
                    raise serializers.ValidationError({field: str(exc)}) from exc
        return super().to_internal_value(data)

    class Meta:
        model = Card
        fields = [
            'id', 'front_content', 'front_reading', 'back_content',
            'example_sentence', 'example_translation', 'examples',
        ]

class DeckSerializer(serializers.ModelSerializer):
    # Bỏ read_only=True để cho phép gửi dữ liệu cards lên khi update
    cards = CardSerializer(many=True)
    author_name = serializers.SerializerMethodField()

    def to_representation(self, instance):
        prefetch_related_objects([instance], 'cards__examples')
        return super().to_representation(instance)

    def validate_cards(self, cards):
        existing = {card.id: card for card in self.instance.cards.all()} if self.instance else {}
        for index, data in enumerate(cards, start=1):
            if 'examples' in data:
                continue
            if not {'example_sentence', 'example_translation'} & data.keys():
                continue
            previous = existing.get(data.get('id'))
            sentence = data.get('example_sentence', getattr(previous, 'example_sentence', ''))
            translation = data.get('example_translation', getattr(previous, 'example_translation', ''))
            if translation.strip() and not sentence.strip():
                raise serializers.ValidationError(f'Thẻ {index}: Hãy nhập câu ví dụ trước khi nhập bản dịch.')
        return cards

    def get_author_name(self, obj):
        user = getattr(obj, 'user', None)
        if not user:
            return ''
        if hasattr(user, 'get_display_name'):
            return user.get_display_name()
        return (getattr(user, 'display_name', '') or getattr(user, 'username', '')).split('@')[0]

    class Meta:
        model = Deck
        fields = ['id', 'title', 'front_lang', 'back_lang', 'level', 'created_at', 'cards', 'is_public', 'author_name']
        read_only_fields = ['created_at', 'author_name']

    # --- LOGIC UPDATE (SỬA BỘ THẺ) ---
    @transaction.atomic
    def update(self, instance, validated_data):
        with defer_reading_distractor_rebuilds():
            return self._update_deck_and_cards(instance, validated_data)

    def _update_deck_and_cards(self, instance, validated_data):
        # 1. Cập nhật thông tin cơ bản của Deck (Tên, ngôn ngữ...)
        instance.title = validated_data.get('title', instance.title)
        instance.front_lang = validated_data.get('front_lang', instance.front_lang)
        instance.back_lang = validated_data.get('back_lang', instance.back_lang)
        instance.level = validated_data.get('level', instance.level)
        instance.is_public = validated_data.get('is_public', instance.is_public)
        instance.save()

        # 2. Xử lý danh sách Cards (Nếu có gửi kèm)
        if 'cards' in validated_data:
            cards_data = validated_data.pop('cards')

            # Lấy danh sách ID các thẻ hiện đang có trong Database
            existing_ids = [c.id for c in instance.cards.all()]
            # Lấy danh sách ID các thẻ Frontend gửi lên (chỉ thẻ cũ mới có ID)
            incoming_ids = [item.get('id') for item in cards_data if item.get('id')]

            # A. XÓA: Những thẻ có trong DB nhưng KHÔNG có trong danh sách gửi lên
            for card_id in existing_ids:
                if card_id not in incoming_ids:
                    Card.objects.filter(id=card_id).delete()

            # B. THÊM MỚI & SỬA
            for card_data in cards_data:
                card_id = card_data.get('id')

                if card_id and card_id in existing_ids:
                    # Có ID -> Update nội dung thẻ cũ
                    card = Card.objects.select_for_update().get(id=card_id, deck=instance)
                    card.front_content = card_data.get('front_content', card.front_content)
                    card.back_content = card_data.get('back_content', card.back_content)
                    card.front_reading = card_data.get('front_reading', card.front_reading)
                    if {'examples', 'example_sentence', 'example_translation'} & card_data.keys():
                        replace_examples(card, examples_from_payload(card_data, card=card), save=False)
                    card.save()
                else:
                    # Không có ID (hoặc ID lạ) -> Tạo thẻ mới
                    examples = examples_from_payload(card_data)
                    fields = {key: value for key, value in card_data.items() if key != 'examples'}
                    card = Card.objects.create(deck=instance, **fields)
                    replace_examples(card, examples)

        return instance


class DeckListSerializer(serializers.ModelSerializer):
    author_name = serializers.SerializerMethodField()

    def get_author_name(self, obj):
        user = getattr(obj, 'user', None)
        if not user:
            return ''
        if hasattr(user, 'get_display_name'):
            return user.get_display_name()
        return (getattr(user, 'display_name', '') or getattr(user, 'username', '')).split('@')[0]
    card_count = serializers.IntegerField(read_only=True)
    book_id = serializers.SerializerMethodField()
    name = serializers.CharField(source='title', read_only=True)
    icon_or_cover = serializers.SerializerMethodField()

    def get_book_id(self, obj):
        return _deck_book_id(obj)

    def get_icon_or_cover(self, obj):
        return None

    class Meta:
        model = Deck
        fields = [
            'id',
            'title',
            'name',
            'level',
            'front_lang',
            'back_lang',
            'created_at',
            'is_public',
            'author_name',
            'card_count',
            'book_id',
            'icon_or_cover',
        ]


class BookCoverInputSerializer(serializers.Serializer):
    type = serializers.ChoiceField(choices=Book.CoverType.choices)
    key = serializers.CharField(required=False, allow_blank=True, max_length=64)


class BookCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=150, trim_whitespace=True)
    description = serializers.CharField(
        required=False,
        allow_blank=True,
        default='',
        max_length=200,
        trim_whitespace=True,
    )
    level = serializers.ChoiceField(choices=Book.Level.choices)
    cover = BookCoverInputSerializer()
    cover_file = serializers.FileField(required=False, write_only=True)
    deck_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        allow_empty=False,
        write_only=True,
    )

    def to_internal_value(self, data):
        if hasattr(data, 'getlist'):
            mutable = {
                key: data.getlist(key) if key == 'deck_ids' else data.get(key)
                for key in data
            }
            if len(mutable.get('deck_ids', [])) == 1 and isinstance(mutable['deck_ids'][0], str):
                try:
                    decoded_ids = json.loads(mutable['deck_ids'][0])
                    if isinstance(decoded_ids, list):
                        mutable['deck_ids'] = decoded_ids
                except (TypeError, ValueError):
                    pass
        else:
            mutable = data.copy() if hasattr(data, 'copy') else dict(data)
        cover = mutable.get('cover')
        if isinstance(cover, str):
            try:
                mutable['cover'] = json.loads(cover)
            except (TypeError, ValueError) as exc:
                raise serializers.ValidationError({'cover': 'Thông tin ảnh bìa không hợp lệ.'}) from exc
        return super().to_internal_value(mutable)

    def validate_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError('Tên sách không được để trống.')
        return value

    def validate(self, attrs):
        if self.instance and 'cover' not in attrs:
            attrs['cover'] = {
                'type': self.instance.cover_type,
                'key': self.instance.cover_key,
            }
        if self.instance and 'deck_ids' not in attrs:
            attrs['deck_ids'] = list(
                self.instance.book_decks.order_by('position').values_list('deck_id', flat=True)
            )
        cover = attrs['cover']
        cover_file = attrs.get('cover_file')
        if cover['type'] == Book.CoverType.SYSTEM:
            if cover.get('key') not in SYSTEM_BOOK_COVER_KEYS:
                raise serializers.ValidationError({'cover': {'key': 'Ảnh bìa hệ thống không hợp lệ.'}})
            if cover_file is not None:
                raise serializers.ValidationError({'cover_file': 'Ảnh hệ thống không nhận tệp tải lên.'})
        else:
            if cover.get('key'):
                raise serializers.ValidationError({'cover': {'key': 'Ảnh tùy chỉnh không nhận cover key.'}})
            keeps_existing_custom_cover = bool(
                self.instance
                and self.instance.cover_type == Book.CoverType.CUSTOM
                and self.instance.cover_image
            )
            if cover_file is None and not keeps_existing_custom_cover:
                raise serializers.ValidationError({'cover_file': 'Phải tải lên ảnh bìa tùy chỉnh.'})
            if cover_file is not None:
                attrs['cover_file'] = validate_book_cover(cover_file)

        deck_ids = list(dict.fromkeys(attrs['deck_ids']))
        user = self.context['request'].user
        owned_ids = set(
            Deck.objects.filter(user=user, id__in=deck_ids).values_list('id', flat=True)
        )
        if owned_ids != set(deck_ids):
            raise serializers.ValidationError(
                {'deck_ids': 'Một hoặc nhiều bộ thẻ không tồn tại hoặc không thuộc quyền sở hữu của bạn.'}
            )
        attrs['deck_ids'] = deck_ids
        return attrs

    def create(self, validated_data):
        user = self.context['request'].user
        deck_ids = validated_data.pop('deck_ids')
        cover = validated_data.pop('cover')
        cover_file = validated_data.pop('cover_file', None)
        saved_cover_name = ''

        try:
            with transaction.atomic():
                locked_decks = {
                    deck.id: deck
                    for deck in Deck.objects.select_for_update().filter(user=user, id__in=deck_ids)
                }
                if set(locked_decks) != set(deck_ids):
                    raise serializers.ValidationError(
                        {'deck_ids': 'Một hoặc nhiều bộ thẻ không còn khả dụng.'}
                    )
                book = Book.objects.create(
                    owner=user,
                    cover_type=cover['type'],
                    cover_key=cover.get('key', '') if cover['type'] == Book.CoverType.SYSTEM else '',
                    cover_image=cover_file,
                    **validated_data,
                )
                if book.cover_image:
                    saved_cover_name = book.cover_image.name
                BookDeck.objects.bulk_create([
                    BookDeck(book=book, deck=locked_decks[deck_id], position=position)
                    for position, deck_id in enumerate(deck_ids)
                ])
                return book
        except Exception:
            if saved_cover_name:
                Book._meta.get_field('cover_image').storage.delete(saved_cover_name)
            raise

    def update(self, instance, validated_data):
        user = self.context['request'].user
        deck_ids = validated_data.pop('deck_ids')
        cover = validated_data.pop('cover')
        cover_file = validated_data.pop('cover_file', None)
        storage = Book._meta.get_field('cover_image').storage
        previous_cover_name = instance.cover_image.name if instance.cover_image else ''
        saved_cover_name = ''

        try:
            with transaction.atomic():
                book = Book.objects.select_for_update().get(pk=instance.pk, owner=user)
                locked_decks = {
                    deck.id: deck
                    for deck in Deck.objects.select_for_update().filter(user=user, id__in=deck_ids)
                }
                if set(locked_decks) != set(deck_ids):
                    raise serializers.ValidationError(
                        {'deck_ids': 'Một hoặc nhiều bộ thẻ không còn khả dụng.'}
                    )

                for field, value in validated_data.items():
                    setattr(book, field, value)
                book.cover_type = cover['type']
                book.cover_key = cover.get('key', '') if cover['type'] == Book.CoverType.SYSTEM else ''
                if cover['type'] == Book.CoverType.SYSTEM:
                    book.cover_image = None
                elif cover_file is not None:
                    book.cover_image = cover_file
                book.save()
                if cover_file is not None and book.cover_image:
                    saved_cover_name = book.cover_image.name

                book.book_decks.all().delete()
                BookDeck.objects.bulk_create([
                    BookDeck(book=book, deck=locked_decks[deck_id], position=position)
                    for position, deck_id in enumerate(deck_ids)
                ])

                current_cover_name = book.cover_image.name if book.cover_image else ''
                if previous_cover_name and previous_cover_name != current_cover_name:
                    transaction.on_commit(lambda name=previous_cover_name: storage.delete(name))
                return book
        except Exception:
            if saved_cover_name and saved_cover_name != previous_cover_name:
                storage.delete(saved_cover_name)
            raise


class OrderedBookDeckSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(source='deck_id', read_only=True)
    name = serializers.CharField(source='deck.title', read_only=True)
    title = serializers.CharField(source='deck.title', read_only=True)
    level = serializers.CharField(source='deck.level', read_only=True)
    card_count = serializers.IntegerField(read_only=True)
    icon_or_cover = serializers.SerializerMethodField()

    def get_icon_or_cover(self, obj):
        return None

    class Meta:
        model = BookDeck
        fields = ['id', 'name', 'title', 'level', 'card_count', 'icon_or_cover', 'position']


class BookSerializer(serializers.ModelSerializer):
    owner_id = serializers.IntegerField(read_only=True)
    author_name = serializers.SerializerMethodField()

    def get_author_name(self, instance):
        owner = getattr(instance, 'owner', None)
        if not owner:
            return ''
        if hasattr(owner, 'get_display_name'):
            return owner.get_display_name()
        return (getattr(owner, 'display_name', '') or getattr(owner, 'username', '')).split('@')[0]
    cover_url = serializers.SerializerMethodField()
    cover = serializers.SerializerMethodField()
    deck_count = serializers.SerializerMethodField()
    total_card_count = serializers.SerializerMethodField()
    ordered_decks = serializers.SerializerMethodField()

    def _rows(self, instance):
        prefetched = getattr(instance, 'ordered_book_decks', None)
        if prefetched is not None:
            return prefetched
        if hasattr(instance, '_serialized_book_decks'):
            return instance._serialized_book_decks
        instance._serialized_book_decks = list(
            instance.book_decks.select_related('deck')
            .annotate(card_count=Count('deck__cards'))
            .order_by('position', 'id')
        )
        return instance._serialized_book_decks

    def get_cover_url(self, instance):
        if instance.cover_type != Book.CoverType.CUSTOM or not instance.cover_image:
            return ''
        request = self.context.get('request')
        path = f'/api/books/{instance.pk}/cover/'
        return request.build_absolute_uri(path) if request else path

    def get_cover(self, instance):
        return {
            'type': instance.cover_type,
            'key': instance.cover_key if instance.cover_type == Book.CoverType.SYSTEM else '',
            'url': self.get_cover_url(instance),
        }

    def get_deck_count(self, instance):
        return len(self._rows(instance))

    def get_total_card_count(self, instance):
        return sum(row.card_count for row in self._rows(instance))

    def get_ordered_decks(self, instance):
        return OrderedBookDeckSerializer(self._rows(instance), many=True).data

    class Meta:
        model = Book
        fields = [
            'id', 'owner_id', 'author_name', 'name', 'description', 'level', 'is_public', 'cover_type',
            'cover_key', 'cover_url', 'cover', 'deck_count', 'total_card_count',
            'ordered_decks', 'created_at', 'updated_at',
        ]
        read_only_fields = fields


class ReviewRatingSerializer(serializers.Serializer):
    rating = serializers.ChoiceField(choices=ReviewLog.Rating.choices)


class CardProgressSerializer(serializers.ModelSerializer):
    card_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = CardProgress
        fields = [
            'card_id',
            'status',
            'known_count',
            'unknown_count',
            'ease_factor',
            'interval_days',
            'review_count',
            'next_review_at',
            'last_reviewed_at',
            'created_at',
            'updated_at',
        ]


class CardProgressStatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=[CardProgress.Status.KNOWN, CardProgress.Status.UNKNOWN]
    )


class ReviewLogSerializer(serializers.ModelSerializer):
    card_id = serializers.IntegerField(source='progress.card_id', read_only=True)
    deck_id = serializers.IntegerField(source='progress.card.deck_id', read_only=True)
    deck_title = serializers.CharField(source='progress.card.deck.title', read_only=True)

    class Meta:
        model = ReviewLog
        fields = [
            'id',
            'card_id',
            'deck_id',
            'deck_title',
            'rating',
            'reviewed_at',
            'previous_interval_days',
            'next_interval_days',
            'next_review_at',
        ]


class RecentCardProgressSerializer(serializers.ModelSerializer):
    card_id = serializers.IntegerField(read_only=True)
    deck_id = serializers.IntegerField(source='card.deck_id', read_only=True)
    deck_title = serializers.CharField(source='card.deck.title', read_only=True)

    class Meta:
        model = CardProgress
        fields = ['id', 'card_id', 'deck_id', 'deck_title', 'status', 'last_reviewed_at']


class LearnSessionCreateSerializer(serializers.Serializer):
    deck_ids = serializers.ListField(child=serializers.IntegerField(min_value=1), allow_empty=False, max_length=200, required=False)
    scope = serializers.ChoiceField(choices=LearnSession.Scope.choices, default=LearnSession.Scope.NOT_KNOWN)
    direction = serializers.ChoiceField(
        choices=LearnSession.Direction.choices,
        default=LearnSession.Direction.FRONT_TO_BACK,
    )
    question_types = serializers.ListField(
        child=serializers.ChoiceField(choices=LearnQuestion.QuestionType.choices),
        allow_empty=False,
        default=[LearnQuestion.QuestionType.MULTIPLE_CHOICE, LearnQuestion.QuestionType.WRITTEN],
    )
    limit = serializers.JSONField(default=20)

    def validate_question_types(self, value):
        if 'cloze' in value and value != ['cloze']:
            raise serializers.ValidationError('Hãy chọn riêng chế độ điền từ vào chỗ trống.')
        if len(value) != len(set(value)):
            raise serializers.ValidationError('Question types must be unique.')
        return value

    def validate_limit(self, value):
        if value not in (10, 20, 'all') or isinstance(value, bool):
            raise serializers.ValidationError('Limit must be 10, 20, or all.')
        return value


class LearnSessionSerializer(serializers.ModelSerializer):
    user_id = serializers.IntegerField(read_only=True)
    deck_id = serializers.IntegerField(read_only=True)
    question_types = serializers.JSONField(source='enabled_question_types', read_only=True)
    learning_cards = serializers.SerializerMethodField()
    remaining_cards = serializers.SerializerMethodField()
    correct_answers = serializers.SerializerMethodField()
    current_streak = serializers.SerializerMethodField()

    def _state_counts(self, instance):
        if not hasattr(instance, '_learn_state_counts'):
            instance._learn_state_counts = {
                row['state']: row['total']
                for row in instance.session_cards.values('state').annotate(total=Count('id'))
            }
        return instance._learn_state_counts

    def get_learning_cards(self, instance):
        return self._state_counts(instance).get('learning', 0)

    def get_remaining_cards(self, instance):
        return self._state_counts(instance).get('new', 0)

    def _answer_stats(self, instance):
        if not hasattr(instance, '_learn_answer_stats'):
            answers = list(
                instance.questions
                .filter(status=LearnQuestion.Status.ANSWERED)
                .order_by('-answered_at', '-id')
                .values_list('is_correct', flat=True)
            )
            streak = 0
            for is_correct in answers:
                if is_correct is not True:
                    break
                streak += 1
            instance._learn_answer_stats = {
                'correct_answers': sum(is_correct is True for is_correct in answers),
                'current_streak': streak,
            }
        return instance._learn_answer_stats

    def get_correct_answers(self, instance):
        return self._answer_stats(instance)['correct_answers']

    def get_current_streak(self, instance):
        return self._answer_stats(instance)['current_streak']

    class Meta:
        model = LearnSession
        fields = [
            'id', 'user_id', 'deck_id', 'source_deck_ids', 'status', 'scope', 'direction',
            'question_types', 'total_cards', 'mastered_cards', 'learning_cards',
            'remaining_cards', 'correct_answers', 'current_streak', 'started_at',
            'updated_at', 'completed_at',
        ]


class LearnQuestionSerializer(serializers.ModelSerializer):
    choices = serializers.SerializerMethodField()

    def get_choices(self, obj):
        from api.services.learn_choice_ids import public_choices

        return public_choices(obj)

    class Meta:
        model = LearnQuestion
        fields = [
            'id', 'question_type', 'direction', 'prompt_snapshot',
            'example_snapshot', 'hint_snapshot', 'hint_available',
            'hint_required', 'ambiguity_mode',
            'choices', 'status', 'created_at',
        ]
        read_only_fields = fields


class LearnAnswerSerializer(serializers.Serializer):
    question_id = serializers.IntegerField()
    selected_card_id = serializers.IntegerField(required=False)
    selected_choice_id = serializers.CharField(required=False, max_length=64)
    answer = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False)


class TestSessionCreateSerializer(serializers.Serializer):
    scope = serializers.ChoiceField(choices=TestSession.Scope.choices, default=TestSession.Scope.ALL)
    question_count = serializers.JSONField(default=10)
    question_types = serializers.ListField(
        child=serializers.ChoiceField(choices=TestQuestion.QuestionType.choices),
        allow_empty=False,
        default=list(TestQuestion.QuestionType.values),
    )
    direction = serializers.ChoiceField(
        choices=LearnSession.Direction.choices,
        default=LearnSession.Direction.FRONT_TO_BACK,
    )
    option_count = serializers.ChoiceField(choices=[4, 6, 8], default=6)
    distractor_difficulty = serializers.ChoiceField(
        choices=TestSession.Difficulty.choices,
        default=TestSession.Difficulty.HARD,
    )
    shuffle_questions = serializers.BooleanField(default=True)
    shuffle_choices = serializers.BooleanField(default=True)
    source_session_id = serializers.IntegerField(required=False)

    def validate_question_count(self, value):
        if value not in (5, 10, 20, 'all') or isinstance(value, bool):
            raise serializers.ValidationError('Question count must be 5, 10, 20, or all.')
        return value

    def validate_question_types(self, value):
        if len(value) != len(set(value)):
            raise serializers.ValidationError('Question types must be unique.')
        return value

    def validate(self, attrs):
        if attrs.get('scope') == TestSession.Scope.INCORRECT and not attrs.get('source_session_id'):
            raise serializers.ValidationError({'source_session_id': 'A previous submitted test is required.'})
        return attrs


class TestResponseDraftSerializer(serializers.ModelSerializer):
    class Meta:
        model = TestResponse
        fields = ['submitted_text', 'selected_choice_id', 'selected_boolean', 'answered_at']
        read_only_fields = fields


class TestQuestionDraftSerializer(serializers.ModelSerializer):
    response = TestResponseDraftSerializer(read_only=True)

    class Meta:
        model = TestQuestion
        fields = [
            'id', 'position', 'question_type', 'exam_question_type', 'direction', 'prompt_snapshot',
            'presented_answer_snapshot', 'prompt_reading_snapshot', 'choices', 'points', 'response',
        ]
        read_only_fields = fields


class TestSessionSerializer(serializers.ModelSerializer):
    exam_title = serializers.CharField(source='exam.title', read_only=True, default='')
    user_id = serializers.IntegerField(read_only=True)
    deck_id = serializers.IntegerField(read_only=True)
    deck_title = serializers.CharField(source='deck.title', read_only=True)
    source_session_id = serializers.IntegerField(read_only=True)
    question_types = serializers.JSONField(source='enabled_question_types', read_only=True)
    questions = TestQuestionDraftSerializer(many=True, read_only=True)
    question_count_limited = serializers.SerializerMethodField()
    answered_count = serializers.SerializerMethodField()

    def get_question_count_limited(self, instance):
        return instance.requested_question_count > instance.actual_question_count

    def get_answered_count(self, instance):
        count = 0
        for question in instance.questions.all():
            try:
                response = question.response
            except TestResponse.DoesNotExist:
                continue
            if (
                response.submitted_text.strip()
                or response.selected_choice_id
                or response.selected_boolean is not None
            ):
                count += 1
        return count

    class Meta:
        model = TestSession
        fields = [
            'id', 'user_id', 'deck_id', 'deck_title', 'exam_id', 'exam_title', 'source_session_id', 'status',
            'scope', 'direction', 'question_types', 'requested_question_count',
            'actual_question_count', 'question_count_limited', 'option_count',
            'distractor_difficulty', 'shuffle_questions', 'shuffle_choices',
            'answered_count', 'started_at', 'updated_at', 'submitted_at', 'questions',
        ]
        read_only_fields = fields


class TestResponseInputSerializer(serializers.Serializer):
    submitted_text = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False)
    selected_choice_id = serializers.CharField(required=False, allow_blank=True)
    selected_boolean = serializers.BooleanField(required=False, allow_null=True)


class TestResultQuestionSerializer(serializers.ModelSerializer):
    response = serializers.SerializerMethodField()

    def get_response(self, instance):
        try:
            response = instance.response
        except TestResponse.DoesNotExist:
            return None
        return {
            'submitted_text': response.submitted_text,
            'selected_choice_id': response.selected_choice_id,
            'selected_boolean': response.selected_boolean,
            'is_correct': response.is_correct,
            'awarded_points': response.awarded_points,
        }

    class Meta:
        model = TestQuestion
        fields = [
            'id', 'position', 'question_type', 'exam_question_type', 'direction', 'prompt_snapshot',
            'presented_answer_snapshot', 'choices', 'correct_answer_snapshot',
            'correct_choice_id', 'expected_boolean', 'points', 'response', 'explanation_snapshot', 'prompt_reading_snapshot',
        ]
        read_only_fields = fields


class TestResultSerializer(serializers.ModelSerializer):
    exam_title = serializers.CharField(source='exam.title', read_only=True, default='')
    deck_id = serializers.IntegerField(read_only=True)
    deck_title = serializers.CharField(source='deck.title', read_only=True)
    source_session_id = serializers.IntegerField(read_only=True)
    questions = TestResultQuestionSerializer(many=True, read_only=True)
    by_type = serializers.SerializerMethodField()

    def get_by_type(self, instance):
        result = {}
        for question in instance.questions.all():
            row = result.setdefault(question.exam_question_type or question.question_type, {'total': 0, 'correct': 0, 'incorrect': 0, 'unanswered': 0})
            row['total'] += 1
            try:
                response = question.response
            except TestResponse.DoesNotExist:
                response = None
            if response is None or response.is_correct is None:
                row['unanswered'] += 1
            elif response.is_correct:
                row['correct'] += 1
            else:
                row['incorrect'] += 1
        return result

    class Meta:
        model = TestSession
        fields = [
            'id', 'deck_id', 'deck_title', 'exam_id', 'exam_title', 'source_session_id', 'status', 'score',
            'actual_question_count', 'correct_count', 'incorrect_count',
            'unanswered_count', 'by_type', 'submitted_at', 'questions',
        ]
        read_only_fields = fields
