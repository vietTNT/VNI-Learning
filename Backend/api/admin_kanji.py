"""Staff-only editorial endpoints. Every mutation uses a revision precondition."""
from collections import Counter
import hashlib
import json
import uuid
from django.utils import timezone

from django.core.cache import cache
from django.db import transaction
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import APIException
from rest_framework.response import Response
from rest_framework.views import APIView

from api.admin_console import AdminPagination, IsAdminConsoleStaff
from api.models import Card, Deck, KanjiDistractorReview, ReadingDistractorAssignment, HiraganaKanjiDistractorCandidate
from api.services import distractor_pool_audit as audit
from api.services.kanji_review import PIPELINES, content_version, event, publish, validate_candidates, manual_errors, approved_manual_values, reuse_saved_pool
from api.services.lexicon import active_jmdict_snapshot, contains_kanji, normalize_reading
from api.services import reading_distractors as kh, hiragana_kanji_distractors as hk
from api.services.vnext_execution import resolve_required_version
from api.services.admin_review_cache import EPOCH_KEY, LIST_CACHE_SECONDS, invalidate_review_lists


class Conflict(APIException):
    status_code = 409
    default_detail = 'Dữ liệu đã thay đổi. Tải lại trước khi tiếp tục.'


class Mutation(serializers.Serializer):
    action = serializers.ChoiceField(choices=['save', 'approve', 'ai'])
    revision = serializers.IntegerField(min_value=0)
    content_version = serializers.CharField(max_length=64)
    candidates = serializers.ListField(child=serializers.CharField(max_length=300, allow_blank=True), max_length=20, required=False)


class BulkItem(serializers.Serializer):
    card_id = serializers.IntegerField(min_value=1)
    pipeline = serializers.ChoiceField(choices=PIPELINES)
    revision = serializers.IntegerField(min_value=0)
    content_version = serializers.CharField(max_length=64)
    candidates = serializers.ListField(
        child=serializers.CharField(max_length=300, allow_blank=True),
        min_length=3,
        max_length=3,
    )


class BulkMutation(serializers.Serializer):
    deck_id = serializers.IntegerField(min_value=1)
    items = BulkItem(many=True, min_length=1, max_length=100)

    def validate_items(self, items):
        keys = [(item['card_id'], item['pipeline']) for item in items]
        if len(keys) != len(set(keys)):
            raise serializers.ValidationError('Mỗi từ và chiều học chỉ được gửi một lần.')
        return items


class AIBulkItem(serializers.Serializer):
    card_id = serializers.IntegerField(min_value=1)
    pipeline = serializers.ChoiceField(choices=PIPELINES)
    revision = serializers.IntegerField(min_value=0)
    content_version = serializers.CharField(max_length=64)


class AIBulkMutation(BulkMutation):
    items = AIBulkItem(many=True, min_length=1, max_length=100)


def queue_ai(card, review, actor):
    """Caller holds the Card lock; an active request is never duplicated."""
    if review.ai_status in ('queued', 'running'):
        raise Conflict('AI đang xử lý từ này. Hãy đợi kết quả rồi thử lại.')
    if not kh.is_japanese_deck(card.deck) or not contains_kanji(card.front_content):
        raise serializers.ValidationError({'detail': 'Chỉ hỗ trợ thẻ từ vựng tiếng Nhật có Kanji.'})
    review.ai_request_id = uuid.uuid4()
    review.ai_status = 'queued'
    review.ai_candidates = []
    review.ai_error = ''
    review.ai_provider = ''
    review.ai_model = ''
    review.ai_started_at = None
    review.revision += 1
    review.save()
    # Keep the manual draft fingerprint intact. The request has its own snapshot.
    event(review, actor, 'ai_queued', snapshot_extra={
        'ai_content_version': content_version(card, review.pipeline),
    })


def review_data(review):
    if not review:
        return dict(revision=0, candidates=[], status='draft', ai_status='', ai_candidates=[])
    return {key: getattr(review, key) for key in (
        'revision', 'candidates', 'content_version', 'validation', 'status', 'source',
        'created_by_id', 'reviewed_by_id', 'approved_at', 'approved_candidates',
        'ai_status', 'ai_candidates', 'ai_provider', 'ai_model', 'ai_error', 'ai_request_id')}


