import asyncio
import copy
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import parse_qs, urlsplit

import discord

from cogs.join_and_leave import JoinLeave
from cogs.welcome_settings import WelcomeSettingsStore
from dashboard.app import create_app


class FakeDiscordOAuth:
    def __init__(self):
        self.memberships = [
            {"id": "1", "name": "Community", "permissions": "8", "owner": False},
            {"id": "2", "name": "Bot absent", "permissions": "8", "owner": False},
        ]
        self.revoke = Mock()

    def exchange_code(self, code, redirect_uri, verifier):
        return {
            "access_token": "oauth-access",
            "refresh_token": "oauth-refresh",
            "expires_in": 3600,
            "token_type": "Bearer",
            "scope": "identify guilds",
        }

    def refresh_token(self, token):
        return self.exchange_code(None, None, None)

    def user(self, token):
        return {
            "id": "999",
            "username": "administrator",
            "global_name": "Server admin",
            "avatar": None,
        }

    def guilds(self, token):
        return copy.deepcopy(self.memberships)


class FakeRole:
    def __init__(self, role_id, name, position, administrator=False):
        self.id = role_id
        self.name = name
        self.position = position
        self.managed = False
        self.color = discord.Color(0x5865F2)
        self.permissions = discord.Permissions(administrator=administrator)

    def is_default(self):
        return self.id == 1

    def __lt__(self, other):
        return self.position < other.position

    def __ge__(self, other):
        return self.position >= other.position


class LoopBot:
    def __init__(self, guild, store):
        self.guilds = [guild]
        self.user = guild.me
        self.online = True
        self.is_owner = AsyncMock(return_value=True)
        self.welcome_store = store
        self.loop = asyncio.new_event_loop()
        self.cog = JoinLeave(self, store=store)
        self.started = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        if not self.started.wait(timeout=3):
            raise RuntimeError("The test event loop failed to start.")

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.call_soon(self.started.set)
        self.loop.run_forever()

    def is_ready(self):
        return self.online

    def get_guild(self, guild_id):
        if threading.current_thread() is not self.thread:
            raise AssertionError("Discord guild access must run on its event loop.")
        return next((guild for guild in self.guilds if guild.id == guild_id), None)

    def get_cog(self, name):
        if threading.current_thread() is not self.thread:
            raise AssertionError("Discord cog access must run on its event loop.")
        return self.cog if name == "JoinLeave" else None

    def close(self):
        shutdown = asyncio.run_coroutine_threadsafe(
            self.loop.shutdown_default_executor(), self.loop
        )
        shutdown.result(timeout=3)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=3)
        self.loop.close()


class DashboardConfigurationTests(unittest.TestCase):
    def test_https_callback_always_uses_secure_session_cookie(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(
                "os.environ",
                {
                    "DISCORD_CLIENT_SECRET": "test-client-secret",
                    "DISCORD_REDIRECT_URI": "https://dashboard.example/callback",
                    "SS_DASHBOARD_SECURE_COOKIE": "0",
                },
            ),
        ):
            app = create_app(
                store=WelcomeSettingsStore(directory), oauth_client=FakeDiscordOAuth()
            )
            self.assertTrue(app.config["SESSION_COOKIE_SECURE"])
            response = app.test_client().get(
                "/login", base_url="https://dashboard.example"
            )
            self.assertEqual(response.status_code, 302)
            cookie = response.headers["Set-Cookie"]
            self.assertIn("Secure", cookie)
            self.assertIn("HttpOnly", cookie)
            self.assertIn("SameSite=Lax", cookie)

    def test_local_callback_supports_http_and_reports_missing_secret(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(
                "os.environ",
                {
                    "DISCORD_CLIENT_SECRET": "",
                    "DISCORD_REDIRECT_URI": "http://localhost:5000/callback",
                    "SS_DASHBOARD_SECURE_COOKIE": "0",
                },
            ),
        ):
            app = create_app(store=WelcomeSettingsStore(directory))
            self.assertFalse(app.config["SESSION_COOKIE_SECURE"])
            response = app.test_client().get("/login")
            self.assertEqual(response.status_code, 503)
            self.assertTrue(response.content_type.startswith("text/html"))
            self.assertIn(b"DISCORD_CLIENT_SECRET", response.data)
            self.assertIn(b"Sign in with Discord", response.data)


class DashboardTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(
            "os.environ",
            {
                "DISCORD_CLIENT_SECRET": "test-client-secret",
                "DISCORD_REDIRECT_URI": "http://localhost:5000/callback",
            },
        )
        environment.start()
        self.addCleanup(environment.stop)
        self.oauth_client = FakeDiscordOAuth()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = WelcomeSettingsStore(self.directory.name)
        self.role = FakeRole(2, "Member", 1)
        top_role = FakeRole(3, "Bot", 3)
        admin_role = FakeRole(4, "Administrator", 2, administrator=True)
        self.member = SimpleNamespace(
            id=42,
            name="SSupport",
            display_name="SSupport",
            bot=True,
            display_avatar=SimpleNamespace(
                url="https://cdn.discordapp.com/embed/avatars/0.png"
            ),
            guild_permissions=discord.Permissions(manage_roles=True),
            top_role=top_role,
        )
        self.channel = Mock(spec=discord.TextChannel)
        self.channel.id = 10
        self.channel.name = "arrivals"
        self.channel.category = SimpleNamespace(name="Community")
        self.permissions = discord.Permissions(
            view_channel=True, send_messages=True, embed_links=True
        )
        self.channel.permissions_for.return_value = self.permissions
        self.channel.send = AsyncMock(
            return_value=SimpleNamespace(
                jump_url="https://discord.com/channels/1/10/100"
            )
        )
        self.blocked_channel = Mock(spec=discord.TextChannel)
        self.blocked_channel.id = 11
        self.blocked_channel.name = "staff"
        self.blocked_channel.category = None
        self.blocked_channel.permissions_for.return_value = discord.Permissions(
            view_channel=True
        )
        channels = {10: self.channel, 11: self.blocked_channel}
        roles = {
            role.id: role
            for role in (FakeRole(1, "@everyone", 0), self.role, admin_role, top_role)
        }
        self.guild = SimpleNamespace(
            id=1,
            name="Community",
            icon=None,
            member_count=53,
            me=self.member,
            text_channels=list(channels.values()),
            roles=list(roles.values()),
            get_channel=channels.get,
            get_role=roles.get,
        )
        self.member.guild = self.guild
        self.bot = LoopBot(self.guild, self.store)
        self.addCleanup(self.bot.close)
        self.app = create_app(
            bot=self.bot, store=self.store, oauth_client=self.oauth_client
        )
        self.app.config["TESTING"] = True
        self.app.config["SERVER_NAME"] = "localhost:5000"
        self.client = self.app.test_client()

    def login(self):
        response = self.client.get("/login")
        self.assertEqual(response.status_code, 302)
        state = parse_qs(urlsplit(response.location).query)["state"][0]
        response = self.client.get(
            "/callback", query_string={"state": state, "code": "discord-code"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/servers")
        response = self.client.get("/api/session")
        self.assertEqual(response.status_code, 200)
        self.csrf = {"X-CSRF-Token": response.json["csrf_token"]}
        return response.json

    def payload(self):
        saved = self.store.get(1)
        return {"revision": saved.pop("revision"), "settings": saved}

    def save(self, payload):
        return self.client.put(
            "/api/guilds/1/settings", json=payload, headers=self.csrf
        )

    def test_session_requires_login_and_csrf_and_logout_revokes_access(self):
        self.assertFalse(self.client.get("/api/session").json["authenticated"])
        self.assertEqual(self.client.get("/api/guilds").status_code, 401)
        session = self.login()
        self.assertTrue(session["bot"]["online"])
        self.assertTrue(session["authenticated"])
        self.assertEqual(self.client.post("/api/logout").status_code, 403)
        self.assertEqual(
            self.client.post("/api/logout", headers={"X-CSRF-Token": "é"}).status_code,
            403,
        )
        self.assertEqual(
            self.client.post("/api/logout", headers=self.csrf).status_code, 200
        )
        self.assertEqual(self.client.get("/api/guilds").status_code, 401)

    def test_token_login_removed_and_oauth_requires_matching_state(self):
        response = self.client.post("/api/login", json={"token": "operator-test-token"})
        self.assertEqual(response.status_code, 404)
        self.client.get("/login")
        response = self.client.get(
            "/callback", query_string={"state": "wrong", "code": "discord-code"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("auth_error=expired", response.location)
        self.assertFalse(self.client.get("/api/session").json["authenticated"])

    def test_server_list_intersects_administrator_permissions_and_bot_presence(self):
        self.oauth_client.memberships = [
            {"id": "2", "permissions": "8"},
            {"id": "1", "permissions": "32"},
        ]
        self.login()
        self.assertEqual(self.client.get("/api/guilds").json["guilds"], [])
        self.oauth_client.memberships[1].update(owner=True)
        self.assertEqual(
            [guild["id"] for guild in self.client.get("/api/guilds").json["guilds"]],
            ["1"],
        )

    def test_server_picker_lists_every_membership_without_granting_permissions(self):
        self.oauth_client.memberships = [
            {"id": "1", "name": "Installed", "permissions": "8"},
            {"id": "2", "name": "Needs invite", "permissions": "8"},
            {"id": "3", "name": "Member only", "permissions": "32"},
            {"id": "4", "name": "Owned server", "permissions": "0", "owner": True},
        ]
        self.assertEqual(self.client.get("/api/servers").status_code, 401)
        self.login()
        response = self.client.get("/api/servers")
        self.assertEqual(response.status_code, 200)
        guilds = {guild["id"]: guild for guild in response.json["guilds"]}
        self.assertEqual(set(guilds), {"1", "2", "3", "4"})
        self.assertTrue(guilds["1"]["bot_installed"])
        self.assertTrue(guilds["1"]["can_manage"])
        self.assertEqual(guilds["1"]["member_count"], 53)
        self.assertFalse(guilds["2"]["bot_installed"])
        self.assertIsNone(guilds["2"]["member_count"])
        self.assertFalse(guilds["3"]["can_manage"])
        self.assertTrue(guilds["4"]["can_manage"])
        self.assertEqual(response.json["user"]["id"], "999")
        self.assertEqual(response.json["csrf_token"], self.csrf["X-CSRF-Token"])
        self.assertEqual(self.client.get("/api/guilds/3/settings").status_code, 403)

    def test_dashboard_requires_an_explicit_authorized_server_selection(self):
        self.assertEqual(self.client.get("/servers").location, "/login")
        self.login()
        for query in ("", "?guild_id=invalid", "?guild_id=999"):
            response = self.client.get("/dashboard" + query)
            self.assertEqual(response.location, "/servers")
        self.assertEqual(self.client.get("/dashboard?guild_id=1").status_code, 200)

    def test_server_picker_offline_state_does_not_offer_false_invites(self):
        self.login()
        self.bot.online = False
        response = self.client.get("/api/servers")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("guilds", response.json)

    def test_server_picker_sanitizes_discord_icon_urls_and_returns_fresh_memberships(
        self,
    ):
        self.oauth_client.memberships[0]["icon"] = 'bad-icon" onerror="alert(1)'
        self.login()
        response = self.client.get("/api/servers")
        self.assertIsNone(response.json["guilds"][0]["icon_url"])
        self.oauth_client.memberships = [
            {"id": "2", "name": "Only remaining", "permissions": "0"}
        ]
        response = self.client.get("/api/servers")
        self.assertEqual([guild["id"] for guild in response.json["guilds"]], ["2"])
        self.assertFalse(response.json["guilds"][0]["can_manage"])
        self.assertEqual(self.client.get("/dashboard?guild_id=1").location, "/servers")

    def test_every_guild_api_checks_administrator_access_and_revocation(self):
        self.login()
        self.oauth_client.memberships = [
            {"id": "1", "permissions": "32", "owner": False}
        ]
        for suffix in ("settings", "general", "security", "tickets"):
            response = self.client.put(
                f"/api/guilds/1/{suffix}", json={}, headers=self.csrf
            )
            self.assertEqual(response.status_code, 403, suffix)
        self.assertEqual(
            self.client.post(
                "/api/guilds/1/test", json={"event": "welcome"}, headers=self.csrf
            ).status_code,
            403,
        )
        self.assertEqual(self.client.get("/api/guilds/1/settings").status_code, 403)
        self.channel.send.assert_not_awaited()

    def test_metadata_comes_from_connected_guild_and_permission_state(self):
        self.login()
        guilds = self.client.get("/api/guilds").json["guilds"]
        self.assertEqual(
            guilds,
            [{"id": "1", "name": "Community", "icon_url": None, "member_count": 53}],
        )
        response = self.client.get("/api/guilds/1/settings")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["channels"][0]["category"], "Community")
        self.assertTrue(response.json["channels"][0]["can_send"])
        self.assertFalse(response.json["channels"][1]["can_send"])
        role_state = {role["id"]: role["assignable"] for role in response.json["roles"]}
        self.assertEqual(role_state, {"3": False, "4": False, "2": True})
        self.assertIn("user", response.json["placeholders"])
        self.assertEqual(response.json["settings"], self.store.get(1))

    def test_saves_persist_and_test_send_uses_latest_saved_template(self):
        self.login()
        payload = self.payload()
        payload["settings"]["welcome"].update(
            enabled=True, channel_id="10", content="Hello {user} in {server}!"
        )
        response = self.save(payload)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertNotEqual(response.json["settings"]["revision"], payload["revision"])
        reopened = WelcomeSettingsStore(self.directory.name)
        self.assertEqual(reopened.get(1), response.json["settings"])
        external = reopened.get(1)
        external["welcome"]["content"] = "Fresh message for {user} in {server}!"
        reopened.save(1, external, expected_revision=external["revision"])
        response = self.client.post(
            "/api/guilds/1/test", json={"event": "welcome"}, headers=self.csrf
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(
            response.json["message_url"], "https://discord.com/channels/1/10/100"
        )
        self.channel.send.assert_awaited_once()
        sent = self.channel.send.call_args.kwargs
        self.assertEqual(sent["content"], "Fresh message for <@42> in Community!")
        self.assertFalse(sent["allowed_mentions"].everyone)
        self.assertFalse(sent["allowed_mentions"].roles)
        self.assertEqual(
            self.client.get("/api/guilds/1/settings").json["settings"], reopened.get(1)
        )

    def test_stale_revision_never_overwrites_another_editor(self):
        self.login()
        stale = self.payload()
        newer = copy.deepcopy(stale["settings"])
        newer["welcome"]["content"] = "Saved by another editor"
        self.store.save(1, newer)
        stale["settings"]["welcome"]["content"] = "Stale browser edit"
        self.assertEqual(self.save(stale).status_code, 409)
        self.assertEqual(
            self.store.get(1)["welcome"]["content"], "Saved by another editor"
        )

    def test_schema_valid_unicode_templates_fit_http_body_limit(self):
        self.login()
        payload = self.payload()
        for event in ("welcome", "leave"):
            payload["settings"][event].update(
                enabled=True, channel_id="10", content="🌿" * 2000
            )
            payload["settings"][event]["embed"].update(
                enabled=True, description="🌿" * 4096
            )
        response = self.save(payload)
        self.assertEqual(response.status_code, 200, response.json)
        for event in ("welcome", "leave"):
            self.assertEqual(self.store.get(1)[event]["content"], "🌿" * 2000)
            self.assertEqual(
                self.store.get(1)[event]["embed"]["description"], "🌿" * 4096
            )

    def test_invalid_templates_channels_and_roles_never_persist(self):
        self.login()
        original = self.store.get(1)
        invalid = self.payload()
        invalid["settings"]["welcome"]["content"] = "Hi {unknown_token}"
        self.assertEqual(self.save(invalid).status_code, 400)
        for channel_id in ("999", "11"):
            invalid = self.payload()
            invalid["settings"]["welcome"].update(enabled=True, channel_id=channel_id)
            self.assertEqual(self.save(invalid).status_code, 400)
        invalid = self.payload()
        invalid["settings"]["welcome"].update(
            enabled=True, channel_id="10", role_ids=["4"]
        )
        self.assertEqual(self.save(invalid).status_code, 400)
        self.assertEqual(self.store.get(1), original)
        self.channel.send.assert_not_awaited()

    def test_can_disable_messages_after_destination_is_removed(self):
        self.login()
        saved = self.payload()["settings"]
        saved["welcome"].update(
            enabled=True, channel_id="999", dm_enabled=True, role_ids=["999"]
        )
        self.store.save(1, saved)
        payload = self.payload()
        payload["settings"]["welcome"]["enabled"] = False
        response = self.save(payload)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertFalse(self.store.get(1)["welcome"]["enabled"])

    def test_unknown_guild_cannot_read_write_or_send(self):
        self.login()
        self.assertEqual(self.client.get("/api/guilds/2/settings").status_code, 404)
        response = self.client.put(
            "/api/guilds/2/settings", json=self.payload(), headers=self.csrf
        )
        self.assertEqual(response.status_code, 404)
        response = self.client.post(
            "/api/guilds/2/test", json={"event": "welcome"}, headers=self.csrf
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse((Path(self.directory.name) / "2.json").exists())
        self.channel.send.assert_not_awaited()

    def test_invalid_requests_are_explicit_and_leave_settings_unchanged(self):
        self.login()
        original = self.store.get(1)
        self.assertEqual(self.save({"settings": original}).status_code, 400)
        self.assertEqual(
            self.client.put(
                "/api/guilds/1/settings", data="oops", headers=self.csrf
            ).status_code,
            415,
        )
        response = self.client.post(
            "/api/guilds/1/test", json={"event": "other"}, headers=self.csrf
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.store.get(1), original)

    def test_offline_state_returns_unavailable_instead_of_fake_servers(self):
        self.login()
        self.bot.online = False
        self.assertFalse(self.client.get("/api/session").json["bot"]["online"])
        self.assertEqual(self.client.get("/api/guilds").status_code, 503)
        self.assertEqual(self.client.get("/api/guilds/1/settings").status_code, 503)
        self.assertEqual(self.save(self.payload()).status_code, 503)
        response = self.client.post(
            "/api/guilds/1/test", json={"event": "welcome"}, headers=self.csrf
        )
        self.assertEqual(response.status_code, 503)
        self.channel.send.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
