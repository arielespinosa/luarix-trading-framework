from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from security.models import NotificationPreference
from security.serializers.notification_preference import NotificationPreferenceSerializer


class NotificationPreferenceViewSet(viewsets.ModelViewSet):
    serializer_class = NotificationPreferenceSerializer
    permission_classes = [IsAuthenticated]
    filterset_fields = ["channel"]

    def get_queryset(self):
        return NotificationPreference.objects.filter(owner=self.request.user)

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)
