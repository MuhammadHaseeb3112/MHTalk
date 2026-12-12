"""
Security audit (12 Dec 2026): refresh token cookie, rotation + blacklist,
sign-in rate limits, admin / API docs exposure and security headers.
"""

from contextlib import contextmanager
from importlib import reload
from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import clear_url_caches
from rest_framework.test import APIClient
from rest_framework.throttling import SimpleRateThrottle

from apps.accounts.models import User

PASSWORD = "StrongPass123!"
COOKIE = "mhtalk_refresh"
LOGIN = "/api/accounts/login/"
REFRESH = "/api/accounts/token/refresh/"
LOGOUT = "/api/accounts/logout/"


def make_user(phone, **extra):
    return User.objects.create_user(phone_number=phone, password=PASSWORD, **extra)


class RefreshCookieTests(TestCase):
    def setUp(self):
        self.user = make_user("+923000008001")
        self.client = APIClient()

    def login(self):
        response = self.client.post(LOGIN, {"phone_number": self.user.phone_number, "password": PASSWORD}, format="json")
        self.assertEqual(response.status_code, 200)
        return response

    def test_login_sets_httponly_cookie_and_returns_only_access(self):
        response = self.login()
        self.assertIn("access", response.data)
        self.assertNotIn("refresh", response.data)
        cookie = response.cookies[COOKIE]
        self.assertTrue(cookie["httponly"])
        self.assertTrue(cookie["secure"])
        self.assertEqual(cookie["samesite"], "Strict")
        self.assertEqual(cookie["path"], "/api/accounts/")
        self.assertGreater(int(cookie["max-age"]), 0)

    def test_register_sets_cookie(self):
        response = self.client.post(
            "/api/accounts/register/",
            {"phone_number": "+923000008002", "password": PASSWORD, "display_name": "Sara"},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertNotIn("refresh", response.data)
        self.assertTrue(response.cookies[COOKIE].value)

    def test_refresh_uses_cookie_and_rotates_it(self):
        old = self.login().cookies[COOKIE].value
        response = self.client.post(REFRESH)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.data), {"access"})
        new = response.cookies[COOKIE].value
        self.assertTrue(new)
        self.assertNotEqual(new, old)
        # The rotated-out token is blacklisted: replaying it fails.
        replay = APIClient().post(REFRESH, {"refresh": old}, format="json")
        self.assertEqual(replay.status_code, 401)
        # The new access token works.
        api = APIClient()
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['access']}")
        self.assertEqual(api.get("/api/accounts/me/").status_code, 200)

    def test_refresh_without_cookie_is_401(self):
        response = APIClient().post(REFRESH)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["code"], "no_refresh_token")

    def test_legacy_body_token_is_moved_into_the_cookie(self):
        """Older app versions kept the refresh token in localStorage: one
        refresh with it in the body moves the session into the cookie."""
        from rest_framework_simplejwt.tokens import RefreshToken

        legacy = str(RefreshToken.for_user(self.user))
        response = APIClient().post(REFRESH, {"refresh": legacy}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.cookies[COOKIE]["httponly"])

    def test_cross_site_origin_is_refused(self):
        self.login()
        response = self.client.post(REFRESH, HTTP_ORIGIN="https://evil.example")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.post(REFRESH, HTTP_ORIGIN="http://testserver").status_code, 200)

    def test_logout_revokes_cookie_token_and_clears_cookie(self):
        token = self.login().cookies[COOKIE].value
        response = self.client.post(LOGOUT)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.cookies[COOKIE].value, "")
        self.assertEqual(APIClient().post(REFRESH, {"refresh": token}, format="json").status_code, 401)

    def test_rotation_and_blacklist_are_enabled(self):
        from django.conf import settings

        self.assertTrue(settings.SIMPLE_JWT["ROTATE_REFRESH_TOKENS"])
        self.assertTrue(settings.SIMPLE_JWT["BLACKLIST_AFTER_ROTATION"])
        self.assertIn("rest_framework_simplejwt.token_blacklist", settings.INSTALLED_APPS)


@contextmanager
def tight_rates(**rates):
    cache.clear()
    merged = {**SimpleRateThrottle.THROTTLE_RATES, **rates}
    with mock.patch.object(SimpleRateThrottle, "THROTTLE_RATES", merged):
        yield
    cache.clear()


