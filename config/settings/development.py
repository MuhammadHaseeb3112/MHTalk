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

# django-debug-toolbar (development only, requirements/development.txt):
# open any API URL in the browser (DRF's page) and use the side panel to see
# every SQL query, its time and where it came from. DEBUG_TOOLBAR=False hides it.
import importlib.util  # noqa: E402

if DEBUG and config("DEBUG_TOOLBAR", default=True, cast=bool) and importlib.util.find_spec("debug_toolbar"):
    INSTALLED_APPS += ["debug_toolbar"]  # noqa: F405
    MIDDLEWARE.insert(1, "debug_toolbar.middleware.DebugToolbarMiddleware")  # noqa: F405
    INTERNAL_IPS = ["127.0.0.1"]
    DEBUG_TOOLBAR_ENABLED = True
