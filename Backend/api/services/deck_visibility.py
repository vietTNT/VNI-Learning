from django.db.models import Q

from api.models import BookDeck


def public_deck_filter(prefix=''):
    """Attached decks inherit publication from books, not their standalone flag."""
    attached = BookDeck.objects.values('deck_id')
    published = BookDeck.objects.filter(book__is_public=True).values('deck_id')
    return Q(**{f'{prefix}pk__in': published}) | (
        Q(**{f'{prefix}is_public': True})
        & ~Q(**{f'{prefix}pk__in': attached})
    )


def readable_deck_filter(user, prefix=''):
    return Q(**{f'{prefix}user': user}) | public_deck_filter(prefix)
