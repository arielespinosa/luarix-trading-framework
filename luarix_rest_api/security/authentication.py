from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import AuthenticationFailed


class BearerTokenAuthentication(TokenAuthentication):
    """Identical to DRF's own `TokenAuthentication` except for the header
    keyword: the frontend always sends `Authorization: Bearer <token>` (that's
    what the real JWT flow uses), so this reads that same header instead of
    DRF's default `Authorization: Token <token>` -- lets a static authtoken
    (see `security.viewsets.token.DevBearerTokenView`) authenticate through
    the exact same header shape as a JWT access token, no frontend branching
    needed.

    Must come BEFORE `JWTAuthentication` in `DEFAULT_AUTHENTICATION_CLASSES`
    (settings.py) and must swallow "not one of ours" into a plain `None`
    rather than raising: DRF only moves on to the next configured
    authenticator when one returns `None`; if it raises instead, DRF stops
    the whole chain right there. `JWTAuthentication` does exactly that for
    any `Bearer` header it can't parse as a JWT (confirmed live: a valid
    static authtoken sent as `Bearer <token>` got rejected with "Given token
    not valid for any token type" when `JWTAuthentication` ran first) -- so
    this class has to get first look, and has to fail open, or the real JWT
    flow would break instead.

    Deliberately its own module, not defined alongside `DevBearerTokenView`
    in `security/viewsets/token.py`: `DEFAULT_AUTHENTICATION_CLASSES` is
    resolved by DRF very early, before `rest_framework.views` has finished
    initializing -- pointing it at a module that also imports `APIView` (as
    token.py does, for its other views) causes a circular import. This
    module only imports from `rest_framework.authentication`/`.exceptions`,
    so it has none.
    """

    keyword = "Bearer"

    def authenticate_credentials(self, key):
        try:
            return super().authenticate_credentials(key)
        except AuthenticationFailed:
            # Not one of our static dev tokens -- let JWTAuthentication (the
            # real, production auth path) have its turn instead of failing
            # the request outright.
            return None
