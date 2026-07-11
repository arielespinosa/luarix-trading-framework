from django.conf import settings
from django.contrib import admin
from django.urls import path, include
from django.conf.urls.static import static


API = 'api/v1/'


urlpatterns = [
    path("admin/", admin.site.urls),
    path(API, include('backtesting.urls')),
    path(API, include('indicators.urls')),
    path(API, include('security.urls')),
    path(API, include('strategies.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