def issue(card, pipeline, snapshot, *, recheck=False, assess_database=False):
    reverse = pipeline == PIPELINES[1]
    prepared = getattr(card, 'hiragana_kanji_distractor_set' if reverse else 'reading_distractor_set', None)
    pool_rows = [] if prepared is None else getattr(prepared, '_audit_accepted_candidates' if reverse else '_audit_accepted_assignments')
    current = [row.display_text if reverse else row.distractor_reading for row in pool_rows]
    review = next((r for r in card.distractor_reviews.all() if r.pipeline == pipeline), None)
    signature = [assess_database, card.pk, pipeline, content_version(card, pipeline, snapshot=snapshot), getattr(prepared, 'updated_at', None),
                 [(r.pk, r.updated_at) for r in pool_rows], getattr(review, 'revision', 0),
                 getattr(review, 'ai_status', ''), card.deck.title]
    key = 'kanji-issue:' + hashlib.sha256(json.dumps(signature, default=str).encode()).hexdigest()
    cached = None if recheck else cache.get(key)
    if cached is not None:
        return cached
    violations = (audit._reverse_violations if reverse else audit._reading_violations)(card, prepared, snapshot)
    if reverse:
        count = audit.distinct_candidate_lexeme_count(pool_rows)
    else:
        seen = set(normalize_reading(v) for v in (getattr(prepared, 'valid_readings', []) or []))
        count = 0
        for row in pool_rows:
            normalized, _, _ = kh.validate_reading_distractor_diagnostic(row.distractor_reading, correct_reading=card.front_reading, seen=seen)
            if normalized:
                count += 1
                seen.add(normalized)
    if any(reason in violations for reason in ('version_mismatch', 'ambiguous_target', 'stale_jmdict_evidence', 'source_reading_not_in_jmdict')):
        count = 0
    if getattr(prepared, 'last_error', ''):
        violations = sorted(set(violations + [prepared.last_error]))
    if violations and count >= 3:
        # A structurally full pool with invalid evidence is not a usable triple.
        count = 0
    state = 'resolved' if not violations else 'unprocessed'
    if review and review.status == 'draft' and review.candidates:
        state = 'pending_review'
    approved = approved_manual_values(card, pipeline)
    if approved:
        current, count, violations = approved, 3, []
        if state != 'pending_review':
            state = 'resolved'
    availability = 'saved' if not violations else 'missing'
    if assess_database and violations and not approved:
        # Use the lesson's deterministic builder without changing pools or usage.
        version = resolve_required_version(card, pipeline)
        options = dict(dry_run=True, force=True, allow_ai=False)
        if reverse:
            ranker, validation = version.split(':')
            available = hk.precompute_card(card, ranker_version=ranker,
                                           validation_version=validation, **options)
        else:
            available = kh.precompute_card(card, validation_version=version, **options)
        runtime_can_rebuild = reverse or kh.resolve_card_reading_target(
            card, snapshot=snapshot, validation_version=version,
        ).ambiguity_mode != kh.PRONUNCIATION_VARIANT_AMBIGUOUS
        if available.ready and runtime_can_rebuild:
            availability = 'database'
            current, count = list(available.candidate_values[:3]), 3
            violations = []
            if state != 'pending_review':
                state = 'database_ready'
    result = dict(card_id=card.pk, pipeline=pipeline, word=card.front_content,
                reading=card.front_reading, meaning=card.back_content,
                deck_id=card.deck_id, deck=card.deck.title, valid_count=min(count, 3),
                reasons=violations, state=state, current=current, availability=availability,
                revision=review.revision if review else 0,
                candidates=list(review.candidates) if review else [],
                ai_status=review.ai_status if review else '',
                ai_candidates=review.ai_candidates if review else [],
                ai_error=review.ai_error if review else '',
                content_version=content_version(card, pipeline, snapshot=snapshot))
    cache.set(key, result, 60)
    return result


def cards_query():
    return Card.objects.select_related('deck', 'reading_distractor_set', 'hiragana_kanji_distractor_set').prefetch_related(
        'distractor_reviews',
        Prefetch('reading_distractor_set__assignments', queryset=ReadingDistractorAssignment.objects.filter(validation_status='accepted').order_by('position').select_related('evidence_lexicon_reading__entry__snapshot'), to_attr='_audit_accepted_assignments'),
        Prefetch('hiragana_kanji_distractor_set__candidates', queryset=HiraganaKanjiDistractorCandidate.objects.filter(validation_status='accepted').select_related('lexicon_written_form__entry__snapshot'), to_attr='_audit_accepted_candidates'),
    ).order_by('id')


