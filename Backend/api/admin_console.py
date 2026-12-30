from datetime import timedelta

from django.contrib.auth import get_user_model
from django.conf import settings
from django.db import transaction
from django.db.models import Avg, Count, F, Max, Sum, Q
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import permissions, serializers, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

from api.models import (
    AdminActionChallenge, AdminAuditLog, Card, CardProgress, Deck, LearnSession,
    AIConfiguration, AIUsageEvent, OneTimeCode, PasswordActionToken, TestSession, UserModeration,
)
from api.ai.runtime_config import (
    configured_provider, load_model_overrides, merge_model_overrides, model_snapshot,
    validate_model_override_patch,
)
from api.services.accounts import send_verification_email
from api.services.admin_console import (
    AdminActionError, bind_admin_action_token, consume_admin_action, create_audit,
    revoke_user_sessions,
)
from api.services.otp import OtpError, request_otp, verify_otp
from api.throttles import OtpThrottle

User = get_user_model()


_AI_PROVIDER_LABELS = {
    'xkiro': 'Xkiro',
    'nvidia': 'NVIDIA',
    'huggingface': 'Hugging Face',
    'ollama': 'Ollama',
}


def _usage_summary(queryset):
    values = queryset.aggregate(
        request_count=Count('id'),
        prompt_tokens=Sum('prompt_tokens'),
        completion_tokens=Sum('completion_tokens'),
        total_tokens=Sum('total_tokens'),
    )
    return {
        'request_count': int(values['request_count'] or 0),
        'prompt_tokens': int(values['prompt_tokens'] or 0),
        'completion_tokens': int(values['completion_tokens'] or 0),
        'total_tokens': int(values['total_tokens'] or 0),
    }


def _ai_route_models(provider_mode, task, rows):
    mode = str(provider_mode or '').strip().lower()
    canonical = {'hf': 'huggingface', 'deepseek': 'xkiro', 'deepseek-v4-pro': 'xkiro'}.get(mode, mode)
    if mode in {'failover', 'multi', 'auto'}:
        provider_names = {
            'text': settings.AI_TEXT_PROVIDER_ORDER,
            'vision': settings.AI_VISION_PROVIDER_ORDER,
            'distractor': settings.AI_DISTRACTOR_PROVIDER_ORDER,
        }.get(task, settings.AI_TEXT_PROVIDER_ORDER)
    elif canonical in {'xkiro', 'nvidia', 'huggingface'}:
        provider_names = [canonical]
    else:
        provider_names = ['ollama']

    tier = getattr(settings, 'OLLAMA_MODEL_TIER', 'fast')
    result = []
    for priority, provider in enumerate(provider_names, start=1):
        provider = {'hf': 'huggingface', 'deepseek': 'xkiro', 'deepseek-v4-pro': 'xkiro'}.get(provider, provider)
        slot = tier if provider == 'ollama' and task == 'text' else task
        row = next((item for item in rows if item['provider'] == provider and item['slot'] == slot), None)
        if not row:
            continue
        result.append({
            'priority': priority,
            'provider': provider,
            'provider_label': _AI_PROVIDER_LABELS.get(provider, provider),
            'model': row['effective_model'],
            'configured': configured_provider(provider),
        })
    return result


