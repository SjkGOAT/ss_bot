import os
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from flask import jsonify, request

from cogs.welcome_settings import WelcomeSettingsStore
from dashboard.app import create_app


class DashboardProxyTests(unittest.TestCase):
    def app(self, trust=None):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        oauth = Mock()
        oauth.exchange_code.return_value = {
            "access_token": "test-access",
            "refresh_token": "test-refresh",
            "expires_in": 3600,
            "scope": "identify guilds",
            "token_type": "Bearer",
        }
        oauth.user.return_value = {
            "id": "123456789012345678",
            "username": "test-user",
            "avatar": None,
        }
        with patch.dict(
            "os.environ",
            {
                "DISCORD_CLIENT_SECRET": "test-client-secret",
                "DISCORD_REDIRECT_URI": "https://dashboard.example/auth/callback",
                "SS_BOT_SETTINGS_DATABASE": ":memory:",
                "SS_DASHBOARD_SECURE_COOKIE": "0",
            },
        ):
            if trust is None:
                os.environ.pop("SS_DASHBOARD_TRUST_PROXY", None)
            else:
                os.environ["SS_DASHBOARD_TRUST_PROXY"] = trust
            app = create_app(
                store=WelcomeSettingsStore(directory.name), oauth_client=oauth
            )
        app.config["TESTING"] = True

        @app.get("/_proxy-test")
        def proxy_info():
            return jsonify(
                scheme=request.scheme,
                host=request.host,
                remote_addr=request.remote_addr,
                script_root=request.script_root,
            )

        return app

    def test_forwarded_headers_are_ignored_by_default(self):
        client = self.app().test_client()
        response = client.get(
            "/login",
            base_url="http://127.0.0.1:5000",
            headers={
                "X-Forwarded-Proto": "https",
                "X-Forwarded-Host": "dashboard.example",
            },
        )
        self.assertEqual(response.location, "https://dashboard.example/login")
        self.assertNotIn("Set-Cookie", response.headers)
        response = client.get(
            "/_proxy-test",
            base_url="http://127.0.0.1:5000",
            headers={
                "X-Forwarded-Proto": "https",
                "X-Forwarded-Host": "attacker.example",
            },
        )
        self.assertEqual(response.json["scheme"], "http")
        self.assertEqual(response.json["host"], "127.0.0.1:5000")

    def test_opt_in_trusts_exactly_one_host_proto_hop_and_no_other_values(self):
        client = self.app("1").test_client()
        response = client.get(
            "/_proxy-test",
            base_url="http://127.0.0.1:5000",
            headers={
                "X-Forwarded-Proto": "untrusted, https",
                "X-Forwarded-Host": "attacker.example, dashboard.example",
                "X-Forwarded-For": "192.0.2.50",
                "X-Forwarded-Port": "9443",
                "X-Forwarded-Prefix": "/untrusted",
            },
            environ_overrides={"REMOTE_ADDR": "127.0.0.2"},
        )
        self.assertEqual(
            response.json,
            {
                "scheme": "https",
                "host": "dashboard.example",
                "remote_addr": "127.0.0.2",
                "script_root": "",
            },
        )

    def test_oauth_login_and_custom_callback_work_behind_tls_terminating_proxy(self):
        app = self.app("1")
        client = app.test_client()
        headers = {
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "dashboard.example",
        }
        response = client.get(
            "/login", base_url="http://127.0.0.1:5000", headers=headers
        )
        query = parse_qs(urlsplit(response.location).query)
        self.assertEqual(urlsplit(response.location).hostname, "discord.com")
        self.assertEqual(
            query["redirect_uri"], ["https://dashboard.example/auth/callback"]
        )
        self.assertIn("Secure", response.headers["Set-Cookie"])
        response = client.get(
            "/auth/callback",
            base_url="http://127.0.0.1:5000",
            query_string={"state": query["state"][0], "code": "test-code"},
            headers=headers,
        )
        self.assertEqual(response.location, "/servers")
        response = client.get(
            "/api/session", base_url="http://127.0.0.1:5000", headers=headers
        )
        self.assertTrue(response.json["authenticated"])
        self.assertEqual(response.json["user"]["id"], "123456789012345678")
        response = client.post(
            "/api/logout",
            base_url="http://127.0.0.1:5000",
            json={},
            headers={
                **headers,
                "Origin": "https://dashboard.example",
                "X-CSRF-Token": response.json["csrf_token"],
            },
        )
        self.assertEqual(response.status_code, 200)

    def test_only_explicit_one_enables_forwarded_header_trust(self):
        for value in ("0", "true", "yes", ""):
            with self.subTest(value=value):
                client = self.app(value).test_client()
                response = client.get(
                    "/login",
                    base_url="http://127.0.0.1:5000",
                    headers={
                        "X-Forwarded-Proto": "https",
                        "X-Forwarded-Host": "dashboard.example",
                    },
                )
                self.assertEqual(response.location, "https://dashboard.example/login")


if __name__ == "__main__":
    unittest.main()
