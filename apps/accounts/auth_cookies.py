"""
Refresh token in an HttpOnly cookie.

The long-lived refresh token never reaches JavaScript: login/register set it
as an ``HttpOnly; Secure; SameSite=Strict`` cookie scoped to
``/api/accounts/`` and return only the short-lived access token, which the
web app keeps in memory. ``POST /api/accounts/token/refresh/`` reads the
cookie, rotates it (the old refresh token is blacklisted) and returns a new
access token. Logout blacklists the cookie's token and deletes the cookie.

So an XSS bug could at most use the current access token while the page is
open (30 minutes); it can never read or steal the refresh token.
"""

from urllib.parse import urlparse

from django.conf import settings
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken

from .throttles import TokenRefreshRateThrottle


def cookie_settings():
    defaults = {
        "NAME": "mhtalk_refresh",
        "PATH": "/api/accounts/",
        "SECURE": True,
        "SAMESITE": "Strict",
        "DOMAIN": None,
    }
    return {**defaults, **getattr(settings, "AUTH_REFRESH_COOKIE", {})}


def set_refresh_cookie(response, refresh_token):
    conf = cookie_settings()
    lifetime = settings.SIMPLE_JWT["REFRESH_TOKEN_LIFETIME"]
    response.set_cookie(
        conf["NAME"],
        str(refresh_token),
        max_age=int(lifetime.total_seconds()),
        path=conf["PATH"],
        domain=conf["DOMAIN"],
        secure=conf["SECURE"],
        httponly=True,
        samesite=conf["SAMESITE"],
    )
    return response


def clear_refresh_cookie(response):
    conf = cookie_settings()
    response.delete_cookie(
        conf["NAME"],
        path=conf["PATH"],
        domain=conf["DOMAIN"],
        samesite=conf["SAMESITE"],
    )
    return response


def refresh_from_request(request):
    """The refresh token from the cookie (or, for older app versions and
    non-browser clients, from the JSON body)."""
    token = request.COOKIES.get(cookie_settings()["NAME"])
    if token:
        return token
    data = request.data if hasattr(request.data, "get") else {}
    body_token = data.get("refresh")
    return body_token if isinstance(body_token, str) and body_token else None


def login_response(user, payload, status_code):
    """Response carrying the access token in the body and the refresh token
    only in the HttpOnly cookie."""
    refresh = RefreshToken.for_user(user)
    response = Response({**payload, "access": str(refresh.access_token)}, status=status_code)
    return set_refresh_cookie(response, refresh)


def origin_allowed(request):
    """Defence in depth next to SameSite: a browser request that carries an
    Origin header must come from this site or a configured frontend."""
    origin = request.META.get("HTTP_ORIGIN")
    if not origin:
        return True
    if origin in getattr(settings, "CORS_ALLOWED_ORIGINS", []):
        return True
    return urlparse(origin).netloc == request.get_host()


class CookieTokenRefreshView(APIView):
    """
    POST /api/accounts/token/refresh/  -> {"access": "..."}

    Uses the HttpOnly refresh cookie, rotates it (the previous token is
    blacklisted, so a stolen old token stops working) and sets the new one.
    """

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [TokenRefreshRateThrottle]

    @extend_schema(
        summary="Refresh access token",
        request=None,
        responses={
            200: OpenApiResponse(description="New access token; refresh cookie rotated."),
            401: OpenApiResponse(description="Missing, expired or revoked refresh token."),
        },
        tags=["Accounts"],
    )
    def post(self, request):
        if not origin_allowed(request):
            return Response({"detail": "Cross-site request refused."}, status=status.HTTP_403_FORBIDDEN)
        raw = refresh_from_request(request)
        if not raw:
            return Response(
                {"detail": "Not signed in.", "code": "no_refresh_token"},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        serializer = TokenRefreshSerializer(data={"refresh": raw})
        try:
            serializer.is_valid(raise_exception=True)
        except (TokenError, InvalidToken, AuthenticationFailed):
            # The cookie is deliberately left alone: when two tabs refresh at
            # the same moment, the loser's token was just rotated by the
            # winner, and the browser already holds the winner's new cookie.
            return Response(
                {"detail": "Session expired. Please sign in again.", "code": "token_not_valid"},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        data = serializer.validated_data
        response = Response({"access": data["access"]}, status=status.HTTP_200_OK)
        set_refresh_cookie(response, data.get("refresh", raw))
        return response
