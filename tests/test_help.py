import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord import app_commands
from discord.ext import commands

from cogs.help import Help


class HelpEmojiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = SimpleNamespace(
            fetch_application_emojis=AsyncMock(return_value=[]),
            get_emoji=Mock(return_value=None),
        )
        environment = patch.dict(
            os.environ,
            {f"EMOJI_{name}_ID": "" for name in Help(self.bot).emojis},
        )
        environment.start()
        self.addCleanup(environment.stop)

    async def test_defaults_work_without_ids_or_application_api_calls(self):
        help_cog = Help(self.bot)
        await help_cog.cog_load()
        self.bot.fetch_application_emojis.assert_not_awaited()
        self.assertEqual(help_cog.emojis["HOME"], "🏠")

    async def test_configured_application_id_renders_in_text_button_and_dropdown(self):
        class Example(commands.Cog):
            @app_commands.command(description="A test command.")
            async def ping(self, interaction: discord.Interaction):
                pass

        category = Example()
        custom = discord.PartialEmoji(
            name="custom_home", id=123456789012345678, animated=True
        )
        self.bot.fetch_application_emojis.return_value = [custom]
        self.bot.cogs = {"Example": category}
        self.bot.tree = SimpleNamespace(get_commands=lambda **kwargs: [category.ping])
        self.bot.get_cog = lambda name: category
        self.bot.user = None
        os.environ["EMOJI_HOME_ID"] = str(custom.id)
        help_cog = Help(self.bot)
        await help_cog.cog_load()
        ctx = SimpleNamespace(
            guild=None, author=SimpleNamespace(id=10), send=AsyncMock()
        )
        await Help.help.callback(help_cog, ctx)
        sent = ctx.send.call_args.kwargs
        self.assertEqual(sent["embed"].title, f"{custom} Help Center")
        view = sent["view"]
        self.addCleanup(view.stop)
        self.assertEqual(str(view.home.emoji), str(custom))
        self.assertEqual(str(view.category.options[0].emoji), str(custom))

    async def test_all_emoji_settings_accept_numeric_ids(self):
        for offset, name in enumerate(Help(self.bot).emojis):
            os.environ[f"EMOJI_{name}_ID"] = str(123456789012345678 + offset)
        help_cog = Help(self.bot)
        await help_cog.cog_load()
        for offset, (name, markup) in enumerate(help_cog.emojis.items()):
            with self.subTest(name=name):
                self.assertEqual(
                    discord.PartialEmoji.from_str(markup).id,
                    123456789012345678 + offset,
                )

    async def test_application_lookup_failure_preserves_configured_id(self):
        os.environ["EMOJI_HOME_ID"] = "123456789012345678"
        self.bot.fetch_application_emojis.side_effect = discord.MissingApplicationID()
        help_cog = Help(self.bot)
        with self.assertLogs("cogs.help", level="WARNING"):
            await help_cog.cog_load()
        self.assertEqual(
            discord.PartialEmoji.from_str(help_cog.emojis["HOME"]).id,
            123456789012345678,
        )

    async def test_invalid_ids_use_default(self):
        for value in ("abc", "-1", "0", "18446744073709551616", "1" * 5000):
            with self.subTest(value=value[:25]):
                os.environ["EMOJI_HOME_ID"] = value
                with self.assertLogs("cogs.help", level="WARNING"):
                    help_cog = Help(self.bot)
                self.assertEqual(help_cog.emojis["HOME"], "🏠")