class KanjiIssuesView(APIView):
    permission_classes = [IsAdminConsoleStaff]

    def get(self, request):
        if request.method == 'GET' and request.query_params.get('decks_only') == '1':
            decks = Deck.objects.filter(cards__isnull=False).distinct().order_by('title', 'id').only('id', 'title', 'front_lang')
            return Response({'decks': [dict(id=deck.pk, title=deck.title)
                                       for deck in decks if kh.is_japanese_deck(deck)]})
        if not request.query_params.get('deck') and (
            request.method == 'POST' or request.query_params.get('assess_database') == '1'
        ):
            raise serializers.ValidationError({'detail': 'Chọn bộ thẻ trước khi kiểm tra đáp án.'})
        query = cards_query()
        search = request.query_params.get('search', '')[:200]
        if search:
            query = query.filter(Q(front_content__icontains=search) | Q(front_reading__icontains=search) | Q(back_content__icontains=search))
        deck = request.query_params.get('deck')
        if deck:
            if not deck.isdigit():
                raise serializers.ValidationError({'deck': 'ID bộ thẻ không hợp lệ.'})
            get_object_or_404(Deck, pk=deck)
            query = query.filter(deck_id=deck)
        pipeline = request.query_params.get('pipeline')
        assess_database = request.query_params.get('assess_database') == '1'
        if pipeline and pipeline not in PIPELINES:
            raise serializers.ValidationError({'pipeline': 'Chiều câu hỏi không hợp lệ.'})
        reused = 0
        if request.method == 'POST':
            for card in query.iterator(chunk_size=500):
                if kh.is_japanese_deck(card.deck) and contains_kanji(card.front_content):
                    for direction in ([pipeline] if pipeline else PIPELINES):
                        pool = getattr(card, 'reading_distractor_set' if direction == PIPELINES[0]
                                       else 'hiragana_kanji_distractor_set', None)
                        if pool is not None:
                            reused += reuse_saved_pool(card.pk, direction)
            if reused:
                invalidate_review_lists()
        snapshot = active_jmdict_snapshot()
        recheck = request.method == 'POST' or request.query_params.get('recheck') == '1'
        signature = [assess_database, search, deck, pipeline, cache.get(EPOCH_KEY, ''), getattr(snapshot, 'pk', None), getattr(snapshot, 'source_version', '')]
        key = 'admin-kanji-list:' + hashlib.sha256(json.dumps(signature).encode()).hexdigest()
        cached = None if recheck else cache.get(key)
        if cached is None:
            rows = []
            # Cache the audited rows before pagination: changing pages or status
            # filters must not re-read and re-audit the entire vocabulary library.
            for card in query.iterator(chunk_size=500):
                if kh.is_japanese_deck(card.deck) and contains_kanji(card.front_content):
                    rows.extend(issue(card, p, snapshot, recheck=recheck, assess_database=assess_database) for p in ([pipeline] if pipeline else PIPELINES))
            cached = {'rows': rows, 'checked_at': timezone.now().isoformat(),
                      'decks': list(Deck.objects.filter(cards__isnull=False).distinct().order_by('title', 'id').values('id', 'title'))}
            cache.set(key, cached, LIST_CACHE_SECONDS)
        rows = cached['rows']
        stats = dict(Counter(row['state'] for row in rows))
        reason_options = sorted({reason for row in rows for reason in row['reasons']})
        state, reason = request.query_params.get('state'), request.query_params.get('reason')
        rows = [row for row in rows if (row['state'] not in ('resolved', 'database_ready') if not state else row['state'] == state)
                and (not reason or reason in row['reasons'])]
        if request.query_params.get('all') == '1':
            response = Response(dict(count=len(rows), next=None, previous=None, results=rows))
        else:
            pager = AdminPagination()
            page = pager.paginate_queryset(rows, request)
            response = pager.get_paginated_response(page)
        response.data.update(statistics=stats, reason_options=reason_options, decks=cached['decks'], checked_at=cached['checked_at'], reused_count=reused)
        return response

    def post(self, request):
        """Recheck and reuse saved answers only after fresh validation; no AI."""
        return self.get(request)


