import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from cogs.bot_settings import DEFAULTS, BotSettingsStore, validate_settings
from cogs.messagecounter import MessageCounter
from cogs.welcome_settings import SettingsConflict
from dashboard.app import create_app
from tests import test_dashboard


class BotSettingsTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "bot.json"
        self.store = BotSettingsStore(self.path)

    def test_settings_survive_restart_and_prefixes_are_guild_scoped(self):
        original = self.store.get(1)
        settings = original["settings"]
        settings["general"]["command_prefix"] = "!"
        settings["economy"]["daily_reward"] = 500
        self.store.save(1, settings, original["revision"])
        restarted = BotSettingsStore(self.path)
        self.assertEqual(restarted.get(1)["settings"], settings)
        self.assertEqual(restarted.get(2)["settings"], DEFAULTS)

    def test_global_activity_updates_every_guild_and_stales_old_revisions(self):
        first = self.store.get(1)
        second = self.store.get(2)
        first["settings"]["general"]["activity"] = "Helping our community"
        self.store.save(1, first["settings"], first["revision"])
        self.assertEqual(
            self.store.get(2)["settings"]["general"]["activity"],
            "Helping our community",
        )
        with self.assertRaises(SettingsConflict):
            self.store.save(2, second["settings"], second["revision"])

    def test_validation_rejects_malformed_or_unsafe_values(self):
        candidates = [
            ("general", "command_prefix", ""),
            ("general", "command_prefix", "hello world"),
            ("general", "activity", "hello\nworld"),
            ("economy", "daily_reward", True),
            ("economy", "daily_streak_max", 0),
            ("economy", "work_reward_min", 121),
            ("messages", "enabled", "true"),
            ("messages", "ignored_channels", [123]),
            ("messages", "ignored_roles", [str(2**64)]),
        ]
        for section, key, value in candidates:
            with self.subTest(section=section, key=key, value=value):
                settings = copy.deepcopy(DEFAULTS)
                settings[section][key] = value
                with self.assertRaises(ValueError):
                    validate_settings(settings)
        settings = copy.deepcopy(DEFAULTS)
        settings["economy"]["unknown"] = 1
        with self.assertRaises(ValueError):
            validate_settings(settings)


class GeneralDashboardTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_dashboard.DashboardTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.bot = self.fixture.bot
        self.store = BotSettingsStore(Path(self.fixture.directory.name) / "bot.json")
        self.bot.settings_store = self.store
        self.bot.change_presence = AsyncMock()
        self.app = create_app(
            bot=self.bot,
            store=self.fixture.store,
            oauth_client=self.fixture.oauth_client,
        )
        self.app.config["SERVER_NAME"] = "localhost:5000"
        self.client = self.app.test_client()
        self.fixture.client = self.client
        self.fixture.login()
        self.csrf = self.fixture.csrf

    def payload(self):
        response = self.client.get("/api/guilds/1/general")
        self.assertEqual(response.status_code, 200)
        return response.json

    def save(self, payload):
        return self.client.put("/api/guilds/1/general", json=payload, headers=self.csrf)

    def test_saved_settings_are_live_and_activity_changes_bot_presence(self):
        payload = self.payload()
        payload["settings"]["general"].update(
            command_prefix="!", activity="Answering tickets"
        )
        payload["settings"]["economy"]["daily_reward"] = 900
        payload["settings"]["messages"]["ignored_channels"] = ["10"]
        saved = self.save(payload)
        self.assertEqual(saved.status_code, 200, saved.json)
        self.assertEqual(saved.json, self.store.get(1))
        self.bot.change_presence.assert_awaited_once()
        self.assertEqual(
            self.bot.change_presence.call_args.kwargs["activity"].name,
            "Answering tickets",
        )

    def test_unknown_guild_and_missing_csrf_cannot_write(self):
        payload = self.payload()
        self.assertEqual(
            self.client.put("/api/guilds/1/general", json=payload).status_code, 403
        )
        self.assertEqual(self.client.get("/api/guilds/2/general").status_code, 404)
        self.assertEqual(
            self.client.put(
                "/api/guilds/2/general", json=payload, headers=self.csrf
            ).status_code,
            404,
        )
        self.bot.online = False
        self.assertEqual(self.save(payload).status_code, 503)

    def test_conflicts_and_invalid_ids_do_not_overwrite_current_settings(self):
        stale = self.payload()
        updated = copy.deepcopy(stale)
        updated["settings"]["general"]["command_prefix"] = "$"
        self.assertEqual(self.save(updated).status_code, 200)
        self.assertEqual(self.save(stale).status_code, 409)
        for field in ("ignored_channels", "ignored_roles"):
            invalid = self.payload()
            invalid["settings"]["messages"][field] = ["999"]
            self.assertEqual(self.save(invalid).status_code, 400)
        self.assertEqual(self.payload()["settings"]["general"]["command_prefix"], "$")

    def test_deleted_exclusions_do_not_block_disabling_message_counting(self):
        payload = self.store.get(1)
        payload["settings"]["messages"].update(
            ignored_channels=["999"], ignored_roles=["998"]
        )
        self.store.save(1, payload["settings"], payload["revision"])
        payload = self.payload()
        payload["settings"]["messages"]["enabled"] = False
        self.assertEqual(self.save(payload).status_code, 200)

    def test_guild_admin_can_edit_server_settings_but_cannot_change_global_activity(
        self,
    ):
        self.bot.is_owner.return_value = False
        with patch.dict("os.environ", {"OWNER_ID": ""}):
            original = self.payload()
            candidate = copy.deepcopy(original)
            candidate["settings"]["general"].update(
                command_prefix="!", activity="Changed across all servers"
            )
            response = self.save(candidate)
            self.assertEqual(response.status_code, 403, response.json)
            self.assertEqual(self.payload(), original)
            candidate = copy.deepcopy(original)
            candidate["settings"]["general"]["command_prefix"] = "!"
            self.assertEqual(self.save(candidate).status_code, 200)
            self.assertEqual(
                self.payload()["settings"]["general"]["command_prefix"], "!"
            )
        self.bot.change_presence.assert_not_awaited()


class MessageCounterTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "bot.json"
        self.settings = BotSettingsStore(self.path)
        self.bot = SimpleNamespace(settings_store=self.settings)
        self.counter = MessageCounter(self.bot, path=self.path)

    def message(self, guild_id=1, **overrides):
        values = {
            "guild": SimpleNamespace(id=guild_id),
            "channel": SimpleNamespace(id=10, parent_id=None),
            "author": SimpleNamespace(id=42, bot=False, roles=[]),
            "webhook_id": None,
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def configure(self, **values):
        payload = self.settings.get(1)
        payload["settings"]["messages"].update(values)
        self.settings.save(1, payload["settings"], payload["revision"])

    async def test_counts_survive_restart_and_stay_scoped_to_guild(self):
        await self.counter.on_message(self.message())
        await self.counter.on_message(self.message())
        await self.counter.on_message(self.message(2))
        restarted = MessageCounter(self.bot, path=self.path)
        self.assertEqual(restarted.count(1, 42), 2)
        self.assertEqual(restarted.count(2, 42), 1)

    async def test_disabled_ignored_channels_roles_bots_and_dms_are_skipped(self):
        self.configure(ignored_channels=["10"])
        await self.counter.on_message(self.message())
        await self.counter.on_message(
            self.message(channel=SimpleNamespace(id=11, parent_id=10))
        )
        self.configure(ignored_channels=[], ignored_roles=["20"])
        await self.counter.on_message(
            self.message(
                author=SimpleNamespace(id=42, bot=False, roles=[SimpleNamespace(id=20)])
            )
        )
        self.configure(ignored_roles=[], enabled=False)
        await self.counter.on_message(self.message())
        self.configure(enabled=True)
        await self.counter.on_message(
            self.message(author=SimpleNamespace(id=42, bot=True))
        )
        await self.counter.on_message(self.message(guild=None))
        await self.counter.on_message(self.message(webhook_id=5))
        self.assertEqual(self.counter.count(1, 42), 0)
        await self.counter.on_message(self.message())
        self.assertEqual(self.counter.count(1, 42), 1)

    async def test_slash_command_defaults_to_interaction_user(self):
        await self.counter.on_message(self.message())
        interaction = SimpleNamespace(
            guild_id=1,
            user=SimpleNamespace(id=42, display_name="Alex"),
            response=SimpleNamespace(send_message=AsyncMock()),
        )
        await MessageCounter.message_count.callback(self.counter, interaction)
        self.assertIn("**1**", interaction.response.send_message.call_args.args[0])