def get_ai_admin_snapshot(*, can_edit=False):
    overrides = load_model_overrides()
    rows = model_snapshot(overrides)
    mode = settings.AI_PROVIDER.strip().lower()
    usage = AIUsageEvent.objects.all()
    recent_usage = usage.filter(created_at__gte=timezone.now() - timedelta(days=30))
    grouped_models = usage.values('provider', 'model', 'task').annotate(
        request_count=Count('id'),
        prompt_tokens=Sum('prompt_tokens'),
        completion_tokens=Sum('completion_tokens'),
        total_tokens=Sum('total_tokens'),
        last_used_at=Max('created_at'),
    ).order_by('-total_tokens', 'provider', 'model', 'task')[:100]
    grouped_providers = usage.values('provider').annotate(
        request_count=Count('id'),
        prompt_tokens=Sum('prompt_tokens'),
        completion_tokens=Sum('completion_tokens'),
        total_tokens=Sum('total_tokens'),
    ).order_by('-total_tokens', 'provider')
    config = AIConfiguration.objects.filter(singleton=True).select_related('updated_by').first()
    return {
        'provider_mode': mode,
        'routes': {
            task: _ai_route_models(mode, task, rows)
            for task in ('text', 'vision', 'distractor')
        },
        'models': rows,
        'usage': {
            'all_time': _usage_summary(usage),
            'last_30_days': _usage_summary(recent_usage),
            'by_provider': [
                {
                    **item,
                    'request_count': int(item['request_count'] or 0),
                    'prompt_tokens': int(item['prompt_tokens'] or 0),
                    'completion_tokens': int(item['completion_tokens'] or 0),
                    'total_tokens': int(item['total_tokens'] or 0),
                }
                for item in grouped_providers
            ],
            'by_model': [
                {
                    **item,
                    'request_count': int(item['request_count'] or 0),
                    'prompt_tokens': int(item['prompt_tokens'] or 0),
                    'completion_tokens': int(item['completion_tokens'] or 0),
                    'total_tokens': int(item['total_tokens'] or 0),
                }
                for item in grouped_models
            ],
        },
        'configuration': {
            'updated_at': config.updated_at if config else None,
            'updated_by_email': config.updated_by.email if config and config.updated_by else None,
        },
        'can_edit': bool(can_edit),
    }


class IsAdminConsoleStaff(permissions.BasePermission):
    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_staff)


class AdminPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 100


def auth_methods(user):
    values = []
    if user.has_usable_password(): values.append('password')
    if user.google_linked: values.append('google')
    return values


def account_status(user):
    moderation = getattr(user, 'moderation', None)
    if moderation and moderation.status != UserModeration.Status.ACTIVE:
        return moderation.status
    return 'active' if user.is_active else 'deactivated'


def user_row(user):
    return {
        'id': user.pk, 'email': user.email, 'display_name': user.display_name,
        'avatar_url': user.avatar.url if user.avatar else '',
        'auth_methods': auth_methods(user), 'email_verified': user.email_verified,
        'status': account_status(user), 'is_staff': user.is_staff,
        'is_superuser': user.is_superuser, 'date_joined': user.date_joined,
        'last_active_at': user.last_active_at, 'last_login': user.last_login, 'deck_count': getattr(user, 'deck_count', 0),
        'card_count': getattr(user, 'card_count', 0),
    }


def get_target(pk):
    return User.objects.select_related('moderation').filter(pk=pk).first()


def require_reason(request):
    reason = str(request.data.get('reason_code') or '').strip()
    if not reason:
        return None, Response({'error': 'Lý do là bắt buộc.', 'code': 'reason_required'}, status=400)
    return reason[:64], None


def target_policy(actor, target, *, allow_staff=False):
    if not target:
        return Response({'error': 'Không tìm thấy người dùng.', 'code': 'user_not_found'}, status=404)
    if actor.pk == target.pk:
        return Response({'error': 'Không thể tự thực hiện thao tác này.', 'code': 'self_action_forbidden'}, status=403)
    if target.is_superuser:
        return Response({'error': 'Không được thao tác lên superuser.', 'code': 'protected_superuser'}, status=403)
    if target.is_staff and not (actor.is_superuser and allow_staff):
        return Response({'error': 'Không đủ quyền thao tác tài khoản staff.', 'code': 'staff_target_forbidden'}, status=403)
    return None


def consume_step_up(request, action, target):
    try:
        consume_admin_action(
            request.data.get('action_token'), actor=request.user, action=action, target=target,
        )
    except AdminActionError as exc:
        return Response({'error': exc.message, 'code': exc.code}, status=400)
    return None


