from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
# Import bộ login JWT
from rest_framework_simplejwt.views import (
    TokenRefreshView,
)
from rest_framework_simplejwt.views import TokenObtainPairView
from api.authentication import AuthVersionTokenObtainPairSerializer
from api.health import liveness, readiness


class AuthVersionTokenObtainPairView(TokenObtainPairView):
    serializer_class = AuthVersionTokenObtainPairSerializer

urlpatterns = [
    path('health/live/', liveness, name='health_live'),
    path('health/ready/', readiness, name='health_ready'),
    path('admin/', admin.site.urls),
    path('api/', include('api.urls')),

    # API Đăng nhập & Lấy Token
    path('api/token/', AuthVersionTokenObtainPairView.as_view(), name='token_obtain_pair'), # Đây là Login
    path('api/token/refresh/', TokenRefreshView.as_view(), name='token_refresh'),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
