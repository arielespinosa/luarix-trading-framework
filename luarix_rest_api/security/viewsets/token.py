from django.conf import settings
from django.contrib.auth import authenticate
from django.http import Http404
from drf_spectacular.utils import extend_schema
from rest_framework.authtoken.models import Token
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from security.serializers.token import LogoutSerializer


class ThrottledTokenObtainPairView(TokenObtainPairView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"


class ThrottledTokenRefreshView(TokenRefreshView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"


class DevBearerTokenView(APIView):
    """DEV/TEST ONLY. Returns a long-lived, non-rotating DRF authtoken for a
    user given username/password -- a way for automated tooling (Playwright,
    see luarix-web-client's tests/support/auth.ts) to authenticate without
    going through the real JWT login+refresh+single-use-rotation dance, which
    is fine for a human clicking around but became a genuine source of races
    under test automation's rapid page loads combined with a slow connection
    to the (remote) database. Auth class itself lives in
    `security/authentication.py::BearerTokenAuthentication` (see that
    module's docstring for why it can't live here).

    Deliberately separate from and NOT a replacement for the real user-facing
    auth (`ThrottledTokenObtainPairView`/`ThrottledTokenRefreshView` above) --
    those are untouched. 404s outside `DEBUG` so this can never be reachable
    in a real deployment. No throttle: it's not a production security
    boundary, and throttling defeats its own purpose (letting test tooling
    authenticate reliably instead of racing Django's real rate limits)."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(exclude=True)
    def post(self, request):
        if not settings.DEBUG:
            raise Http404
        username = request.data.get("username")
        password = request.data.get("password")
        user = authenticate(request, username=username, password=password)
        if user is None:
            return Response({"detail": "Usuario o contraseña incorrectos."}, status=401)
        token, _ = Token.objects.get_or_create(user=user)
        return Response({"token": token.key})


class LogoutView(APIView):
    """Invalida el refresh token (blacklist) -- token_blacklist ya estaba
    instalado pero sin ningun endpoint que lo usara."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"
    serializer_class = LogoutSerializer

    @extend_schema(request=LogoutSerializer, responses={204: None})
    def post(self, request):
        refresh = request.data.get("refresh")
        if not refresh:
            return Response({"detail": "falta 'refresh'"}, status=400)
        try:
            RefreshToken(refresh).blacklist()
        except TokenError:
            return Response({"detail": "refresh invalido o ya expirado"}, status=400)
        return Response(status=204)