class DashboardView(APIView):
    permission_classes = [IsAdminConsoleStaff]

    def get(self, request):
        now = timezone.now()
        users = User.objects.select_related('moderation')
        submitted = TestSession.objects.filter(status='submitted')
        data = {
            'total_users': users.count(),
            'active_users': users.filter(is_active=True).count(),
            'suspended_users': UserModeration.objects.filter(status='suspended').count(),
            'verified_users': users.filter(email_verified=True).count(),
            'password_accounts': users.exclude(password__startswith='!').count(),
            'google_only_accounts': users.filter(password__startswith='!', google_linked=True).count(),
            'password_google_accounts': users.exclude(password__startswith='!').filter(google_linked=True).count(),
            'new_users_7_days': users.filter(date_joined__gte=now - timedelta(days=7)).count(),
            'new_users_30_days': users.filter(date_joined__gte=now - timedelta(days=30)).count(),
            'total_decks': Deck.objects.count(), 'total_cards': Card.objects.count(),
            'completed_learn_sessions': LearnSession.objects.filter(status='completed').count(),
            'submitted_test_sessions': submitted.count(),
            'average_test_score': submitted.aggregate(value=Avg('score'))['value'] or 0,
        }
        data['recent_users'] = [user_row(u) for u in users.order_by('-date_joined')[:5]]
        data['recent_audit'] = AuditLogSerializer(AdminAuditLog.objects.all()[:5], many=True).data
        return Response(data)


class AIConfigurationView(APIView):
    permission_classes = [IsAdminConsoleStaff]

    def get(self, request):
        return Response(get_ai_admin_snapshot(can_edit=request.user.is_superuser))

    def put(self, request):
        if not request.user.is_superuser:
            return Response(
                {'error': 'Chỉ superuser được thay đổi cấu hình AI.', 'code': 'superuser_required'},
                status=403,
            )
        unknown_fields = set(request.data) - {'models', 'reason_code', 'action_token'}
        if unknown_fields:
            return Response(
                {'error': 'Payload cấu hình AI không hợp lệ.', 'code': 'invalid_payload'},
                status=400,
            )
        reason, error = require_reason(request)
        if error:
            return error
        try:
            patch = validate_model_override_patch(request.data.get('models'))
        except ValueError as exc:
            return Response({'error': str(exc), 'code': 'invalid_model_config'}, status=400)
        step_error = consume_step_up(request, 'update_ai_config', request.user)
        if step_error:
            return step_error

        current = load_model_overrides()
        merged = merge_model_overrides(current, patch)
        changed = sorted({
            f'{provider}.{slot}'
            for provider in set(current) | set(merged)
            for slot in set(current.get(provider, {})) | set(merged.get(provider, {}))
            if current.get(provider, {}).get(slot) != merged.get(provider, {}).get(slot)
        })
        AIConfiguration.objects.update_or_create(
            singleton=True,
            defaults={'model_overrides': merged, 'updated_by': request.user},
        )
        create_audit(
            request,
            'update_ai_config',
            request.user,
            reason_code=reason,
            metadata={'changed_models': changed},
        )
        return Response(get_ai_admin_snapshot(can_edit=True))


