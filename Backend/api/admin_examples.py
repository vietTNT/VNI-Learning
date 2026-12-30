"""Staff editing of optional card examples, with optimistic concurrency."""
import hashlib
import json

from django.db import transaction
from django.db.models import Q, Exists, OuterRef
from django.db.models.functions import Trim
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from api.admin_console import AdminPagination, IsAdminConsoleStaff
from api.admin_kanji import Conflict
from api.models import Card, CardExample, Deck
from api.services.admin_console import create_audit
from api.services.admin_review_cache import invalidate_review_lists
from api.services.card_examples import read_examples, examples_from_payload, replace_examples


def example_data(card):
    fields = {key: getattr(card, key) for key in (
        'id', 'front_content', 'front_reading', 'back_content', 'example_sentence', 'example_translation',
    )}
    fields['examples'] = read_examples(card)
    fields['version'] = hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()
    return {**fields, 'deck_id': card.deck_id, 'deck': card.deck.title}


class AdminExampleListView(APIView):
    permission_classes = [IsAdminConsoleStaff]

    def get(self, request):
        query = Card.objects.select_related('deck').prefetch_related('examples').annotate(
            sentence=Trim('example_sentence'),
            has_examples=Exists(CardExample.objects.filter(card_id=OuterRef('pk'))),
        ).order_by('id')
        search = request.query_params.get('search', '').strip()[:200]
        if search:
            query = query.filter(Q(front_content__icontains=search) | Q(front_reading__icontains=search) | Q(back_content__icontains=search))
        deck = request.query_params.get('deck', '')
        if deck:
            if not deck.isdigit():
                raise serializers.ValidationError({'detail': 'Bộ thẻ không hợp lệ.'})
            query = query.filter(deck_id=deck)
        status = request.query_params.get('status', '')
        if status not in ('', 'missing', 'present'):
            raise serializers.ValidationError({'detail': 'Bộ lọc câu ví dụ không hợp lệ.'})
        if status == 'missing':
            query = query.filter(sentence='', has_examples=False)
        elif status == 'present':
            query = query.exclude(sentence='', has_examples=False)
        pager = AdminPagination()
        rows = pager.paginate_queryset(query, request)
        response = pager.get_paginated_response([example_data(card) for card in rows])
        response.data['decks'] = list(Deck.objects.filter(cards__isnull=False).distinct().order_by('title', 'id').values('id', 'title'))
        return response


class AdminExampleDetailView(APIView):
    permission_classes = [IsAdminConsoleStaff]

    def get(self, request, card_id):
        return Response(example_data(get_object_or_404(Card.objects.select_related('deck'), pk=card_id)))

    @transaction.atomic
    def patch(self, request, card_id):
        # Lock only Card: joined nullable/user relations must not widen the lock.
        card = get_object_or_404(Card.objects.select_for_update(), pk=card_id)
        before = example_data(card)
        if request.data.get('version') != before['version']:
            raise Conflict('Thẻ đã được chỉnh sửa. Hãy tải lại trước khi lưu.')
        try:
            examples = examples_from_payload(request.data, card=card, allow_reading=True, allow_highlight=True)
        except ValueError as exc:
            raise serializers.ValidationError({'detail': str(exc)}) from exc
        replace_examples(card, examples)
        create_audit(request, 'edit_card_example', card.deck.user, metadata={
            'card_id': card.pk, 'deck_id': card.deck_id,
            'before': {'examples': before['examples']},
            'after': {'examples': examples},
        })
        transaction.on_commit(invalidate_review_lists)
        return Response(example_data(card))
