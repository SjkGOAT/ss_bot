import base64
import hashlib
import io
import json
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from flask import Flask, jsonify
from werkzeug.exceptions import BadGateway

from dashboard.auth import (
    DEFAULT_CLIENT_ID,
    DEFAULT_REDIRECT_URI,
    DiscordOAuthClient,
    NoRedirect,
    OAuthAuthenticationError,
    register_auth_routes,
)


class Response(io.BytesIO):
    def __init__(self, value, status=200):
        super().__init__(json.dumps(value).encode())
        self.status = status


class DiscordOAuthClientTests(unittest.TestCase):
    def setUp(self):
        self.transport = Mock()
        self.client = DiscordOAuthClient(
            "123", "client-secret", transport=self.transport
        )

    def test_code_exchange_posts_form_with_pkce_and_never_puts_secrets_in_url(self):
        self.transport.return_value = Response({"access_token": "access"})
        result = self.client.exchange_code(
            "authorization-code", DEFAULT_REDIRECT_URI, "pkce-verifier"
        )
        outgoing = self.transport.call_args.args[0]
        form = parse_qs(outgoing.data.decode())
        self.assertEqual(result, {"access_token": "access"})
        self.assertEqual(outgoing.get_method(), "POST")
        self.assertEqual(form["client_secret"], ["client-secret"])
        self.assertEqual(form["code_verifier"], ["pkce-verifier"])
        self.assertEqual(form["redirect_uri"], [DEFAULT_REDIRECT_URI])
        self.assertEqual(form["grant_type"], ["authorization_code"])
        self.assertEqual(
            outgoing.get_header("Content-type"), "application/x-www-form-urlencoded"
        )
        self.assertNotIn("client-secret", outgoing.full_url)
        self.assertEqual(self.transport.call_args.kwargs["timeout"], 10)

    def test_guilds_paginate_with_limit_and_after_until_complete(self):
        first = [{"id": str(i), "permissions": "8"} for i in range(1, 201)]
        self.transport.side_effect = [
            Response(first),
            Response([{"id": "201", "permissions": "0"}]),
        ]
        result = self.client.guilds("access-token")
        self.assertEqual(len(result), 201)
        calls = self.transport.call_args_list
        self.assertEqual(
            parse_qs(urlsplit(calls[0].args[0].full_url).query), {"limit": ["200"]}
        )
        self.assertEqual(
            parse_qs(urlsplit(calls[1].args[0].full_url).query),
            {"limit": ["200"], "after": ["200"]},
        )
        self.assertEqual(
            calls[0].args[0].get_header("Authorization"), "Bearer access-token"
        )
        self.assertNotIn("access-token", calls[0].args[0].full_url)

    def test_nonadvancing_and_malformed_guild_pages_fail_closed(self):
        page = [{"id": str(i)} for i in range(1, 201)]
        self.transport.side_effect = [Response(page), Response(page)]
        with self.assertRaises(BadGateway):
            self.client.guilds("access")
        self.transport.side_effect = None
        self.transport.return_value = Response({"error": "unexpected"})
        with self.assertRaises(BadGateway):
            self.client.guilds("access")

    def test_refresh_and_revoke_use_form_credentials(self):
        self.transport.side_effect = [Response({"access_token": "new"}), Response({})]
        self.client.refresh_token("refresh-secret")
        self.client.revoke("refresh-secret")
        forms = [
            parse_qs(call.args[0].data.decode())
            for call in self.transport.call_args_list
        ]
        self.assertEqual(forms[0]["grant_type"], ["refresh_token"])
        self.assertEqual(forms[1]["token_type_hint"], ["refresh_token"])
        self.assertEqual(forms[1]["token"], ["refresh-secret"])

    def test_http_errors_are_sanitized_and_redirects_are_not_followed(self):
        for status in (400, 401, 403, 429, 500, 302):
            self.transport.side_effect = HTTPError(
                "https://discord.com", status, "secret-upstream-body", {}, None
            )
            expected = (
                OAuthAuthenticationError if status in (400, 401, 403) else BadGateway
            )
            with self.subTest(status=status), self.assertRaises(expected) as error:
                self.client.user("access")
            self.assertNotIn("secret-upstream-body", str(error.exception))
        self.assertIsNone(
            NoRedirect().redirect_request(
                None, None, 302, "", {}, "https://other.example"
            )
        )
        self.transport.side_effect = None
        self.transport.return_value = Response({}, status=302)
        with self.assertRaises(BadGateway):
            self.client.user("access")

    def test_network_and_invalid_json_fail_without_exposing_tokens(self):
        self.transport.side_effect = URLError("sensitive-upstream-description")
        with self.assertRaises(BadGateway) as error:
            self.client.user("access")
        self.assertNotIn("sensitive-upstream-description", str(error.exception))
        self.transport.side_effect = None
        response = Response({})
        response.truncate(0)
        response.write(b"invalid-json")
        response.seek(0)
        self.transport.return_value = response
        with self.assertRaises(BadGateway):
            self.client.user("access")


class DiscordOAuthTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config.update(
            SECRET_KEY="test-signing-secret",
            TESTING=True,
            SERVER_NAME="localhost:5000",
            DISCORD_CLIENT_SECRET="oauth-client-secret",
            DISCORD_CLIENT_ID=DEFAULT_CLIENT_ID,
            DISCORD_REDIRECT_URI=DEFAULT_REDIRECT_URI,
        )
        self.oauth = Mock()
        self.tokens = {
            "access_token": "oauth-access-secret",
            "refresh_token": "oauth-refresh-secret",
            "expires_in": 3600,
            "scope": "identify guilds",
            "token_type": "Bearer",
        }
        self.oauth.exchange_code.return_value = dict(self.tokens)
        self.oauth.refresh_token.return_value = {
            **self.tokens,
            "access_token": "rotated-access",
            "refresh_token": "rotated-refresh",
        }
        self.oauth.user.return_value = {
            "id": "123456789012345678",
            "username": "test-user",
            "global_name": "Test User",
            "avatar": None,
            "discriminator": "0",
        }
        self.oauth.guilds.return_value = [
            {"id": "1", "permissions": "8", "owner": False}
        ]
        self.manager = register_auth_routes(self.app, client=self.oauth)
        self.now = 1700000000
        self.manager.clock = lambda: self.now

        @self.app.get("/api/me")
        def me():
            return jsonify(
                user=self.manager.current_user(), csrf=self.manager.csrf_token()
            )

        @self.app.get("/api/admin")
        def admin():
            return jsonify(guilds=sorted(self.manager.admin_guild_ids()))

        @self.app.post("/api/admin")
        def fresh_admin():
            return jsonify(guilds=sorted(self.manager.admin_guild_ids(force=True)))

        @self.app.post("/api/logout")
        def logout():
            self.manager.logout()
            return jsonify(authenticated=False)

        self.client = self.app.test_client()

    def begin(self):
        response = self.client.get("/login")
        self.assertEqual(response.status_code, 302)
        return parse_qs(urlsplit(response.location).query)

    def login(self):
        params = self.begin()
        response = self.client.get(
            "/callback",
            query_string={"state": params["state"][0], "code": "authorization-code"},
        )
        self.assertEqual(response.location, "/servers")
        return params

    def record(self):
        with self.client.session_transaction() as browser:
            return self.manager._sessions[browser["oauth_session"]]

    def test_login_uses_identify_guild_scopes_pkce_and_default_client(self):
        params = self.login()
        self.assertEqual(params["client_id"], [DEFAULT_CLIENT_ID])
        self.assertEqual(params["scope"], ["identify guilds"])
        self.assertEqual(params["redirect_uri"], [DEFAULT_REDIRECT_URI])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        verifier = self.oauth.exchange_code.call_args.args[2]
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        self.assertEqual(params["code_challenge"], [challenge])
        self.assertGreaterEqual(len(verifier), 43)
        self.assertNotIn("oauth-client-secret", str(params))

    def test_login_canonicalizes_loopback_hostname_before_creating_oauth_state(self):
        response = self.client.get("/login", base_url="http://127.0.0.1:5000")
        self.assertEqual(response.location, "http://localhost:5000/login")
        self.assertFalse(self.manager._pending)
        self.assertNotIn("Set-Cookie", response.headers)
        response = self.client.get("/login", base_url="http://localhost:5000")
        self.assertEqual(urlsplit(response.location).hostname, "discord.com")
        self.assertEqual(len(self.manager._pending), 1)

    def test_untrusted_host_cannot_change_canonical_login_destination(self):
        response = self.client.get("/login", base_url="https://untrusted.example")
        self.assertEqual(response.location, "http://localhost:5000/login")
        self.assertFalse(self.manager._pending)

    def test_malformed_host_cannot_break_canonical_login_or_leak_state(self):
        with self.app.test_request_context(
            "/login", environ_overrides={"HTTP_HOST": "localhost:invalid"}
        ):
            self.assertEqual(
                self.manager.canonical_login_url(), "http://localhost:5000/login"
            )
        self.assertFalse(self.manager._pending)

    def test_default_https_port_does_not_cause_canonical_redirect_loop(self):
        self.manager.redirect_uri = "https://dashboard.example:443/callback"
        with self.app.test_request_context(
            "/login", base_url="https://dashboard.example"
        ):
            self.assertIsNone(self.manager.canonical_login_url())

    def test_missing_configuration_is_validated_before_canonical_redirect(self):
        self.manager.client_secret = ""
        response = self.client.get("/login", base_url="http://127.0.0.1:5000")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("Location", response.headers)

    def test_custom_callback_path_is_registered_and_receives_authorization(self):
        app = Flask("custom-callback")
        app.config.update(
            SECRET_KEY="custom-signing-secret",
            TESTING=True,
            DISCORD_CLIENT_SECRET="client-secret",
            DISCORD_REDIRECT_URI="https://dashboard.example/auth/discord/callback",
        )
        manager = register_auth_routes(app, client=self.oauth)
        client = app.test_client()
        response = client.get("/login", base_url="https://dashboard.example")
        query = parse_qs(urlsplit(response.location).query)
        self.assertEqual(
            query["redirect_uri"], ["https://dashboard.example/auth/discord/callback"]
        )
        response = client.get(
            "/auth/discord/callback",
            base_url="https://dashboard.example",
            query_string={"state": query["state"][0], "code": "code"},
        )
        self.assertEqual(response.location, "/servers")
        with client.session_transaction(
            base_url="https://dashboard.example"
        ) as browser:
            self.assertIn(browser["oauth_session"], manager._sessions)

    def test_reserved_or_malformed_callback_paths_fail_configuration(self):
        for path in (
            "/",
            "/login",
            "/api/guilds/1/settings",
            "/static/image.png",
            "/ssupport.png",
            "/auth/../login",
            "/auth/<path:value>",
        ):
            with self.subTest(path=path):
                self.manager.redirect_uri = "http://localhost:5000" + path
                self.assertEqual(self.client.get("/login").status_code, 503)

    def test_cookie_contains_no_oauth_tokens_or_profile_and_profile_is_sanitized(self):
        self.login()
        with self.client.session_transaction() as browser:
            self.assertEqual(set(browser), {"oauth_session", "_permanent"})
            self.assertNotIn("oauth-access-secret", str(dict(browser)))
            self.assertNotIn("oauth-refresh-secret", str(dict(browser)))
        payload = self.client.get("/api/me").json
        self.assertEqual(
            set(payload["user"]), {"id", "username", "display_name", "avatar_url"}
        )
        self.assertEqual(payload["user"]["display_name"], "Test User")
        self.assertTrue(payload["csrf"])
        self.assertNotIn("secret", json.dumps(payload))

    def test_owner_or_administrator_only_and_cached_reads_expire(self):
        self.login()
        self.oauth.guilds.return_value = [
            {"id": "1", "permissions": "8"},
            {"id": "2", "permissions": "32"},
            {"id": "3", "permissions": "0", "owner": True},
        ]
        self.assertEqual(self.client.get("/api/admin").json["guilds"], ["1", "3"])
        self.oauth.guilds.return_value = []
        self.assertEqual(self.client.get("/api/admin").json["guilds"], ["1", "3"])
        self.assertEqual(self.oauth.guilds.call_count, 1)
        self.now += 31
        self.assertEqual(self.client.get("/api/admin").json["guilds"], [])
        self.assertEqual(self.oauth.guilds.call_count, 2)

    def test_force_rechecks_permissions_and_outage_does_not_return_cached_authority(
        self,
    ):
        self.login()
        self.assertEqual(self.client.get("/api/admin").json["guilds"], ["1"])
        self.oauth.guilds.return_value = []
        self.assertEqual(self.client.post("/api/admin").json["guilds"], [])
        self.oauth.guilds.side_effect = BadGateway("Discord unavailable")
        self.assertEqual(self.client.post("/api/admin").status_code, 502)

    def test_state_is_one_use_expires_and_must_match_browser(self):
        params = self.begin()
        state = params["state"][0]
        self.assertEqual(
            self.client.get(
                "/callback", query_string={"state": "wrong", "code": "code"}
            ).location,
            "/?auth_error=expired",
        )
        self.assertEqual(
            self.client.get(
                "/callback", query_string={"state": state, "code": "code"}
            ).location,
            "/?auth_error=expired",
        )
        self.oauth.exchange_code.assert_not_called()
        params = self.begin()
        self.now += 601
        self.assertEqual(
            self.client.get(
                "/callback", query_string={"state": params["state"][0], "code": "code"}
            ).location,
            "/?auth_error=expired",
        )
        self.assertFalse(self.manager._pending)

    def test_authorization_code_callback_replay_is_rejected(self):
        params = self.login()
        with self.client.session_transaction() as browser:
            browser["oauth_state"] = params["state"][0]
        response = self.client.get(
            "/callback",
            query_string={"state": params["state"][0], "code": "authorization-code"},
        )
        self.assertEqual(response.location, "/?auth_error=expired")
        self.assertEqual(self.oauth.exchange_code.call_count, 1)

    def test_denied_missing_code_and_malformed_unicode_state_do_not_authenticate(self):
        for extra in (
            {"error": "access_denied"},
            {},
            {"state": "\u00e9", "code": "code"},
        ):
            params = self.begin()
            response = self.client.get(
                "/callback", query_string={"state": params["state"][0], **extra}
            )
            self.assertEqual(response.status_code, 302)
            self.assertTrue(response.location.startswith("/?auth_error="))
            self.assertIsNone(self.client.get("/api/me").json["user"])
        self.oauth.exchange_code.assert_not_called()

    def test_missing_secret_is_service_unavailable_and_no_operator_cookie_bypass(self):
        self.manager.client_secret = ""
        response = self.client.get("/login")
        self.assertEqual(response.status_code, 503)
        self.assertIn("DISCORD_CLIENT_SECRET", response.get_data(as_text=True))
        with self.client.session_transaction() as browser:
            browser["authenticated"] = True
            browser["csrf_token"] = "forged-operator-token"
        self.assertIsNone(self.client.get("/api/me").json["user"])
        self.assertEqual(self.client.get("/api/admin").status_code, 401)

    def test_expired_access_token_refreshes_before_permission_request(self):
        self.login()
        self.now += 3601
        self.assertIsNotNone(self.client.get("/api/me").json["user"])
        self.oauth.refresh_token.assert_not_called()
        self.assertEqual(self.client.get("/api/admin").status_code, 200)
        self.oauth.refresh_token.assert_called_once_with("oauth-refresh-secret")
        self.oauth.guilds.assert_called_once_with("rotated-access")
        self.assertEqual(self.record().refresh_token, "rotated-refresh")

    def test_guilds_unauthorized_refreshes_once_then_revocation_invalidates_session(
        self,
    ):
        self.login()
        self.oauth.guilds.side_effect = [
            OAuthAuthenticationError(),
            [{"id": "1", "permissions": "8"}],
        ]
        self.assertEqual(self.client.get("/api/admin").status_code, 200)
        self.assertEqual(self.oauth.guilds.call_count, 2)
        self.oauth.guilds.side_effect = OAuthAuthenticationError()
        self.assertEqual(self.client.post("/api/admin").status_code, 401)
        self.assertIsNone(self.client.get("/api/me").json["user"])
        self.assertFalse(self.manager._sessions)

    def test_refresh_denial_and_absolute_session_expiry_require_new_login(self):
        self.login()
        self.record().access_expires_at = self.now - 1
        self.oauth.refresh_token.side_effect = OAuthAuthenticationError()
        self.assertEqual(self.client.get("/api/admin").status_code, 401)
        self.assertIsNone(self.client.get("/api/me").json["user"])
        self.oauth.refresh_token.side_effect = None
        self.login()
        self.now += 12 * 3600 + 1
        self.assertIsNone(self.client.get("/api/me").json["user"])
        self.assertEqual(self.client.get("/api/admin").status_code, 401)

    def test_logout_clears_server_tokens_cookie_and_revokes_best_effort(self):
        self.login()
        self.oauth.revoke.side_effect = BadGateway("network outage")
        self.assertEqual(self.client.post("/api/logout").status_code, 200)
        self.oauth.revoke.assert_called_once_with("oauth-refresh-secret")
        self.assertFalse(self.manager._sessions)
        self.assertIsNone(self.client.get("/api/me").json["user"])
        with self.client.session_transaction() as browser:
            self.assertFalse(browser)

    def test_callback_failures_never_echo_upstream_secrets(self):
        params = self.begin()
        self.oauth.exchange_code.side_effect = BadGateway(
            "private-token-and-client-secret"
        )
        response = self.client.get(
            "/callback", query_string={"state": params["state"][0], "code": "code"}
        )
        self.assertEqual(response.location, "/?auth_error=unavailable")
        self.assertNotIn("private-token", response.get_data(as_text=True))
        self.assertIsNone(self.client.get("/api/me").json["user"])

    def test_malformed_discord_permissions_never_grant_access(self):
        self.login()
        for permissions in (8, "-8", "NaN", None):
            self.oauth.guilds.return_value = [{"id": "1", "permissions": permissions}]
            self.assertEqual(self.client.post("/api/admin").status_code, 502)


if __name__ == "__main__":
    unittest.main()