class SignInThrottleTests(TestCase):
    def setUp(self):
        self.user = make_user("+923000008101")

    def test_wrong_logins_get_429_after_five(self):
        client = APIClient()
        with tight_rates(login="5/min", login_account="100/min"):
            codes = [
                client.post(LOGIN, {"phone_number": self.user.phone_number, "password": "wrong"}).status_code
                for _ in range(10)
            ]
        self.assertEqual(codes[:5], [400] * 5)
        self.assertEqual(codes[5:], [429] * 5)

    def test_one_account_is_protected_across_many_ips(self):
        with tight_rates(login="100/min", login_account="5/min"):
            codes = [
                APIClient(REMOTE_ADDR=f"10.0.0.{index}").post(
                    LOGIN, {"phone_number": "03000008101", "password": "wrong"}
                ).status_code
                for index in range(1, 8)
            ]
        self.assertEqual(codes[:5], [400] * 5)
        self.assertEqual(codes[5:], [429, 429])

    def test_register_and_refresh_are_throttled(self):
        with tight_rates(register="5/min", token_refresh="5/min"):
            client = APIClient()
            register = [
                client.post("/api/accounts/register/", {"phone_number": "bad", "password": "x"}).status_code
                for _ in range(6)
            ]
            refresh = [client.post(REFRESH).status_code for _ in range(6)]
        self.assertEqual(register[-1], 429)
        self.assertNotIn(429, register[:5])
        self.assertEqual(refresh[-1], 429)
        self.assertNotIn(429, refresh[:5])

    def test_retry_after_header(self):
        client = APIClient()
        with tight_rates(login="1/min", login_account="100/min"):
            client.post(LOGIN, {"phone_number": "+923000000000", "password": "x"})
            blocked = client.post(LOGIN, {"phone_number": "+923000000000", "password": "x"})
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked)

    def test_default_rates(self):
        from config.settings import base

        rates = base.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
        for scope in ("login", "login_account", "register", "otp"):
            self.assertEqual(rates[scope], "5/min")
        self.assertEqual(rates["token_refresh"], "10/min")


@contextmanager
def urls_with(**overrides):
    import config.urls

    with override_settings(**overrides):
        clear_url_caches()
        reload(config.urls)
        try:
            yield
        finally:
            clear_url_caches()
    reload(config.urls)
    clear_url_caches()


class AdminAndDocsExposureTests(TestCase):
    def test_admin_on_secret_path(self):
        with urls_with(ADMIN_URL="api/control-x7k2/"):
            client = APIClient()
            self.assertEqual(client.get("/admin/").status_code, 404)
            self.assertEqual(client.get("/api/control-x7k2/").status_code, 302)  # to its login page

    def test_admin_on_secret_path_under_admin(self):
        with urls_with(ADMIN_URL="admin/mhtalk-x7k2/"):
            client = APIClient()
            self.assertEqual(client.get("/admin/").status_code, 404)
            self.assertEqual(client.get("/admin/login/").status_code, 404)
            self.assertEqual(client.get("/admin/mhtalk-x7k2/").status_code, 302)  # to its login page

    def test_admin_can_be_switched_off(self):
        with urls_with(ADMIN_URL=""):
            self.assertEqual(APIClient().get("/admin/").status_code, 404)

    def test_admin_ip_allow_list(self):
        with urls_with(ADMIN_URL="api/control-x7k2/", ADMIN_ALLOWED_IPS=["203.0.113.0/24"]):
            self.assertEqual(APIClient(REMOTE_ADDR="198.51.100.7").get("/api/control-x7k2/").status_code, 404)
            self.assertEqual(APIClient(REMOTE_ADDR="203.0.113.9").get("/api/control-x7k2/").status_code, 302)
            # The rest of the API is not affected.
            self.assertEqual(APIClient(REMOTE_ADDR="198.51.100.7").get("/api/health/").status_code, 200)

    def test_docs_disabled(self):
        with urls_with(API_DOCS_ENABLED=False):
            for url in ("/api/docs/", "/api/schema/", "/api/redoc/"):
                self.assertEqual(APIClient().get(url).status_code, 404, url)

    def test_docs_staff_only_when_enabled_in_production(self):
        with urls_with(API_DOCS_ENABLED=True, DEBUG=False):
            self.assertIn(APIClient().get("/api/schema/").status_code, (401, 403))
            regular = APIClient()
            regular.force_authenticate(make_user("+923000008201"))
            self.assertEqual(regular.get("/api/docs/").status_code, 403)
            staff = APIClient()
            staff.force_authenticate(make_user("+923000008202", is_staff=True))
            self.assertEqual(staff.get("/api/docs/").status_code, 200)

    def test_production_defaults_hide_admin_and_docs(self):
        import os
        import subprocess
        import sys

        code = (
            "import django, os;"
            "os.environ['DJANGO_SETTINGS_MODULE']='config.settings.production';"
            "django.setup();"
            "from django.conf import settings as s;"
            "print(repr(s.ADMIN_URL), s.API_DOCS_ENABLED, s.SECURE_HSTS_INCLUDE_SUBDOMAINS, s.SECURE_HSTS_SECONDS,"
            " s.AUTH_REFRESH_COOKIE['SECURE'], s.REST_FRAMEWORK['NUM_PROXIES'])"
        )
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("ADMIN_", "API_DOCS", "SECURE_HSTS", "AUTH_COOKIE", "NUM_PROXIES", "DJANGO_SETTINGS"))
        }
        env.update({"SECRET_KEY": "x", "DB_PASSWORD": "x", "ALLOWED_HOSTS": "example.com"})
        output = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True).stdout
        self.assertEqual(output.split(), ["''", "False", "True", "31536000", "True", "1"])


class SecurityHeaderTests(TestCase):
    def test_api_responses_carry_csp_and_frame_denial(self):
        response = APIClient().get("/api/health/")
        csp = response["Content-Security-Policy"]
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe-inline' ;", csp)
        self.assertNotRegex(csp, r"script-src[^;]*unsafe-inline")
        self.assertEqual(response["X-Frame-Options"], "DENY")

    def test_health_endpoint_is_public(self):
        response = APIClient().get("/api/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")