class UserListView(APIView):
    permission_classes = [IsAdminConsoleStaff]

    def get(self, request):
        qs = User.objects.select_related('moderation').annotate(
            deck_count=Count('decks', distinct=True), card_count=Count('decks__cards', distinct=True),
        )
        # Visual QA and placeholder accounts use reserved/test email domains.  Keep
        # them out of the operational view by default without deleting any data.
        if request.query_params.get('include_virtual') != 'true':
            qs = qs.exclude(
                Q(email__icontains='@example.')
                | Q(email__iendswith='.invalid')
                | Q(email__icontains='@test.')
            )
        search = str(request.query_params.get('search') or '').strip()
        if search:
            query = Q(email__icontains=search) | Q(display_name__icontains=search)
            if search.isdigit(): query |= Q(pk=int(search))
            qs = qs.filter(query)
        state = request.query_params.get('status')
        if state and state not in {'active', 'suspended', 'deactivated'}:
            return Response({'error': 'Trạng thái không hợp lệ.', 'code': 'invalid_status'}, status=400)
        if state == 'active': qs = qs.filter(is_active=True)
        elif state in {'suspended', 'deactivated'}: qs = qs.filter(moderation__status=state)
        verified = request.query_params.get('verified')
        if verified and verified not in {'true', 'false'}:
            return Response({'error': 'Bộ lọc xác minh không hợp lệ.', 'code': 'invalid_verified'}, status=400)
        if verified in {'true', 'false'}: qs = qs.filter(email_verified=verified == 'true')
        role = request.query_params.get('role')
        if role and role not in {'staff', 'superuser'}:
            return Response({'error': 'Vai trò không hợp lệ.', 'code': 'invalid_role'}, status=400)
        if role == 'staff': qs = qs.filter(is_staff=True, is_superuser=False)
        elif role == 'superuser': qs = qs.filter(is_superuser=True)
        auth = request.query_params.get('auth')
        if auth and auth not in {'google_only', 'password'}:
            return Response({'error': 'Phương thức đăng nhập không hợp lệ.', 'code': 'invalid_auth'}, status=400)
        if auth == 'google_only': qs = qs.filter(password__startswith='!', google_linked=True)
        elif auth == 'password': qs = qs.exclude(password__startswith='!')
        for param, lookup in [('joined_after', 'date_joined__date__gte'), ('joined_before', 'date_joined__date__lte')]:
            raw_date = request.query_params.get(param)
            if raw_date:
                parsed = parse_date(raw_date)
                if not parsed:
                    return Response({'error': 'Ngày đăng ký không hợp lệ.', 'code': 'invalid_date'}, status=400)
                qs = qs.filter(**{lookup: parsed})
        ordering = request.query_params.get('ordering', '-last_active_at')
        allowed = {'-last_active_at', 'last_active_at', '-date_joined', 'date_joined', '-last_login', 'last_login', '-deck_count', 'deck_count', '-card_count', 'card_count'}
        if ordering not in allowed:
            return Response({'error': 'Sắp xếp không hợp lệ.', 'code': 'invalid_ordering'}, status=400)
        if ordering == '-last_active_at':
            # PostgreSQL sorts NULL values first for descending order by default;
            # inactive accounts belong after accounts with a real activity time.
            qs = qs.order_by(F('last_active_at').desc(nulls_last=True), '-pk')
        else:
            qs = qs.order_by(ordering, 'pk')
        paginator = AdminPagination()
        page = paginator.paginate_queryset(qs, request)
        return paginator.get_paginated_response([user_row(user) for user in page])


class UserDetailView(APIView):
    permission_classes = [IsAdminConsoleStaff]

    def get(self, request, pk):
        user = User.objects.select_related('moderation').annotate(
            deck_count=Count('decks', distinct=True), card_count=Count('decks__cards', distinct=True),
        ).filter(pk=pk).first()
        if not user: return Response({'error': 'Không tìm thấy người dùng.'}, status=404)
        submitted = TestSession.objects.filter(user=user, status='submitted')
        security = {
            'has_password_auth': user.has_usable_password(), 'has_google_auth': user.google_linked,
            'email_verified': user.email_verified, 'password_changed_at': user.password_changed_at,
            'outstanding_sessions': OutstandingToken.objects.filter(
                user=user, expires_at__gt=timezone.now(), blacklistedtoken__isnull=True,
            ).count(),
        }
        return Response({
            'user': user_row(user),
            'learning': {
                'deck_count': user.deck_count, 'card_count': user.card_count,
                'known_card_count': CardProgress.objects.filter(user=user, status='known').count(),
                'unknown_card_count': CardProgress.objects.filter(user=user, status='unknown').count(),
                'completed_learn_sessions': LearnSession.objects.filter(user=user, status='completed').count(),
                'submitted_tests': submitted.count(),
                'average_test_score': submitted.aggregate(value=Avg('score'))['value'] or 0,
                'public_decks': Deck.objects.filter(user=user, is_public=True).count(),
            },
            'security': security,
            'audit_logs': AuditLogSerializer(AdminAuditLog.objects.filter(target_user=user)[:20], many=True).data,
        })


class ProfileView(APIView):
    permission_classes = [IsAdminConsoleStaff]

    def patch(self, request, pk):
        target = get_target(pk)
        policy = target_policy(request.user, target, allow_staff=request.user.is_superuser)
        if policy: return policy
        name = str(request.data.get('display_name') or '').strip()
        if not name: return Response({'error': 'Tên hiển thị là bắt buộc.'}, status=400)
        target.display_name = name[:100]; target.save(update_fields=['display_name'])
        create_audit(request, 'edit_display_name', target, note=request.data.get('note'))
        return Response(user_row(target))


