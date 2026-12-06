import asyncio
import importlib
import sys
import tempfile
import threading
import unittest
from functools import wraps
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from flask import Flask, g, jsonify
from werkzeug.exceptions import HTTPException

from cogs.bot_settings import BotSettingsStore
from cogs.economy import Economy
from cogs.messagecounter import MessageCounter
from cogs.welcome_settings import SettingsConflict
from dashboard.general import register_general_routes


class GeneralRouteRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.settings = BotSettingsStore(Path(self.directory.name) / "bot.json")
        self.bot = SimpleNamespace(
            settings_store=self.settings, change_presence=AsyncMock()
        )
        self.guild = SimpleNamespace(
            id=1, get_channel=lambda channel_id: None, get_role=lambda role_id: None
        )
        self.can_manage_bot = True
        self.app = Flask(__name__)
        self.app.extensions["discord_bot"] = self.bot

        def authenticated(function):
            @wraps(function)
            def wrapped(*args, **kwargs):
                g.can_manage_bot = self.can_manage_bot
                return function(*args, **kwargs)

            return wrapped

        @self.app.errorhandler(SettingsConflict)
        def conflict(error):
            return jsonify(error=str(error)), 409

        @self.app.errorhandler(HTTPException)
        def http_error(error):
            return jsonify(error=error.description), error.code

        @self.app.errorhandler(ValueError)
        def invalid(error):
            return jsonify(error=str(error)), 400

        from flask import request

        register_general_routes(
            self.app,
            on_bot=lambda operation, **kwargs: asyncio.run(operation()),
            guild_for=lambda guild_id: self.guild,
            require_auth=authenticated,
            json_body=lambda: request.get_json(),
        )
        self.client = self.app.test_client()

    def payload(self):
        response = self.client.get("/api/guilds/1/general")
        self.assertEqual(response.status_code, 200)
        return response.json

    def save(self, payload):
        return self.client.put("/api/guilds/1/general", json=payload)

    def test_guild_administrator_cannot_change_global_presence_or_other_settings_with_it(
        self,
    ):
        self.can_manage_bot = False
        original = self.payload()
        candidate = self.payload()
        candidate["settings"]["general"].update(
            command_prefix="!", activity="Changed everywhere"
        )
        self.assertEqual(self.save(candidate).status_code, 403)
        self.assertEqual(self.payload(), original)
        self.bot.change_presence.assert_not_awaited()
        candidate = self.payload()
        candidate["settings"]["general"]["command_prefix"] = "!"
        self.assertEqual(self.save(candidate).status_code, 200)
        self.assertEqual(self.payload()["settings"]["general"]["command_prefix"], "!")

    def test_owner_can_set_and_clear_global_presence(self):
        candidate = self.payload()
        candidate["settings"]["general"]["activity"] = "Supporting members"
        self.assertEqual(self.save(candidate).status_code, 200)
        self.assertEqual(
            self.bot.change_presence.call_args.kwargs["activity"].name,
            "Supporting members",
        )
        candidate = self.payload()
        candidate["settings"]["general"]["activity"] = ""
        self.assertEqual(self.save(candidate).status_code, 200)
        self.assertIsNone(self.bot.change_presence.call_args.kwargs["activity"])

    def test_stale_global_presence_is_a_conflict_for_guild_admin(self):
        stale = self.payload()
        candidate = self.payload()
        candidate["settings"]["general"]["activity"] = "Owner updated this"
        self.assertEqual(self.save(candidate).status_code, 200)
        self.can_manage_bot = False
        stale["settings"]["general"]["command_prefix"] = "$"
        self.assertEqual(self.save(stale).status_code, 409)

    def test_presence_failure_reports_persisted_settings_accurately(self):
        self.bot.change_presence.side_effect = OSError("Connection reset")
        candidate = self.payload()
        candidate["settings"]["general"]["activity"] = "Saved for reconnect"
        with self.assertLogs("dashboard.general", level="ERROR"):
            saved = self.save(candidate)
        self.assertEqual(saved.status_code, 200)
        self.assertIn("reconnect", saved.json["message"])
        self.assertEqual(self.settings.activity(), "Saved for reconnect")


class EconomyRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "bot.json"
        self.settings = BotSettingsStore(self.path)
        self.bot = SimpleNamespace(settings_store=self.settings)
        with patch.dict("os.environ", {"ECONOMY_JSON_DATABASE": str(self.path)}):
            self.cog = Economy(self.bot)
        self.addAsyncCleanup(self.cog.cog_unload)

    def configure(self, **values):
        payload = self.settings.get(1)
        payload["settings"]["economy"].update(values)
        self.settings.save(1, payload["settings"], payload["revision"])

    def interaction(self, interaction_id=100):
        return SimpleNamespace(
            id=interaction_id,
            guild_id=1,
            user=SimpleNamespace(id=42, display_name="Alex"),
            response=SimpleNamespace(send_message=AsyncMock()),
        )

    async def test_disabling_economy_blocks_every_command_in_actual_dispatch_checks(
        self,
    ):
        self.configure(enabled=False)
        commands = self.cog.get_app_commands()
        self.assertEqual(
            {command.name for command in commands},
            {
                "balance",
                "daily",
                "work",
                "transfer",
                "deposit",
                "withdraw",
                "leaderboard",
                "transactions",
            },
        )
        for command in commands:
            with self.subTest(command=command.name):
                interaction = self.interaction()
                self.assertFalse(await command._check_can_run(interaction))
                self.assertIn(
                    "disabled", interaction.response.send_message.call_args.args[0]
                )
        self.assertEqual(self.cog.database.leaderboard(1), [])
        self.configure(enabled=True)
        for command in commands:
            self.assertTrue(await command._check_can_run(self.interaction()))

    async def test_work_command_uses_saved_range_and_the_latest_cooldown(self):
        self.configure(work_reward_min=37, work_reward_max=37, work_cooldown=1)
        first = self.interaction()
        await Economy.work.callback(self.cog, first)
        self.assertIn("37 coins", first.response.send_message.call_args.args[0])
        self.configure(work_reward_min=49, work_reward_max=49, work_cooldown=1)
        with self.cog.database.store.document(write=True) as document:
            document["economy_accounts"]["1"]["42"]["work_at"] = 0
        second = self.interaction(101)
        await Economy.work.callback(self.cog, second)
        self.assertIn("49 coins", second.response.send_message.call_args.args[0])
        self.assertEqual(self.cog.database.get_account(1, 42)["wallet"], 1086)

    async def test_work_includes_both_saved_reward_range_boundaries(self):
        self.configure(work_reward_min=17, work_reward_max=29)
        with patch("cogs.economy.secrets.randbelow", return_value=0) as random:
            minimum = await asyncio.to_thread(self.cog.database.claim_work, 1, 42, 101)
        random.assert_called_once_with(13)
        with patch("cogs.economy.secrets.randbelow", return_value=12):
            maximum = await asyncio.to_thread(self.cog.database.claim_work, 1, 43, 102)
        self.assertEqual((minimum["amount"], maximum["amount"]), (17, 29))

    async def test_command_settings_reads_do_not_block_the_discord_event_loop(self):
        loop_thread = threading.get_ident()
        original = self.settings.get
        reads = []

        def read_settings(guild_id):
            reads.append(threading.get_ident())
            return original(guild_id)

        with patch.object(self.settings, "get", side_effect=read_settings):
            self.assertTrue(await self.cog.interaction_check(self.interaction()))
            await Economy.work.callback(self.cog, self.interaction())
        self.assertTrue(reads)
        self.assertNotIn(loop_thread, reads)


class MessageCounterRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_disabled_counter_stops_new_counts_and_hides_command_until_reenabled(
        self,
    ):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bot.json"
            settings = BotSettingsStore(path)
            counter = MessageCounter(
                SimpleNamespace(settings_store=settings), path=path
            )
            message = SimpleNamespace(
                guild=SimpleNamespace(id=1),
                channel=SimpleNamespace(id=10, parent_id=None),
                author=SimpleNamespace(id=42, bot=False, roles=[]),
                webhook_id=None,
            )
            await counter.on_message(message)
            saved = settings.get(1)
            saved["settings"]["messages"]["enabled"] = False
            settings.save(1, saved["settings"], saved["revision"])
            await counter.on_message(message)
            interaction = SimpleNamespace(
                guild_id=1,
                user=SimpleNamespace(id=42, display_name="Alex"),
                response=SimpleNamespace(send_message=AsyncMock()),
            )
            await MessageCounter.message_count.callback(counter, interaction)
            self.assertIn(
                "disabled", interaction.response.send_message.call_args.args[0]
            )
            self.assertEqual(counter.count(1, 42), 1)
            saved = settings.get(1)
            saved["settings"]["messages"]["enabled"] = True
            settings.save(1, saved["settings"], saved["revision"])
            await counter.on_message(message)
            self.assertEqual(counter.count(1, 42), 2)
            await counter.cog_unload()


class PrefixRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_saved_prefix_changes_actual_command_resolution_per_guild(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(
                "os.environ",
                {"SS_BOT_SETTINGS_DATABASE": str(Path(directory) / "bot.json")},
            ):
                loaded = "main" in sys.modules
                main = importlib.import_module("main")
                bot = main.Bot()
                try:
                    message = SimpleNamespace(guild=SimpleNamespace(id=1))
                    self.assertEqual(await bot.get_prefix(message), "ss!")
                    saved = bot.settings_store.get(1)
                    saved["settings"]["general"]["command_prefix"] = "?"
                    bot.settings_store.save(1, saved["settings"], saved["revision"])
                    self.assertEqual(await bot.get_prefix(message), "?")
                    self.assertEqual(
                        await bot.get_prefix(
                            SimpleNamespace(guild=SimpleNamespace(id=2))
                        ),
                        "ss!",
                    )
                    self.assertEqual(
                        await bot.get_prefix(SimpleNamespace(guild=None)), "ss!"
                    )
                finally:
                    await bot.close()
                    if not loaded:
                        await main.bot.close()
