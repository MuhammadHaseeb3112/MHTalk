import re
from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularSwaggerView,
    SpectacularRedocView,
)

from .health import health
from .monitoring import monitoring_config, sentry_tunnel

urlpatterns = [
    path("api/health/", health, name="health"),
    path("api/monitoring/errors/", sentry_tunnel, name="sentry-tunnel"),
    path("api/monitoring/config/", monitoring_config, name="monitoring-config"),
]

# Django admin: a secret path from ADMIN_URL (empty = admin switched off).
# The default /admin/ is used only in development.
_admin_url = (settings.ADMIN_URL or "").strip("/")
if _admin_url:
    urlpatterns.append(path(f"{_admin_url}/", admin.site.urls))

# OpenAPI schema + Swagger/ReDoc: off in production unless API_DOCS_ENABLED,
# and then only for staff users.
if settings.API_DOCS_ENABLED:
    from rest_framework.authentication import SessionAuthentication
    from rest_framework.permissions import AllowAny, IsAdminUser
    from rest_framework_simplejwt.authentication import JWTAuthentication

    if settings.DEBUG:
        _docs_kwargs = {"permission_classes": [AllowAny]}
    else:
        # Staff who signed in to the admin (session) or send a staff JWT.
        _docs_kwargs = {
            "permission_classes": [IsAdminUser],
            "authentication_classes": [SessionAuthentication, JWTAuthentication],
        }
    urlpatterns += [
        path("api/schema/", SpectacularAPIView.as_view(**_docs_kwargs), name="schema"),
        path(
            "api/docs/",
            SpectacularSwaggerView.as_view(url_name="schema", **_docs_kwargs),
            name="swagger-ui",
        ),
        path(
            "api/redoc/",
            SpectacularRedocView.as_view(url_name="schema", **_docs_kwargs),
            name="redoc",
        ),
    ]

urlpatterns += [
    path(
        "api/accounts/",
        include("apps.accounts.urls"),
    ),
    path(
        "api/chat/",
        include("apps.chat.urls"),
    ),

    path(
        "api/status/",
        include("apps.status.urls"),
    ),

    path(
        "api/calls/",
        include("apps.calls.urls"),
    ),

    path(
        "api/notifications/",
        include("apps.notifications.urls"),
    ),
]

if settings.DEBUG or getattr(settings, "MHTALK_SERVE_MEDIA", False):
    # Uploads are normally served by the reverse proxy (Caddy) or object
    # storage in production; MHTALK_SERVE_MEDIA=1 lets Django do it when
    # there is no proxy. Range-aware so videos and voice notes can play and seek in development.
    from django.urls import re_path

    from .media_views import serve_media

    urlpatterns += [
        re_path(
            r"^%s(?P<path>.*)$" % re.escape(settings.MEDIA_URL.lstrip("/")),
            serve_media,
            {"document_root": settings.MEDIA_ROOT},
        ),
    ]



# django-debug-toolbar: development only (config/settings/development.py).
if getattr(settings, "DEBUG_TOOLBAR_ENABLED", False):
    from debug_toolbar.toolbar import debug_toolbar_urls

    urlpatterns += debug_toolbar_urls()
