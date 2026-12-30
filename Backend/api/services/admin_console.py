import hashlib

from django.db import transaction
from django.utils import timezone
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from api.models import AdminAuditLog, OneTimeCode, PasswordActionToken
from backend_NQN.logging_utils import redact_sensitive


class AdminActionError(Exception):
    def __init__(self, message, code='invalid_admin_action'):
        self.message = message
        self.code = code
        super().__init__(message)


def revoke_user_sessions(user):
    for outstanding in OutstandingToken.objects.filter(user=user):
        BlacklistedToken.objects.get_or_create(token=outstanding)
    user.auth_version += 1
    user.save(update_fields=['auth_version'])


def create_audit(request, action, target=None, *, reason_code='', note='', metadata=None):
    safe_note = ' '.join(str(note or '').split())[:500]
    return AdminAuditLog.objects.create(
        actor=request.user,
        action=action,
        target_user=target,
        reason_code=str(reason_code or '')[:64],
        note=safe_note,
        metadata=redact_sensitive(metadata or {}),
        request_id=str(getattr(request, 'request_id', '') or '')[:64],
    )


def bind_admin_action_token(raw_token, challenge):
    digest = hashlib.sha256(str(raw_token or '').encode()).hexdigest()
    with transaction.atomic():
        action = PasswordActionToken.objects.select_for_update().get(
            token_hash=digest,
            purpose=OneTimeCode.Purpose.ADMIN_SENSITIVE_ACTION,
            user=challenge.actor,
            used_at__isnull=True,
        )
        action.admin_action = challenge.action
        action.target_user = challenge.target_user
        action.save(update_fields=['admin_action', 'target_user'])


def consume_admin_action(raw_token, *, actor, action, target):
    digest = hashlib.sha256(str(raw_token or '').encode()).hexdigest()
    now = timezone.now()
    with transaction.atomic():
        token = PasswordActionToken.objects.select_for_update().filter(
            token_hash=digest,
            purpose=OneTimeCode.Purpose.ADMIN_SENSITIVE_ACTION,
            user=actor,
            admin_action=action,
            target_user=target,
            used_at__isnull=True,
            expires_at__gt=now,
        ).first()
        if not token:
            raise AdminActionError('Xác minh quản trị không hợp lệ hoặc đã hết hạn.')
        token.used_at = now
        token.save(update_fields=['used_at'])
    return token
