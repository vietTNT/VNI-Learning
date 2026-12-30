import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from api.models import OneTimeCode, PasswordActionToken
from api.services.accounts import normalize_identity_email


class OtpError(Exception):
    def __init__(self, message, code='invalid_otp'):
        self.message = message
        self.code = code
        super().__init__(message)


def _code_hash(code, email, purpose):
    return salted_hmac('flashcard-ai.otp.v1', f'{email}:{purpose}:{code}').hexdigest()


def _ip_hash(ip):
    return salted_hmac('flashcard-ai.otp-ip.v1', str(ip or '')).hexdigest() if ip else ''


def request_otp(user, purpose, *, request_ip=''):
    if not user.has_usable_password() and purpose != OneTimeCode.Purpose.ADMIN_SENSITIVE_ACTION:
        raise OtpError('Tài khoản không hỗ trợ mật khẩu.', 'password_auth_not_enabled')
    email = normalize_identity_email(user.email)
    now = timezone.now()
    latest = OneTimeCode.objects.filter(email_normalized=email, purpose=purpose).order_by('-requested_at').first()
    cooldown = int(settings.OTP_RESEND_COOLDOWN_SECONDS)
    if latest and latest.requested_at > now - timedelta(seconds=cooldown):
        raise OtpError('Vui lòng chờ trước khi yêu cầu mã mới.', 'otp_cooldown')
    hourly = OneTimeCode.objects.filter(
        email_normalized=email, purpose=purpose,
        requested_at__gte=now - timedelta(hours=1),
    ).count()
    if hourly >= int(settings.OTP_MAX_REQUESTS_PER_HOUR):
        raise OtpError('Đã vượt quá số lần yêu cầu mã.', 'otp_rate_limited')
    code = ''.join(str(secrets.randbelow(10)) for _ in range(int(settings.OTP_LENGTH)))
    with transaction.atomic():
        OneTimeCode.objects.filter(
            email_normalized=email, purpose=purpose, used_at__isnull=True,
            invalidated_at__isnull=True,
        ).update(invalidated_at=now)
        record = OneTimeCode.objects.create(
            user=user, email_normalized=email, purpose=purpose,
            code_hash=_code_hash(code, email, purpose),
            expires_at=now + timedelta(seconds=int(settings.OTP_TTL_SECONDS)),
            max_attempts=int(settings.OTP_MAX_ATTEMPTS), request_ip_hash=_ip_hash(request_ip),
        )
    purpose_text = {
        OneTimeCode.Purpose.PASSWORD_CHANGE: 'đổi mật khẩu',
        OneTimeCode.Purpose.PASSWORD_RESET: 'đặt lại mật khẩu',
        OneTimeCode.Purpose.ADMIN_SENSITIVE_ACTION: 'xác minh thao tác quản trị nhạy cảm',
    }.get(purpose, 'xác minh tài khoản')
    try:
        send_mail(
            f'Mã xác minh {purpose_text} - Flashcard AI',
            f'Flashcard AI\n\nMã OTP để {purpose_text}: {code}\n'
            f'Mã có hiệu lực trong {int(settings.OTP_TTL_SECONDS) // 60} phút.\n'
            'Nếu bạn không yêu cầu, hãy bỏ qua email này.',
            settings.DEFAULT_FROM_EMAIL, [email], fail_silently=False,
        )
    except Exception:
        record.invalidated_at = timezone.now()
        record.save(update_fields=['invalidated_at'])
        raise
    return record


def verify_otp(email, purpose, code):
    email = normalize_identity_email(email)
    now = timezone.now()
    error = None
    raw_token = None
    with transaction.atomic():
        record = OneTimeCode.objects.select_for_update().filter(
            email_normalized=email, purpose=purpose,
            used_at__isnull=True, invalidated_at__isnull=True,
        ).order_by('-requested_at').first()
        if not record or record.expires_at <= now:
            raise OtpError('Mã OTP không hợp lệ hoặc đã hết hạn.')
        if record.attempt_count >= record.max_attempts:
            raise OtpError('Mã OTP đã bị khóa.')
        if not constant_time_compare(record.code_hash, _code_hash(str(code or ''), email, purpose)):
            record.attempt_count += 1
            if record.attempt_count >= record.max_attempts:
                record.invalidated_at = now
            record.save(update_fields=['attempt_count', 'invalidated_at'])
            error = OtpError('Mã OTP không hợp lệ hoặc đã hết hạn.')
        else:
            record.used_at = now
            record.save(update_fields=['used_at'])
            raw_token = secrets.token_urlsafe(32)
            PasswordActionToken.objects.create(
                user=record.user, purpose=purpose,
                token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
                expires_at=now + timedelta(seconds=int(settings.PASSWORD_ACTION_TOKEN_TTL_SECONDS)),
            )
    if error:
        raise error
    return raw_token


def consume_password_action(raw_token, purpose, new_password, confirm_password, *, expected_user=None):
    if new_password != confirm_password:
        raise OtpError('Mật khẩu xác nhận không khớp.', 'password_confirmation_mismatch')
    digest = hashlib.sha256(str(raw_token or '').encode()).hexdigest()
    now = timezone.now()
    with transaction.atomic():
        action = PasswordActionToken.objects.select_for_update().filter(
            token_hash=digest, purpose=purpose, used_at__isnull=True,
        ).select_related('user').first()
        if (
            not action or action.expires_at <= now or not action.user.has_usable_password()
            or (expected_user is not None and action.user_id != expected_user.pk)
        ):
            raise OtpError('Phiên đổi mật khẩu không hợp lệ hoặc đã hết hạn.', 'invalid_action_token')
        try:
            validate_password(new_password, user=action.user)
        except ValidationError as exc:
            raise OtpError(' '.join(exc.messages), 'invalid_password') from exc
        action.user.set_password(new_password)
        action.user.password_changed_at = now
        action.user.auth_version += 1
        action.user.save(update_fields=['password', 'password_changed_at', 'auth_version'])
        action.used_at = now
        action.save(update_fields=['used_at'])
        for outstanding in OutstandingToken.objects.filter(user=action.user):
            BlacklistedToken.objects.get_or_create(token=outstanding)
    return action.user
