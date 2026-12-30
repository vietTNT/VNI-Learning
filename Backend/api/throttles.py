from django.conf import settings
from rest_framework.throttling import UserRateThrottle


class AIRequestThrottle(UserRateThrottle):
    scope = "ai"

    def get_rate(self):
        return settings.AI_RATE_LIMIT


class VerificationLinkThrottle(UserRateThrottle):
    scope = "verification_link"


class VerificationResendThrottle(UserRateThrottle):
    scope = "verification_resend"


class AccountSecurityThrottle(UserRateThrottle):
    scope = "account_security"


class OtpThrottle(UserRateThrottle):
    scope = "otp"
