"""
Brute-force protection for the sign-in endpoints.

Counters live in the shared cache (Redis in production), so a limit holds
across every server process. Rates come from settings
(``REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]``) and can be tuned per
environment with THROTTLE_LOGIN, THROTTLE_REGISTER, THROTTLE_TOKEN_REFRESH...

* ``login``          per client IP     (default 5/min)
* ``login_account``  per phone number  (default 5/min) - stops one account
                     being guessed from many IPs
* ``register``       per client IP     (default 5/min)
* ``token_refresh``  per client IP     (default 10/min; several open tabs
                     refresh on their own, so a little more room)
* ``otp``            reserved for an OTP/verification endpoint (default 5/min)

Over the limit the API answers 429 with a ``Retry-After`` header.
"""

from rest_framework.throttling import SimpleRateThrottle

from .utils import normalize_phone_variants


class ScopedIPThrottle(SimpleRateThrottle):
    """A fixed-scope throttle keyed by the client IP (anonymous or not)."""

    scope = None

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class LoginRateThrottle(ScopedIPThrottle):
    scope = "login"


class RegisterRateThrottle(ScopedIPThrottle):
    scope = "register"


class TokenRefreshRateThrottle(ScopedIPThrottle):
    scope = "token_refresh"


class OTPRateThrottle(ScopedIPThrottle):
    scope = "otp"


class LoginAccountRateThrottle(SimpleRateThrottle):
    """Keyed by the phone number being signed in to, whatever the IP."""

    scope = "login_account"

    def get_cache_key(self, request, view):
        try:
            raw = request.data.get("phone_number", "")
        except Exception:  # unparsable body: the IP throttle still applies
            return None
        variants = normalize_phone_variants(raw)
        if not variants:
            return None
        return self.cache_format % {"scope": self.scope, "ident": variants[0]}