class KanjiDetailView(APIView):
    permission_classes = [IsAdminConsoleStaff]

    def get(self, request, card_id, pipeline):
        if pipeline not in PIPELINES:
            raise serializers.ValidationError({'pipeline': 'Chiều câu hỏi không hợp lệ.'})
        card = get_object_or_404(cards_query(), pk=card_id)
        review = KanjiDistractorReview.objects.filter(card=card, pipeline=pipeline).first()
        result = issue(card, pipeline, active_jmdict_snapshot(), recheck=True, assess_database=True)
        validation, _, _ = validate_candidates(card, pipeline, review.candidates if review else [])
        result.update(content_version=content_version(card, pipeline), review=review_data(review), validation=validation)
        history = [] if not review else list(review.events.select_related('actor').order_by('-id')[:100])
        result['history'] = [dict(id=e.pk, action=e.action, revision=e.revision, actor=e.actor_id,
                                  actor_name=e.actor.username if e.actor else 'Hệ thống',
                                  snapshot=e.snapshot, created_at=e.created_at) for e in history]
        return Response(result)

    @transaction.atomic
    def post(self, request, card_id, pipeline):
        if pipeline not in PIPELINES:
            raise serializers.ValidationError({'pipeline': 'Chiều câu hỏi không hợp lệ.'})
        data = Mutation(data=request.data)
        data.is_valid(raise_exception=True)
        values = data.validated_data
        card = get_object_or_404(Card.objects.select_for_update().select_related('deck'), pk=card_id)
        review, _ = KanjiDistractorReview.objects.get_or_create(card=card, pipeline=pipeline, defaults={'created_by': request.user})
        action = values['action']
        if review.revision != values['revision']:
            raise Conflict()
        current_version = content_version(card, pipeline)
        if values['content_version'] != current_version:
            raise Conflict('Từ gốc hoặc từ điển đã thay đổi. Tải lại và kiểm tra bản nháp.')
        if action == 'ai':
            queue_ai(card, review, request.user)
            transaction.on_commit(invalidate_review_lists)
            return Response(review_data(review), status=202)
        if action == 'save':
            if 'candidates' not in values:
                raise serializers.ValidationError({'candidates': 'Cần cung cấp danh sách đáp án.'})
            review.candidates = values['candidates']
            review.content_version = current_version
            review.status = 'draft'
            review.source = 'manual'
            review.ai_status = ''
            review.ai_error = ''
            review.validation, _, _ = validate_candidates(card, pipeline, review.candidates)
        elif review.content_version != current_version:
            raise Conflict('Bản nháp đã lỗi thời. Lưu lại và kiểm tra trước khi duyệt.')
        if action == 'approve':
            review.validation, specs, target = validate_candidates(card, pipeline, review.candidates)
            blocking = manual_errors(card, pipeline, review.candidates, review.validation['accepted_answers'])
            if blocking:
                review.validation['errors'] = blocking
                return Response({'detail': 'Bộ đáp án chưa hợp lệ.', 'validation': review.validation}, status=400)
            if review.validation['valid']:
                publish(card, review, specs, target)
            if content_version(card, pipeline) != current_version:
                raise Conflict('Từ điển hoặc quy tắc đã thay đổi trong khi duyệt. Vui lòng kiểm tra lại.')
            if review.validation['valid'] and pipeline == PIPELINES[0] and len(kh.get_prepared_reading_choices(
                card, increment_usage=False, validation_version=resolve_required_version(card, pipeline)
            )) != 3:
                raise serializers.ValidationError({'detail': 'Bộ đáp án không vượt qua kiểm tra của bài học.'})
            review.approved_candidates = list(review.candidates)
            review.approved_version = current_version
            review.approved_at = timezone.now()
            review.reviewed_by = request.user
            review.status = 'approved'
        review.revision += 1
        review.save()
        event(review, request.user, action)
        transaction.on_commit(invalidate_review_lists)
        return Response(review_data(review))


class KanjiBulkAIView(APIView):
    permission_classes = [IsAdminConsoleStaff]

    def get(self, request):
        deck = request.query_params.get('deck', '')
        pipeline = request.query_params.get('pipeline', '')
        if not deck.isdigit() or pipeline not in PIPELINES:
            raise serializers.ValidationError({'detail': 'Chọn bộ thẻ và chiều câu hỏi.'})
        reviews = KanjiDistractorReview.objects.filter(card__deck_id=int(deck), pipeline=pipeline)
        return Response({'results': [dict(card_id=r.card_id, **review_data(r)) for r in reviews]})

    @transaction.atomic
    def post(self, request):
        payload = AIBulkMutation(data=request.data)
        payload.is_valid(raise_exception=True)
        items = payload.validated_data['items']
        cards = {card.pk: card for card in Card.objects.select_for_update().select_related('deck')
                 .filter(pk__in=[item['card_id'] for item in items]).order_by('pk')}
        if len(cards) != len({item['card_id'] for item in items}) or any(
            card.deck_id != payload.validated_data['deck_id'] for card in cards.values()
        ):
            raise serializers.ValidationError({'detail': 'Có từ không thuộc bộ thẻ đã chọn.'})
        for item in items:
            card = cards[item['card_id']]
            review, _ = KanjiDistractorReview.objects.get_or_create(
                card=card, pipeline=item['pipeline'], defaults={'created_by': request.user})
            if review.revision != item['revision'] or content_version(card, item['pipeline']) != item['content_version']:
                raise Conflict()
            queue_ai(card, review, request.user)
        transaction.on_commit(invalidate_review_lists)
        return Response({'queued': len(items)}, status=202)


