"""Unit tests for the namespace-aware login ``next=`` (flask-campus#57).

Behind campus-gateway the PrefixFix moves ``X-Forwarded-Prefix`` into
SCRIPT_NAME: ``request.path`` is the namespace-stripped path
(``/connect``) while ``url_for`` emits the namespaced login URL
(``/classroom/login``). Building ``next=`` from the bare stripped path
sent the post-login redirect chain to a gateway-root path that 404s —
the live case (2026-12-01): a student opening /classroom/connect
bounced through /classroom/login?next=/connect and landed on
campus.nyjc.app/connect → 404.

The decorators now prefix ``next`` with ``request.script_root`` (empty
on standalone deployments → no behavior change there). The tests drive
the real PrefixFix middleware the way the gateway does.
"""

import unittest
from urllib.parse import parse_qs, urlsplit

import flask

from campus.flask_campus.login_manager import OAuthLoginManager
from campus.flask_campus.prefix import PrefixFix


class TestLoginNextNamespace(unittest.TestCase):
    """Signed-out redirects keep the gateway namespace in ``next=``."""

    def setUp(self):
        self.app = flask.Flask(__name__)
        self.app.secret_key = "test-secret"
        self.app.wsgi_app = PrefixFix(self.app.wsgi_app)
        self.app.add_url_rule("/login", "auth.login", lambda: "")
        self.manager = OAuthLoginManager(campus_client=object())

    def _get_signed_out(self, path, prefix="/classroom"):
        """Request ``path`` through PrefixFix anonymously; return the
        302 response (the login redirect with its next=)."""
        client = self.app.test_client()
        environ_overrides = {
            "PATH_INFO": prefix + path if prefix else path,
            "HTTP_X_FORWARDED_PREFIX": prefix,
        }
        return client.get(prefix + path, environ_overrides=environ_overrides)

    def _next_value(self, location):
        return parse_qs(urlsplit(location).query).get("next", [""])[0]

    def test_login_required_keeps_namespace_in_next(self):
        @self.manager.login_required
        def connect():
            return ""

        self.app.add_url_rule("/connect", "connect", connect)
        response = self._get_signed_out("/connect")
        self.assertEqual(response.status_code, 302)
        location = response.headers["Location"]
        self.assertTrue(location.startswith("/classroom/login"), location)
        self.assertEqual(self._next_value(location), "/classroom/connect")

    def test_login_required_standalone_has_no_prefix(self):
        """No X-Forwarded-Prefix → next= unchanged (origin deployments)."""

        @self.manager.login_required
        def connect():
            return ""

        self.app.add_url_rule("/connect2", "connect2", connect)
        client = self.app.test_client()
        response = client.get("/connect2")
        self.assertEqual(response.status_code, 302)
        location = response.headers["Location"]
        self.assertTrue(location.startswith("/login"), location)
        self.assertEqual(self._next_value(location), "/connect2")

    def test_circle_member_required_keeps_namespace_in_next(self):
        """The signed-out branch of the circle gate prefixes next= too
        (membership lookup never runs for unknown users)."""

        @self.manager.circle_member_required("assignments.admin")
        def dashboard():
            return ""

        self.app.add_url_rule("/dashboard", "dashboard", dashboard)
        response = self._get_signed_out("/dashboard")
        self.assertEqual(response.status_code, 302)
        location = response.headers["Location"]
        self.assertTrue(location.startswith("/classroom/login"), location)
        self.assertEqual(self._next_value(location), "/classroom/dashboard")


if __name__ == "__main__":
    unittest.main(verbosity=2)
