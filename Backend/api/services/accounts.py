from urllib.parse import urlencode

from django.conf import settings
from django.core import signing
from django.core.mail import send_mail
from django.utils import timezone


EMAIL_VERIFICATION_SALT = 'flashcard-ai.email-verification.v1'


def normalize_identity_email(value):
    return str(value or '').strip().lower()


def create_email_verification_token(user):
    return signing.dumps(
        {'user_id': user.pk, 'email': normalize_identity_email(user.email)},
        salt=EMAIL_VERIFICATION_SALT,
        compress=True,
    )


def read_email_verification_token(token):
    return signing.loads(
        token,
        salt=EMAIL_VERIFICATION_SALT,
        max_age=settings.EMAIL_VERIFICATION_TOKEN_TTL_SECONDS,
    )


def send_verification_email(user):
    token = create_email_verification_token(user)
    url = f"{settings.EMAIL_VERIFICATION_FRONTEND_URL}?{urlencode({'token': token})}"
    send_mail(
        'Xác minh tài khoản Flashcard AI',
        f'Chào bạn,\n\nHãy xác minh tài khoản Flashcard AI tại liên kết sau:\n{url}\n',
        settings.DEFAULT_FROM_EMAIL,
        [user.email],
        fail_silently=False,
    )
    user.verification_sent_at = timezone.now()
    user.save(update_fields=['verification_sent_at'])
