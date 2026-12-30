from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from rest_framework import permissions, serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from api.models import Book, Deck, SavedExam
from api.serializers import TestSessionSerializer
from api.services.saved_exams import QUESTION_TYPES, build_question_bank, start_exam


def require_creator(user):
    if not (user.is_staff or user.is_superuser):
        raise PermissionDenied('Chỉ admin/staff được tạo và quản lý bài kiểm tra.')


class ExamInput(serializers.Serializer):
    title = serializers.CharField(max_length=150)
    level = serializers.ChoiceField(choices=Book.Level.choices)
    deck_ids = serializers.ListField(child=serializers.IntegerField(min_value=1), min_length=1, max_length=100)
    question_count = serializers.IntegerField(min_value=1)
    question_types = serializers.ListField(child=serializers.ChoiceField(choices=QUESTION_TYPES), min_length=1, max_length=6)
    is_public = serializers.BooleanField(default=False)

    def validate(self, attrs):
        attrs['deck_ids'] = list(dict.fromkeys(attrs['deck_ids']))
        attrs['question_types'] = list(dict.fromkeys(attrs['question_types']))
        if attrs['question_count'] < len(attrs['question_types']):
            raise serializers.ValidationError({'detail': 'Số câu phải ít nhất bằng số loại câu hỏi đã chọn.'})
        return attrs


class ExamSummary(serializers.ModelSerializer):
    class Meta:
        model = SavedExam
        fields = ['id', 'title', 'level', 'question_count', 'question_types', 'is_public', 'created_at']


class ExamPagination(PageNumberPagination):
    page_size = 20


class ExamSourceDeckSerializer(serializers.ModelSerializer):
    card_count = serializers.IntegerField(read_only=True)
    author_name = serializers.CharField(source='user.get_display_name', read_only=True)

    class Meta:
        model = Deck
        fields = ['id', 'title', 'level', 'card_count', 'author_name']


class ExamSourceDeckPagination(PageNumberPagination):
    page_size = 100


class ExamSourceDecksView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        require_creator(request.user)
        decks = Deck.objects.select_related('user').annotate(
            card_count=Count('cards')
        ).order_by('-created_at', '-pk')
        paginator = ExamSourceDeckPagination()
        page = paginator.paginate_queryset(decks, request)
        return paginator.get_paginated_response(ExamSourceDeckSerializer(page, many=True).data)


class ExamListView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        exams = SavedExam.objects.filter(is_public=True) if request.query_params.get('scope') == 'public' else SavedExam.objects.filter(owner=request.user)
        if request.query_params.get('level'):
            exams = exams.filter(level=request.query_params['level'])
        if request.query_params.get('search'):
            exams = exams.filter(title__icontains=request.query_params['search'][:150])
        paginator = ExamPagination()
        page = paginator.paginate_queryset(exams.order_by('-created_at', '-pk'), request)
        return paginator.get_paginated_response(ExamSummary(page, many=True).data)

    @transaction.atomic
    def post(self, request):
        require_creator(request.user)
        serializer = ExamInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        deck_ids = data.pop('deck_ids')
        decks = list(Deck.objects.filter(pk__in=deck_ids))
        if len(decks) != len(deck_ids):
            raise serializers.ValidationError({'detail': 'Một số bộ thẻ đã chọn không còn tồn tại. Hãy tải lại danh sách.'})
        bank = build_question_bank(decks, data['question_types'], data['question_count'])
        exam = SavedExam.objects.create(owner=request.user, question_bank=bank, **data)
        exam.source_decks.set(decks)
        return Response(ExamSummary(exam).data, status=201)


class ExamDetailView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def delete(self, request, pk):
        require_creator(request.user)
        exam = get_object_or_404(SavedExam, owner=request.user, pk=pk)
        exam.delete()
        return Response(status=204)

    def get(self, request, pk):
        exam = get_object_or_404(SavedExam.objects.filter(Q(owner=request.user) | Q(is_public=True)), pk=pk)
        data = dict(ExamSummary(exam).data)
        draft = exam.attempts.filter(user=request.user, status='draft').order_by('-id').first()
        data['draft_id'] = draft.pk if draft else None
        data['can_manage'] = exam.owner_id == request.user.pk and (request.user.is_staff or request.user.is_superuser)
        return Response(data)

    def patch(self, request, pk):
        require_creator(request.user)
        exam = get_object_or_404(SavedExam, owner=request.user, pk=pk)
        class VisibilityInput(serializers.Serializer):
            is_public = serializers.BooleanField()
        serializer = VisibilityInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        exam.is_public = serializer.validated_data['is_public']
        exam.save(update_fields=['is_public'])
        return Response(ExamSummary(exam).data)


class ExamStartView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        exam = get_object_or_404(SavedExam.objects.filter(Q(owner=request.user) | Q(is_public=True)), pk=pk)
        session = start_exam(exam, request.user)
        return Response(TestSessionSerializer(session).data, status=201)
