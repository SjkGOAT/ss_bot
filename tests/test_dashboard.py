import asyncio
import copy
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

import discord

from cogs.join_and_leave import JoinLeave
from cogs.welcome_settings import WelcomeSettingsStore
from dashboard.app import create_app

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
        shutdown = asyncio.run_coroutine_threadsafe(self.loop.shutdown_default_executor(), self.loop)
        shutdown.result(timeout=3)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=3)
        self.loop.close()

class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = WelcomeSettingsStore(self.directory.name)
        self.role = FakeRole(2, "Member", 1)
        top_role = FakeRole(3, "Bot", 3)
        admin_role = FakeRole(4, "Administrator", 2, administrator=True)
        self.member = SimpleNamespace(
            id=42, name="SSupport", display_name="SSupport", bot=True,
            display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/embed/avatars/0.png"),
            guild_permissions=discord.Permissions(manage_roles=True), top_role=top_role,
        )
        self.channel = Mock(spec=discord.TextChannel)
        self.channel.id = 10
        self.channel.name = "arrivals"
        self.channel.category = SimpleNamespace(name="Community")
        self.permissions = discord.Permissions(view_channel=True, send_messages=True, embed_links=True)
        self.channel.permissions_for.return_value = self.permissions
        self.channel.send = AsyncMock(return_value=SimpleNamespace(jump_url="https://discord.com/channels/1/10/100"))
        self.blocked_channel = Mock(spec=discord.TextChannel)
        self.blocked_channel.id = 11
        self.blocked_channel.name = "staff"
        self.blocked_channel.category = None
        self.blocked_channel.permissions_for.return_value = discord.Permissions(view_channel=True)
        channels = {10: self.channel, 11: self.blocked_channel}
        roles = {role.id: role for role in (FakeRole(1, "@everyone", 0), self.role, admin_role, top_role)}
        self.guild = SimpleNamespace(
            id=1, name="Community", icon=None, member_count=53, me=self.member,
            text_channels=list(channels.values()), roles=list(roles.values()),
            get_channel=channels.get, get_role=roles.get,
        )
        self.member.guild = self.guild
        self.bot = LoopBot(self.guild, self.store)
        self.addCleanup(self.bot.close)
        self.app = create_app(bot=self.bot, store=self.store, access_token="operator-test-token")
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def login(self):
        response = self.client.post("/api/login", json={"token": "operator-test-token"})
        self.assertEqual(response.status_code, 200)
        self.csrf = {"X-CSRF-Token": response.json["csrf_token"]}
        return response.json

    def payload(self):
        saved = self.store.get(1)
        return {"revision": saved.pop("revision"), "settings": saved}

    def save(self, payload):
        return self.client.put("/api/guilds/1/settings", json=payload, headers=self.csrf)

    def test_session_requires_login_and_csrf_and_logout_revokes_access(self):
        self.assertFalse(self.client.get("/api/session").json["authenticated"])
        self.assertEqual(self.client.get("/api/guilds").status_code, 401)
        session = self.login()
        self.assertTrue(session["bot"]["online"])
        self.assertTrue(session["authenticated"])
        self.assertEqual(self.client.post("/api/logout").status_code, 403)
        self.assertEqual(self.client.post("/api/logout", headers={"X-CSRF-Token": "é"}).status_code, 403)
        self.assertEqual(self.client.post("/api/logout", headers=self.csrf).status_code, 200)
        self.assertEqual(self.client.get("/api/guilds").status_code, 401)

    def test_bad_login_is_rate_limited_and_cross_origin_login_rejected(self):
        response = self.client.post(
            "/api/login", json={"token": "operator-test-token"}, headers={"Origin": "https://other.example"}
        )
        self.assertEqual(response.status_code, 403)
        for _ in range(8):
            self.assertEqual(self.client.post("/api/login", json={"token": "wrong"}).status_code, 401)
        response = self.client.post("/api/login", json={"token": "operator-test-token"})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers["Retry-After"], "60")

    def test_metadata_comes_from_connected_guild_and_permission_state(self):
        self.login()
        guilds = self.client.get("/api/guilds").json["guilds"]
        self.assertEqual(guilds, [{"id": "1", "name": "Community", "icon_url": None, "member_count": 53}])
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
        payload["settings"]["welcome"].update(enabled=True, channel_id="10", content="Hello {user} in {server}!")
        response = self.save(payload)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertNotEqual(response.json["settings"]["revision"], payload["revision"])
        reopened = WelcomeSettingsStore(self.directory.name)
        self.assertEqual(reopened.get(1), response.json["settings"])
        external = reopened.get(1)
        external["welcome"]["content"] = "Fresh message for {user} in {server}!"
        reopened.save(1, external, expected_revision=external["revision"])
        response = self.client.post("/api/guilds/1/test", json={"event": "welcome"}, headers=self.csrf)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["message_url"], "https://discord.com/channels/1/10/100")
        self.channel.send.assert_awaited_once()
        sent = self.channel.send.call_args.kwargs
        self.assertEqual(sent["content"], "Fresh message for <@42> in Community!")
        self.assertFalse(sent["allowed_mentions"].everyone)
        self.assertFalse(sent["allowed_mentions"].roles)
        self.assertEqual(self.client.get("/api/guilds/1/settings").json["settings"], reopened.get(1))

    def test_stale_revision_never_overwrites_another_editor(self):
        self.login()
        stale = self.payload()
        newer = copy.deepcopy(stale["settings"])
        newer["welcome"]["content"] = "Saved by another editor"
        self.store.save(1, newer)
        stale["settings"]["welcome"]["content"] = "Stale browser edit"
        self.assertEqual(self.save(stale).status_code, 409)
        self.assertEqual(self.store.get(1)["welcome"]["content"], "Saved by another editor")

    def test_schema_valid_unicode_templates_fit_http_body_limit(self):
        self.login()
        payload = self.payload()
        for event in ("welcome", "leave"):
            payload["settings"][event].update(enabled=True, channel_id="10", content="🌿" * 2000)
            payload["settings"][event]["embed"].update(enabled=True, description="🌿" * 4096)
        response = self.save(payload)
        self.assertEqual(response.status_code, 200, response.json)
        for event in ("welcome", "leave"):
            self.assertEqual(self.store.get(1)[event]["content"], "🌿" * 2000)
            self.assertEqual(self.store.get(1)[event]["embed"]["description"], "🌿" * 4096)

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
        invalid["settings"]["welcome"].update(enabled=True, channel_id="10", role_ids=["4"])
        self.assertEqual(self.save(invalid).status_code, 400)
        self.assertEqual(self.store.get(1), original)
        self.channel.send.assert_not_awaited()

    def test_can_disable_messages_after_destination_is_removed(self):
        self.login()
        saved = self.payload()["settings"]
        saved["welcome"].update(enabled=True, channel_id="999", dm_enabled=True, role_ids=["999"])
        self.store.save(1, saved)
        payload = self.payload()
        payload["settings"]["welcome"]["enabled"] = False
        response = self.save(payload)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertFalse(self.store.get(1)["welcome"]["enabled"])

    def test_unknown_guild_cannot_read_write_or_send(self):
        self.login()
        self.assertEqual(self.client.get("/api/guilds/2/settings").status_code, 404)
        response = self.client.put("/api/guilds/2/settings", json=self.payload(), headers=self.csrf)
        self.assertEqual(response.status_code, 404)
        response = self.client.post("/api/guilds/2/test", json={"event": "welcome"}, headers=self.csrf)
        self.assertEqual(response.status_code, 404)
        self.assertFalse((Path(self.directory.name) / "2.json").exists())
        self.channel.send.assert_not_awaited()

    def test_invalid_requests_are_explicit_and_leave_settings_unchanged(self):
        self.login()
        original = self.store.get(1)
        self.assertEqual(self.save({"settings": original}).status_code, 400)
        self.assertEqual(self.client.put("/api/guilds/1/settings", data="oops", headers=self.csrf).status_code, 415)
        response = self.client.post("/api/guilds/1/test", json={"event": "other"}, headers=self.csrf)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.store.get(1), original)

    def test_offline_state_returns_unavailable_instead_of_fake_servers(self):
        self.login()
        self.bot.online = False
        self.assertFalse(self.client.get("/api/session").json["bot"]["online"])
        self.assertEqual(self.client.get("/api/guilds").status_code, 503)
        self.assertEqual(self.client.get("/api/guilds/1/settings").status_code, 503)
        self.assertEqual(self.save(self.payload()).status_code, 503)
        response = self.client.post("/api/guilds/1/test", json={"event": "welcome"}, headers=self.csrf)
        self.assertEqual(response.status_code, 503)
        self.channel.send.assert_not_awaited()

if __name__ == "__main__":
    unittest.main()