class SuspendView(APIView):
    permission_classes = [IsAdminConsoleStaff]

    def post(self, request, pk):
        reason, error = require_reason(request)
        if error: return error
        target = get_target(pk)
        policy = target_policy(request.user, target, allow_staff=request.user.is_superuser)
        if policy: return policy
        if target.is_staff:
            step_error = consume_step_up(request, 'suspend_staff', target)
            if step_error: return step_error
        with transaction.atomic():
            target.is_active = False; target.save(update_fields=['is_active'])
            UserModeration.objects.update_or_create(user=target, defaults={
                'status': 'suspended', 'reason_code': reason,
                'internal_note': str(request.data.get('note') or '')[:500],
                'moderated_by': request.user, 'moderated_at': timezone.now(),
            })
            revoke_user_sessions(target)
            create_audit(request, 'suspend', target, reason_code=reason, note=request.data.get('note'))
        return Response({'status': 'suspended'})


class ReactivateView(APIView):
    permission_classes = [IsAdminConsoleStaff]

    def post(self, request, pk):
        reason, error = require_reason(request)
        if error: return error
        target = get_target(pk)
        policy = target_policy(request.user, target, allow_staff=request.user.is_superuser)
        if policy: return policy
        target.is_active = True; target.auth_version += 1
        target.save(update_fields=['is_active', 'auth_version'])
        UserModeration.objects.update_or_create(user=target, defaults={
            'status': 'active', 'reason_code': reason, 'moderated_by': request.user,
            'moderated_at': timezone.now(),
        })
        create_audit(request, 'reactivate', target, reason_code=reason)
        return Response({'status': 'active'})


class RevokeSessionsView(APIView):
    permission_classes = [IsAdminConsoleStaff]

    def post(self, request, pk):
        reason, error = require_reason(request)
        if error: return error
        target = get_target(pk)
        policy = target_policy(request.user, target, allow_staff=request.user.is_superuser)
        if policy: return policy
        if target.is_staff:
            step_error = consume_step_up(request, 'revoke_staff_sessions', target)
            if step_error: return step_error
        revoke_user_sessions(target)
        create_audit(request, 'revoke_sessions', target, reason_code=reason)
        return Response({'message': 'Đã thu hồi toàn bộ phiên đăng nhập.'})


