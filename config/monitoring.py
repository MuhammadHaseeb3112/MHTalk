"""
Same-origin Sentry tunnel for the browser.

The React app sends its error reports to POST /api/monitoring/errors/ on our
own domain instead of to sentry.io, so the Content-Security-Policy does not
have to allow another host and ad blockers do not drop the reports. The view
only forwards envelopes addressed to our own SENTRY_FRONTEND_DSN.
"""

import json
import logging
import urllib.error
import urllib.request
from urllib.parse import urlparse

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

log = logging.getLogger(__name__)
MAX_ENVELOPE_BYTES = 1024 * 1024
PER_MINUTE = 60


def _target(dsn):
    parsed = urlparse(dsn)
    project = parsed.path.strip("/")
    if parsed.scheme != "https" or not parsed.hostname or not project.isdigit():
        return None
    return f"https://{parsed.hostname}/api/{project}/envelope/"


@csrf_exempt
@require_POST
def sentry_tunnel(request):
    dsn = getattr(settings, "SENTRY_FRONTEND_DSN", "")
    if not dsn:
        return JsonResponse({"detail": "Error reporting is off."}, status=404)
    ip = request.META.get("REMOTE_ADDR", "")
    key = f"sentry-tunnel:{ip}"
    count = cache.get_or_set(key, 0, 60)
    if count >= PER_MINUTE:
        return JsonResponse({"detail": "Too many reports."}, status=429)
    cache.incr(key)
    body = request.body
    if not body or len(body) > MAX_ENVELOPE_BYTES:
        return JsonResponse({"detail": "Bad envelope."}, status=400)
    try:
        header = json.loads(body.split(b"\n", 1)[0])
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({"detail": "Bad envelope."}, status=400)
    if header.get("dsn") != dsn:
        return JsonResponse({"detail": "Unknown DSN."}, status=400)
    target = _target(dsn)
    if not target:
        return JsonResponse({"detail": "Bad DSN setting."}, status=500)
    forward = urllib.request.Request(
        target, data=body, method="POST", headers={"Content-Type": "application/x-sentry-envelope"}
    )
    try:
        with urllib.request.urlopen(forward, timeout=5) as upstream:  # noqa: S310 (fixed https host)
            return HttpResponse(status=upstream.status)
    except urllib.error.HTTPError as exc:
        return HttpResponse(status=exc.code)
    except OSError as exc:
        log.warning("sentry tunnel failed: %s", exc.__class__.__name__)
        return HttpResponse(status=502)


def monitoring_config(request):
    """GET /api/monitoring/config/: the public browser DSN (empty = reporting off)."""
    response = JsonResponse(
        {
            "sentry_dsn": getattr(settings, "SENTRY_FRONTEND_DSN", ""),
            "environment": getattr(settings, "SENTRY_ENVIRONMENT", "production"),
            "release": getattr(settings, "APP_RELEASE", ""),
        }
    )
    response["Cache-Control"] = "public, max-age=300"
    return response
