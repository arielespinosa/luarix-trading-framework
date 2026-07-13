from django.conf import settings
from django.contrib import admin
from django.urls import path, include
from django.conf.urls.static import static
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView


API = 'api/v1/'


urlpatterns = [
    path("admin/", admin.site.urls),
    # JWT minimo para el usuario "luarix-dev" fijo (security/migrations/0003) —
    # no hay login real en el frontend todavia, ver docs/plans/bugs.md.
    path(f"{API}auth/token/", TokenObtainPairView.as_view(), name="token_obtain_pair"),
    path(f"{API}auth/token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    path(API, include('backtesting.urls')),
    path(API, include('brokers.urls')),
    path(API, include('core.urls')),
    path(API, include('indicators.urls')),
    path(API, include('marketdata.urls')),
    path(API, include('security.urls')),
    path(API, include('strategies.urls')),
    path(API, include('workflows.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
