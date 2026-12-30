from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from .admin_console import AdminPagination, IsAdminConsoleStaff
from .models import UserVisit


class ActivityThrottle(UserRateThrottle):
    rate = '6/min'
    scope = 'user_activity'


class ActivityHeartbeatView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [ActivityThrottle]

    def post(self, request):
        # Lock the account so concurrent tabs cannot create duplicate visits.
        with transaction.atomic():
            user = get_user_model().objects.select_for_update().get(pk=request.user.pk)
            now = timezone.now()
            if user.last_active_at and now - user.last_active_at < timedelta(seconds=45):
                return Response(status=204)
            visit = UserVisit.objects.filter(user=user).first()
            if visit is None or now - visit.last_active_at >= timedelta(minutes=30):
                UserVisit.objects.create(user=user, started_at=now, last_active_at=now)
            else:
                visit.last_active_at = now
                visit.save(update_fields=['last_active_at'])
            user.last_active_at = now
            user.save(update_fields=['last_active_at'])
        return Response(status=204)


class UserVisitsView(APIView):
    permission_classes = [IsAdminConsoleStaff]

    def get(self, request, pk):
        user = get_object_or_404(get_user_model(), pk=pk)
        paginator = AdminPagination()
        rows = paginator.paginate_queryset(UserVisit.objects.filter(user=user), request)
        return paginator.get_paginated_response([
            {'id': row.pk, 'started_at': row.started_at, 'last_active_at': row.last_active_at}
            for row in rows
        ])
