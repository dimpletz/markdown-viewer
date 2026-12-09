"""Per-launch authentication for the Electron desktop client.

The desktop window is loaded from ``file://``. The session cookie is ``SameSite=Strict``, so the
browser never sends it with requests to the ``http://localhost`` backend and the normal
double-submit CSRF check cannot succeed. Instead of weakening the cookie or exempting routes, the
launcher generates a random token, shares it with the backend and the Electron main process only
(``MARKDOWN_VIEWER_DESKTOP_TOKEN``), and the main process adds it as a request header. Requests that
carry a valid token are authenticated by it; every other request goes through the unchanged CSRF
check, so browser mode behaves exactly as before.
"""

import hmac
import os
import secrets
from typing import Optional

from flask import abort, current_app, g, request
from flask_wtf.csrf import CSRFProtect  # type: ignore[import-untyped]

DESKTOP_ENV_VAR = "MARKDOWN_VIEWER_DESKTOP_TOKEN"
DESKTOP_HEADER = "X-MDV-Desktop-Token"
MIN_TOKEN_LENGTH = 32


def generate_desktop_token() -> str:
    """Return a new cryptographically secure token (256 bits, URL-safe)."""
    return secrets.token_urlsafe(32)


def token_from_environment() -> Optional[str]:
    """Return the configured desktop token, or None when desktop mode is not enabled."""
    token = os.environ.get(DESKTOP_ENV_VAR, "")
    return token if len(token) >= MIN_TOKEN_LENGTH else None


class DesktopCSRFProtect(CSRFProtect):
    """CSRF protection that also accepts the per-launch desktop token."""

    def init_app(self, app):
        super().init_app(app)
        app.config.setdefault("DESKTOP_TOKEN", token_from_environment())

    def protect(self, *args, **kwargs):
        # Flask-WTF 1.3 passes `apply_exemptions`; older releases take no arguments.
        supplied = request.headers.get(DESKTOP_HEADER)
        if supplied is None or request.method not in current_app.config["WTF_CSRF_METHODS"]:
            super().protect(*args, **kwargs)
            return

        expected = current_app.config.get("DESKTOP_TOKEN")
        # A token is rejected outright (not downgraded to the CSRF check) when it is wrong or
        # when desktop mode is not enabled, so guessing attempts are visible as 403s.
        if not expected or not hmac.compare_digest(supplied.encode(), expected.encode()):
            abort(403, description="Invalid desktop authentication")
        g.csrf_valid = True
        g.desktop_authenticated = True
