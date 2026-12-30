from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import AuthenticationFailed
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.tokens import RefreshToken


AUTH_VERSION_CLAIM = 'auth_version'


def refresh_token_for_user(user):
    from django.contrib.auth.models import update_last_login

    update_last_login(None, user)
    token = RefreshToken.for_user(user)
    token[AUTH_VERSION_CLAIM] = user.auth_version
    return token


class AuthVersionTokenObtainPairSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token[AUTH_VERSION_CLAIM] = user.auth_version
        return token


class PasswordAwareJWTAuthentication(JWTAuthentication):
    def get_user(self, validated_token):
        try:
            user = super().get_user(validated_token)
        except AuthenticationFailed as error:
            if error.detail.get('code') == 'user_inactive':
                raise AuthenticationFailed(
                    'Tài khoản của bạn đã bị khóa.', code='account_suspended'
                ) from error
            raise
        if int(validated_token.get(AUTH_VERSION_CLAIM, 0)) != user.auth_version:
            raise AuthenticationFailed('Phiên đăng nhập đã hết hạn.', code='session_revoked')
        return user
