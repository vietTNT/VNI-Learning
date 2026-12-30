from __future__ import annotations

from collections.abc import Iterable
import re
import unicodedata

from django.conf import settings
from django.db.models import Exists, OuterRef, QuerySet, Value

from api.models import Book, BookDeck, Deck, User
from api.services.accounts import normalize_identity_email


LEGACY_N2_BOOK_NAME = 'Sách Từ Vựng N2'
LEGACY_N2_BOOK_COVER_KEY = 'sakura_night_n2'


def _legacy_n2_books_for_owner(owner: User) -> QuerySet[Book]:
    if not settings.N2_BOOK_CREATOR_EMAIL:
        return Book.objects.none()
    return Book.objects.filter(
        owner=owner,
        owner__email__iexact=settings.N2_BOOK_CREATOR_EMAIL,
        name=LEGACY_N2_BOOK_NAME,
        level=Book.Level.N2,
        cover_type=Book.CoverType.SYSTEM,
        cover_key=LEGACY_N2_BOOK_COVER_KEY,
    )


def normalize_legacy_book_title(title):
    ascii_title = unicodedata.normalize(
        'NFD',
        str(title or '').replace('đ', 'd').replace('Đ', 'D'),
    )
    ascii_title = ''.join(
        char for char in ascii_title if unicodedata.category(char) != 'Mn'
    )
    return re.sub(
        r'\s+',
        ' ',
        re.sub(r'[^a-z0-9]+', ' ', ascii_title.casefold()),
    ).strip()


def is_legacy_n2_book_owner(user):
    return (
        bool(settings.N2_BOOK_CREATOR_EMAIL)
        and normalize_identity_email(getattr(user, 'email', ''))
        == settings.N2_BOOK_CREATOR_EMAIL
    )


def is_legacy_n2_book_deck(deck, *, owner=None):
    if not is_legacy_n2_book_owner(owner or deck.user):
        return False
    title = normalize_legacy_book_title(deck.title)
    return not (
        title == 'bai 39 chuong 4'
        or title.startswith('bai 39 chuong 4 ')
    )


def annotate_legacy_book_membership(
    queryset: QuerySet[Deck],
    *,
    public_only: bool = False,
) -> QuerySet[Deck]:
    """Annotate decks with persisted N2 book state without extra queries."""
    if not settings.N2_BOOK_CREATOR_EMAIL:
        return queryset.annotate(
            persisted_n2_book_member=Value(False),
            owner_has_persisted_n2_book=Value(False),
        )
    membership_filters = {
        'book__owner_id': OuterRef('user_id'),
        'book__owner__email__iexact': settings.N2_BOOK_CREATOR_EMAIL,
        'book__name': LEGACY_N2_BOOK_NAME,
        'book__level': Book.Level.N2,
        'book__cover_type': Book.CoverType.SYSTEM,
        'book__cover_key': LEGACY_N2_BOOK_COVER_KEY,
    }
    if public_only:
        membership_filters['book__is_public'] = True
    memberships = BookDeck.objects.filter(
        deck_id=OuterRef('pk'),
        **membership_filters,
    )
    owner_books = Book.objects.filter(
        owner_id=OuterRef('user_id'),
        owner__email__iexact=settings.N2_BOOK_CREATOR_EMAIL,
        name=LEGACY_N2_BOOK_NAME,
        level=Book.Level.N2,
        cover_type=Book.CoverType.SYSTEM,
        cover_key=LEGACY_N2_BOOK_COVER_KEY,
    )
    return queryset.annotate(
        persisted_n2_book_member=Exists(memberships),
        owner_has_persisted_n2_book=Exists(owner_books),
    )


def resolve_legacy_n2_book_decks(
    decks: Iterable[Deck],
    *,
    owner: User,
) -> list[Deck]:
    """Resolve persisted members first and use title fallback only pre-migration."""
    deck_list = list(decks)
    owner_books = _legacy_n2_books_for_owner(owner)
    if owner_books.exists():
        persisted_ids = set(
            BookDeck.objects.filter(book__in=owner_books)
            .values_list('deck_id', flat=True)
        )
        return [deck for deck in deck_list if deck.id in persisted_ids]
    return [
        deck
        for deck in deck_list
        if is_legacy_n2_book_deck(deck, owner=owner)
    ]


def legacy_book_id_for_deck(deck):
    membership = getattr(deck, 'persisted_n2_book_member', None)
    owner_has_book = getattr(deck, 'owner_has_persisted_n2_book', None)
    if membership is None or owner_has_book is None:
        owner_books = _legacy_n2_books_for_owner(deck.user)
        membership = BookDeck.objects.filter(
            deck=deck,
            book__in=owner_books,
        ).exists()
        owner_has_book = owner_books.exists()
    if membership:
        return settings.N2_DUNG_MORI_BOOK_ID
    if owner_has_book:
        return ''
    return (
        settings.N2_DUNG_MORI_BOOK_ID
        if is_legacy_n2_book_deck(deck)
        else ''
    )