class ResendVerificationView(APIView):
    permission_classes = [IsAdminConsoleStaff]

    def post(self, request, pk):
        reason, error = require_reason(request)
        if error: return error
        target = get_target(pk)
        policy = target_policy(request.user, target, allow_staff=request.user.is_superuser)
        if policy: return policy
        if not target.email_verified:
            try:
                send_verification_email(target)
            except Exception:
                return Response(
                    {'error': 'Không thể gửi email xác minh lúc này.', 'code': 'email_unavailable'},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
        create_audit(request, 'resend_verification', target, reason_code=reason)
        return Response({'message': 'Đã xử lý yêu cầu gửi email xác minh.'})


class TriggerPasswordResetView(APIView):
    permission_classes = [IsAdminConsoleStaff]

    def post(self, request, pk):
        reason, error = require_reason(request)
        if error: return error
        target = get_target(pk)
        policy = target_policy(request.user, target, allow_staff=request.user.is_superuser)
        if policy: return policy
        if target.has_usable_password():
            try:
                request_otp(target, OneTimeCode.Purpose.PASSWORD_RESET, request_ip=request.META.get('REMOTE_ADDR', ''))
            except OtpError as exc:
                return Response({'error': exc.message, 'code': exc.code}, status=400)
            except Exception:
                return Response(
                    {'error': 'Không thể gửi hướng dẫn đặt lại mật khẩu lúc này.', 'code': 'email_unavailable'},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
        create_audit(request, 'trigger_password_reset', target, reason_code=reason)
        return Response({'message': 'Đã xử lý yêu cầu hướng dẫn đặt lại mật khẩu.'})


class StaffRoleView(APIView):
    permission_classes = [IsAdminConsoleStaff]
    grant = True

    def post(self, request, pk):
        if not request.user.is_superuser:
            return Response({'error': 'Chỉ superuser được quản lý staff.', 'code': 'superuser_required'}, status=403)
        reason, error = require_reason(request)
        if error: return error
        target = get_target(pk)
        policy = target_policy(request.user, target, allow_staff=True)
        if policy: return policy
        action = 'grant_staff' if self.grant else 'revoke_staff'
        step_error = consume_step_up(request, action, target)
        if step_error: return step_error
        target.is_staff = self.grant; target.save(update_fields=['is_staff'])
        create_audit(request, action, target, reason_code=reason)
        return Response({'is_staff': target.is_staff})


class RevokeStaffView(StaffRoleView):
    grant = False


class SensitiveActionRequestView(APIView):
    permission_classes = [IsAdminConsoleStaff]
    throttle_classes = [OtpThrottle]
    allowed = {
        'grant_staff', 'revoke_staff', 'suspend_staff', 'revoke_staff_sessions', 'update_ai_config',
    }

    def post(self, request):
        if not request.user.is_superuser:
            return Response({'error': 'Chỉ superuser được xác minh thao tác nhạy cảm.'}, status=403)
        action = request.data.get('action')
        target = request.user if action == 'update_ai_config' else get_target(request.data.get('target_user_id'))
        if action not in self.allowed or not target:
            return Response({'error': 'Thao tác hoặc người dùng không hợp lệ.'}, status=400)
        if action != 'update_ai_config':
            policy = target_policy(request.user, target, allow_staff=True)
            if policy: return policy
        AdminActionChallenge.objects.filter(actor=request.user, used_at__isnull=True).update(used_at=timezone.now())
        try:
            request_otp(request.user, OneTimeCode.Purpose.ADMIN_SENSITIVE_ACTION, request_ip=request.META.get('REMOTE_ADDR', ''))
        except OtpError as exc:
            return Response({'error': exc.message, 'code': exc.code}, status=400)
        except Exception:
            return Response(
                {'error': 'Không thể gửi mã xác minh lúc này.', 'code': 'email_unavailable'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        challenge = AdminActionChallenge.objects.create(
            actor=request.user, action=action, target_user=target,
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        return Response({'challenge_id': str(challenge.pk), 'message': 'Mã xác minh đã được gửi.'})


class SensitiveActionVerifyView(APIView):
    permission_classes = [IsAdminConsoleStaff]
    throttle_classes = [OtpThrottle]

    def post(self, request):
        challenge = AdminActionChallenge.objects.filter(
            pk=request.data.get('challenge_id'), actor=request.user,
            used_at__isnull=True, expires_at__gt=timezone.now(),
        ).first()
        if not challenge: return Response({'error': 'Yêu cầu xác minh không hợp lệ.'}, status=400)
        try:
            raw_token = verify_otp(request.user.email, OneTimeCode.Purpose.ADMIN_SENSITIVE_ACTION, request.data.get('otp'))
            bind_admin_action_token(raw_token, challenge)
        except (OtpError, PasswordActionToken.DoesNotExist) as exc:
            return Response({'error': getattr(exc, 'message', 'Mã xác minh không hợp lệ.')}, status=400)
        challenge.used_at = timezone.now(); challenge.save(update_fields=['used_at'])
        return Response({'action_token': raw_token})


class AuditLogSerializer(serializers.ModelSerializer):
    actor_email = serializers.EmailField(source='actor.email', read_only=True)
    target_email = serializers.EmailField(source='target_user.email', read_only=True)

    class Meta:
        model = AdminAuditLog
        fields = ['id', 'actor_email', 'action', 'target_user_id', 'target_email', 'reason_code', 'note', 'metadata', 'created_at']


class AuditLogView(APIView):
    permission_classes = [IsAdminConsoleStaff]

    def get(self, request):
        qs = AdminAuditLog.objects.select_related('actor', 'target_user')
        if not request.user.is_superuser: qs = qs.filter(actor=request.user)
        action = request.query_params.get('action')
        if action: qs = qs.filter(action=action)
        paginator = AdminPagination(); page = paginator.paginate_queryset(qs, request)
        return paginator.get_paginated_response(AuditLogSerializer(page, many=True).data)
