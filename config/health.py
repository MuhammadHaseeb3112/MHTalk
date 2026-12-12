"""Liveness/readiness probe for load balancers and uptime monitors."""

import time

from asgiref.sync import async_to_sync
from django.core.cache import cache
from django.db import connection
from django.http import JsonResponse


def _timed(check):
    started = time.perf_counter()
    try:
        check()
        result = "ok"
    except Exception as exc:  # pragma: no cover - depends on infrastructure
        result = f"error: {exc.__class__.__name__}"
    return result, round((time.perf_counter() - started) * 1000, 1)


def _database():
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")


def _cache():
    cache.set("health:ping", "1", 10)
    if cache.get("health:ping") != "1":
        raise RuntimeError("cache read-back failed")


def _channel_layer():
    """The Redis channel layer that carries chat messages between workers."""
    from channels.layers import get_channel_layer

    layer = get_channel_layer()
    if layer is None:
        return
    channel = async_to_sync(layer.new_channel)()
    async_to_sync(layer.send)(channel, {"type": "health.ping"})
    message = async_to_sync(layer.receive)(channel)
    if message.get("type") != "health.ping":
        raise RuntimeError("channel layer round trip failed")


def health(request):
    """
    GET /api/health/ -> 200 {"status": "ok", ...} when PostgreSQL, the Redis
    cache and the Redis channel layer (WebSockets) all answer; 503 with the
    failing part named otherwise. Each check reports its time in ms.
    No authentication, no rate limit, no database writes.
    """
    checks, timings = {}, {}
    for name, check in (("database", _database), ("cache", _cache), ("channels", _channel_layer)):
        checks[name], timings[name] = _timed(check)
    healthy = all(value == "ok" for value in checks.values())
    return JsonResponse(
        {"status": "ok" if healthy else "degraded", **checks, "ms": timings},
        status=200 if healthy else 503,
    )
