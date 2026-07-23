from django.conf import settings
from django.contrib import admin
from django.urls import path, re_path, include
from django.conf.urls.static import static
from django.views.generic.base import RedirectView
from django.views.static import serve as serve_static
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularRedocView,
    SpectacularSwaggerView,
)

from security.viewsets.token import (
    DevBearerTokenView,
    LogoutView,
    ThrottledTokenObtainPairView,
    ThrottledTokenRefreshView,
)


API = 'api/v1/'


urlpatterns = [
    path("admin/", admin.site.urls),
    # JWT minimo para el usuario "luarix-dev" fijo (security/migrations/0003) —
    # no hay login real en el frontend todavia, ver docs/plans/bugs.md.
    path(f"{API}auth/token/", ThrottledTokenObtainPairView.as_view(), name="token_obtain_pair"),
    path(f"{API}auth/token/refresh/", ThrottledTokenRefreshView.as_view(), name="token_refresh"),
    path(f"{API}auth/logout/", LogoutView.as_view(), name="token_logout"),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("api/redoc/", SpectacularRedocView.as_view(url_name="schema"), name="redoc"),
    path(API, include('backtesting.urls')),
    path(API, include('billing.urls')),
    path(API, include('brokers.urls')),
    path(API, include('copytrading.urls')),
    path(API, include('core.urls')),
    path(API, include('indicators.urls')),
    path(API, include('marketdata.urls')),
    path(API, include('marketplace.urls')),
    path(API, include('security.urls')),
    path(API, include('strategies.urls')),
    path(API, include('workflows.urls')),
    #path(API, include('administration.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    # Test-only bearer token exchange -- see DevBearerTokenView's own
    # docstring. Registered only under DEBUG (the view itself also 404s
    # outside DEBUG as a second guard) so it's never reachable in a real
    # deployment.
    urlpatterns += [
        path(f"{API}auth/dev-bearer-token/", DevBearerTokenView.as_view(), name="dev_bearer_token"),
    ]
    # Documentación técnica (mkdocs-material, docs-site/) -- requiere haber
    # corrido `mkdocs build` en docs-site/ primero (docs-site/site/ no se
    # versiona, ver .gitignore). Servido solo en DEBUG, igual que MEDIA_URL
    # arriba -- no pensado para producción.
    urlpatterns += [
        path("docs/", RedirectView.as_view(url="/docs/index.html")),
        re_path(r"^docs/(?P<path>.*)$", serve_static, {"document_root": settings.DOCS_SITE_ROOT}),
    ]
