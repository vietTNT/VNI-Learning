import logging

from django.db import DatabaseError, transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from api.admin_console import IsAdminConsoleStaff
from api.admin_examples import example_data
from api.models import Card, Deck
from api.services.admin_console import create_audit
from api.services.admin_review_cache import invalidate_review_lists
from api.services.card_examples import replace_examples
from api.services.deck_example_import import MAX_GROUPS, parse_groups, prepare_examples, merge_examples

logger = logging.getLogger(__name__)


class ImportInput(serializers.Serializer):
    action = serializers.ChoiceField(choices=['preview', 'save'])
    text = serializers.CharField(max_length=500_000, required=False)
    groups = serializers.ListField(child=serializers.DictField(), max_length=MAX_GROUPS, allow_empty=False, required=False)
    supplement = serializers.BooleanField(default=False)


class AdminDeckExampleImportView(APIView):
    permission_classes = [IsAdminConsoleStaff]

    def post(self, request, deck_id):
        deck = get_object_or_404(Deck, pk=deck_id)
        serializer = ImportInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if data['action'] == 'save':
            return self.save(request, deck, data)
        try:
            groups = data.get('groups') or parse_groups(data.get('text'))
        except ValueError as exc:
            raise serializers.ValidationError({'detail': str(exc)}) from exc
        cards = list(Card.objects.filter(deck=deck).select_related('deck').prefetch_related('examples').order_by('id'))
        by_id = {card.id: card for card in cards}
        by_word = {}
        for card in cards:
            by_word.setdefault(card.front_content.strip(), []).append(card)
        results, used = [], set()
        for index, group in enumerate(groups):
            word = str(group.get('word', '')).strip()[:2000]
            errors = [str(error)[:500] for error in group.get('errors', [])[:20]] if isinstance(group.get('errors', []), list) else ['Nhóm không hợp lệ.']
            matches = by_word.get(word, [])
            selected_id = group.get('card_id')
            card = by_id.get(selected_id) if type(selected_id) is int else matches[0] if selected_id is None and len(matches) == 1 else None
            if card is None:
                errors.append('Chọn thẻ đích: không tìm thấy từ hoặc có nhiều thẻ cùng từ.')
            elif card.id in used:
                errors.append('Thẻ này được chọn ở nhiều nhóm. Hãy gộp các câu vào một nhóm.')
            else:
                used.add(card.id)
            result = {'index': index, 'word': word, 'card_id': card.id if card else None, 'errors': errors,
                      'examples': group.get('examples', []), 'warnings': [], 'version': None}
            try:
                values, warnings = prepare_examples(group.get('examples'), card.front_content.strip() if card else word)
                result.update(examples=values, warnings=warnings)
                if card:
                    before = example_data(card)
                    merged, counts = merge_examples(before['examples'], values, data['supplement'])
                    result.update(version=before['version'], existing_count=len(before['examples']), total_count=len(merged), **counts)
            except ValueError as exc:
                result['errors'].append(str(exc))
            results.append(result)
        return Response({'deck': {'id': deck.id, 'title': deck.title}, 'groups': results,
                         'cards': [{'id': card.id, 'word': card.front_content, 'reading': card.front_reading, 'meaning': card.back_content} for card in cards]})

    def save(self, request, deck, data):
        groups = data.get('groups')
        if not groups:
            raise serializers.ValidationError({'detail': 'Chọn ít nhất một nhóm để lưu.'})
        ids = [group.get('card_id') for group in groups]
        if any(type(card_id) is not int for card_id in ids) or len(ids) != len(set(ids)):
            raise serializers.ValidationError({'detail': 'Mỗi nhóm cần một thẻ đích riêng, không trùng nhau.'})
        results = []
        for group in groups:
            card_id = group['card_id']
            try:
                with transaction.atomic():
                    card = Card.objects.select_for_update().filter(pk=card_id, deck=deck).first()
                    if card is None:
                        raise ValueError('Thẻ không thuộc bộ thẻ đã chọn hoặc đã bị xóa.')
                    before = example_data(card)
                    if group.get('version') != before['version']:
                        raise ValueError('Thẻ đã thay đổi. Xem trước lại nhóm này trước khi lưu.')
                    values, _ = prepare_examples(group.get('examples'), card.front_content.strip())
                    merged, counts = merge_examples(before['examples'], values, data['supplement'])
                    if counts['added'] or counts['updated']:
                        replace_examples(card, merged)
                        create_audit(request, 'bulk_import_card_examples', card.deck.user, metadata={
                            'card_id': card.pk, 'deck_id': deck.id, 'before': before['examples'], 'after': merged,
                        })
                        transaction.on_commit(invalidate_review_lists)
                    results.append({'card_id': card_id, 'status': 'saved', **counts})
            except ValueError as exc:
                results.append({'card_id': card_id, 'status': 'error', 'error': str(exc)})
            except DatabaseError:
                logger.exception('Bulk example import failed for card %s', card_id)
                results.append({'card_id': card_id, 'status': 'error', 'error': 'Không lưu được nhóm này. Vui lòng thử lại.'})
        return Response({'results': results})
