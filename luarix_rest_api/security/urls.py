from django.urls import path
from rest_framework.routers import DefaultRouter

from security.viewsets.user import AvatarUploadView, MeView, PasswordChangeView
from security.viewsets.session import SessionViewSet
from security.viewsets.api_key import PersonalApiKeyViewSet
from security.viewsets.notification_preference import NotificationPreferenceViewSet

router = DefaultRouter()
router.register("sessions", SessionViewSet, basename="session")
router.register("api-keys", PersonalApiKeyViewSet, basename="personal-api-key")
router.register("notification-preferences", NotificationPreferenceViewSet, basename="notification-preference")

urlpatterns = [
    path("users/me/", MeView.as_view(), name="user-me"),
    path("users/me/avatar/", AvatarUploadView.as_view(), name="user-me-avatar"),
    path("users/me/password/", PasswordChangeView.as_view(), name="user-me-password"),
] + router.urls
