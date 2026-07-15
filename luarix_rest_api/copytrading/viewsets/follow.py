from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from copytrading.models import Follow
from copytrading.serializers.follow import FollowSerializer


class FollowViewSet(viewsets.ModelViewSet):
    """"Mis follows" -- totalmente scoped por `follower=request.user`."""

    serializer_class = FollowSerializer
    permission_classes = [IsAuthenticated]
    filterset_fields = ["trader"]
    http_method_names = ["get", "post", "delete", "head", "options"]

    def get_queryset(self):
        return Follow.objects.filter(follower=self.request.user)

    def perform_create(self, serializer):
        serializer.save(follower=self.request.user)