class KanjiBulkApplyView(APIView):
    """Validate and publish a page of manually entered distractors atomically."""

    permission_classes = [IsAdminConsoleStaff]

    @transaction.atomic
    def post(self, request):
        payload = BulkMutation(data=request.data)
        payload.is_valid(raise_exception=True)
        deck_id = payload.validated_data['deck_id']
        items = payload.validated_data['items']
        get_object_or_404(Deck, pk=deck_id)
        card_ids = [item['card_id'] for item in items]
        cards = {
            card.pk: card
            for card in Card.objects.select_for_update().select_related('deck').filter(pk__in=card_ids)
        }
        if len(cards) != len(set(card_ids)) or any(card.deck_id != deck_id for card in cards.values()):
            raise serializers.ValidationError({'detail': 'Có từ không thuộc bộ thẻ đã chọn.'})
        reviews = {
            (review.card_id, review.pipeline): review
            for review in KanjiDistractorReview.objects.select_for_update().filter(card_id__in=card_ids)
        }
        prepared = []
        invalid = []
        for item in items:
            card = cards[item['card_id']]
            key = (card.pk, item['pipeline'])
            review = reviews.get(key)
            if (review.revision if review else 0) != item['revision']:
                raise Conflict('Một bản nháp đã thay đổi. Tải lại bộ thẻ trước khi áp dụng.')
            current_version = content_version(card, item['pipeline'])
            if item['content_version'] != current_version:
                raise Conflict('Một từ hoặc dữ liệu từ điển đã thay đổi. Tải lại bộ thẻ trước khi áp dụng.')
            validation, specs, target = validate_candidates(card, item['pipeline'], item['candidates'])
            blocking = manual_errors(card, item['pipeline'], item['candidates'], validation['accepted_answers'])
            if blocking:
                validation['errors'] = blocking
                invalid.append({
                    'card_id': card.pk,
                    'pipeline': item['pipeline'],
                    'validation': validation,
                })
            prepared.append((item, card, review, current_version, validation, specs, target))
        if invalid:
            raise serializers.ValidationError({
                'detail': 'Một số bộ đáp án chưa thể áp dụng.',
                'items': invalid,
            })
        applied = []
        for item, card, review, current_version, validation, specs, target in prepared:
            if review is None:
                review = KanjiDistractorReview(
                    card=card, pipeline=item['pipeline'], created_by=request.user,
                )
            review.candidates = item['candidates']
            review.content_version = current_version
            review.validation = validation
            review.source = 'manual'
            review.status = 'draft'
            review.ai_status = ''
            review.ai_error = ''
            if validation['valid']:
                publish(card, review, specs, target)
            if content_version(card, item['pipeline']) != current_version:
                raise Conflict('Từ điển hoặc quy tắc đã thay đổi trong khi áp dụng.')
            if validation['valid'] and item['pipeline'] == PIPELINES[0] and len(kh.get_prepared_reading_choices(
                card, increment_usage=False,
                validation_version=resolve_required_version(card, item['pipeline']),
            )) != 3:
                raise serializers.ValidationError({
                    'detail': f'Bộ đáp án cho từ {card.front_content} không vượt qua kiểm tra của bài học.'
                })
            review.approved_candidates = list(review.candidates)
            review.approved_version = current_version
            review.approved_at = timezone.now()
            review.reviewed_by = request.user
            review.status = 'approved'
            review.revision += 1
            review.save()
            event(review, request.user, 'approve')
            applied.append({'card_id': card.pk, 'pipeline': item['pipeline'], 'revision': review.revision, 'validation': validation})
        transaction.on_commit(invalidate_review_lists)
        return Response({'applied': len(applied), 'items': applied})
