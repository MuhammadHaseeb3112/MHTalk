"""
Observability: request IDs, structured (JSON) logs, an access log and Sentry.

* Every HTTP request gets an ID: the incoming ``X-Request-ID`` (Caddy sets
  one) or a new UUID. It is returned in the ``X-Request-ID`` response header
  and added to every log line written while the request runs, so one user
  report ("request id 7f3c...") finds all its log lines and its Sentry event.
* ``LOG_FORMAT=json`` (production default) writes one JSON object per line,
  ready for ``docker compose logs`` + ``jq`` or any log collector.
* ``mhtalk.access`` logs one line per API request: method, path, status,
  duration and user id (never query strings, bodies or tokens).
* Sentry starts only when ``SENTRY_DSN`` is set.
"""

import contextvars
import json
import logging
import re
import time
import uuid

request_id_var = contextvars.ContextVar("request_id", default="-")
_VALID_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
access_log = logging.getLogger("mhtalk.access")


class RequestIDFilter(logging.Filter):
    """Adds ``record.request_id`` to every log record."""

    def filter(self, record):
        if not hasattr(record, "request_id"):
            record.request_id = request_id_var.get()
        return True


class JSONFormatter(logging.Formatter):
    """One JSON object per line: time, level, logger, message, request id, extras."""

    RESERVED = set(vars(logging.makeLogRecord({}))) | {"request_id", "message", "asctime"}

    def format(self, record):
        payload = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
        }
        for key, value in record.__dict__.items():
            if key not in self.RESERVED and not key.startswith("_"):
                payload[key] = value if isinstance(value, (str, int, float, bool, type(None))) else str(value)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


class RequestIDMiddleware:
    """Assigns the request ID, logs the request and returns the ID header."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        incoming = request.META.get("HTTP_X_REQUEST_ID", "")
        request_id = incoming if _VALID_ID.match(incoming) else uuid.uuid4().hex
        request.request_id = request_id
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        try:
            _tag_sentry(request_id)
            response = self.get_response(request)
        finally:
            request_id_var.reset(token)
        response["X-Request-ID"] = request_id
        if request.path.startswith("/api/") and request.path != "/api/health/":
            user = getattr(request, "user", None)
            access_log.info(
                "%s %s %s",
                request.method,
                request.path,
                response.status_code,
                extra={
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.path,
                    "status": response.status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                    "user_id": getattr(user, "pk", None) if getattr(user, "is_authenticated", False) else None,
                },
            )
        return response


def _tag_sentry(request_id):
    try:
        import sentry_sdk
    except ImportError:  # pragma: no cover - sentry-sdk is optional
        return
    sentry_sdk.get_isolation_scope().set_tag("request_id", request_id)


def logging_config(log_format="plain", level="INFO"):
    formatter = "json" if log_format == "json" else "plain"
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "filters": {"request_id": {"()": "config.observability.RequestIDFilter"}},
        "formatters": {
            "plain": {"format": "%(asctime)s %(levelname)s [%(request_id)s] %(name)s: %(message)s"},
            "json": {"()": "config.observability.JSONFormatter"},
        },
        "handlers": {
            "console": {"class": "logging.StreamHandler", "formatter": formatter, "filters": ["request_id"]},
        },
        "root": {"handlers": ["console"], "level": level},
        "loggers": {
            "django.db.backends": {"level": "WARNING"},
            # 4xx responses are normal client errors, not server problems.
            "django.request": {"level": "ERROR"},
            "daphne": {"level": "WARNING"},
            # Our own access log replaces uvicorn's (which would log tokens in
            # WebSocket query strings).
            "uvicorn.access": {"level": "WARNING"},
        },
    }


def init_sentry(dsn, environment="production", release="", traces_sample_rate=0.0):
    """Start Sentry for Django + Channels when a DSN is configured."""
    if not dsn:
        return False
    import sentry_sdk
    from sentry_sdk.integrations.django import DjangoIntegration
    from sentry_sdk.integrations.logging import LoggingIntegration

    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=release or None,
        traces_sample_rate=traces_sample_rate,
        send_default_pii=False,  # no IPs, cookies or request bodies
        integrations=[DjangoIntegration(), LoggingIntegration(event_level=logging.ERROR)],
        before_send=_scrub,
    )
    return True


_SECRET_KEYS = {"authorization", "cookie", "token", "password", "refresh", "access", "secret"}


def _scrub(event, hint):
    """Never send tokens, cookies or passwords to Sentry."""
    request = event.get("request") or {}
    for section in ("headers", "data", "cookies"):
        value = request.get(section)
        if isinstance(value, dict):
            for key in list(value):
                if any(secret in key.lower() for secret in _SECRET_KEYS):
                    value[key] = "[filtered]"
    if isinstance(request.get("query_string"), str) and "token=" in request["query_string"]:
        request["query_string"] = "[filtered]"
    return event
