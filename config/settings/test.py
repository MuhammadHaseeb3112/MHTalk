"""
Settings used by the automated test-suite.

They reuse every production setting from ``base`` but swap the
infrastructure services for in-process equivalents so the suite runs
without PostgreSQL or Redis:

    DJANGO_SETTINGS_MODULE=config.settings.test python manage.py test

Required environment variables (SECRET_KEY, DB_PASSWORD) get safe
defaults here so CI does not need a .env file.
"""

import os

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production")
os.environ.setdefault("DB_PASSWORD", "unused-in-tests")

from .base import *  # noqa: E402,F401,F403

DEBUG = False

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels.layers.InMemoryChannelLayer",
    }
}

CACHES = {
    "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
}

# Tests fire hundreds of requests per second; rate limits are tested on their own.
REST_FRAMEWORK = {
    **REST_FRAMEWORK,  # noqa: F405
    "DEFAULT_THROTTLE_CLASSES": (),
    # The sign-in views keep their own throttles; loose here, tight in the
    # dedicated throttle tests (apps/accounts/tests/test_security.py).
    "DEFAULT_THROTTLE_RATES": {
        **REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"],  # noqa: F405
        "login": "10000/min",
        "login_account": "10000/min",
        "register": "10000/min",
        "token_refresh": "10000/min",
        "otp": "10000/min",
    },
}

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]

MEDIA_ROOT = BASE_DIR / "test_media"
WHITENOISE_AUTOREFRESH = True  # no collectstatic in tests
