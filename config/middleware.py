"""Project-wide middleware."""

import ipaddress

from django.conf import settings
from django.http import HttpResponseNotFound


def _client_ip(request):
    # uvicorn runs with --proxy-headers, so REMOTE_ADDR is already the real
    # client address taken from Caddy's X-Forwarded-For.
    return request.META.get("REMOTE_ADDR", "")


def ip_allowed(ip, allowed):
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for item in allowed:
        try:
            if address in ipaddress.ip_network(item, strict=False):
                return True
        except ValueError:
            continue
    return False


class AdminIPRestrictionMiddleware:
    """
    When ADMIN_ALLOWED_IPS is set, the Django admin answers 404 to every
    other address, so it does not even reveal that it exists.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        admin_url = (getattr(settings, "ADMIN_URL", "") or "").strip("/")
        allowed = getattr(settings, "ADMIN_ALLOWED_IPS", [])
        if admin_url and allowed and request.path.lstrip("/").startswith(admin_url + "/"):
            if not ip_allowed(_client_ip(request), allowed):
                return HttpResponseNotFound("Not found")
        return self.get_response(request)
