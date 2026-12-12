from .base import *
from decouple import config


DEBUG = config("DEBUG", default=True, cast=bool)
ALLOWED_HOSTS = [
    "127.0.0.1",
    "localhost",
]

# Local development: plain http, and Swagger UI needs its inline scripts.
AUTH_REFRESH_COOKIE["SECURE"] = config("AUTH_COOKIE_SECURE", default=False, cast=bool)  # noqa: F405
SECURE_CSP = {}
