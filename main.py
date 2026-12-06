import asyncio
import logging
import os
from pathlib import Path

import discord
from discord.ext import commands
from dotenv import load_dotenv

from cogs.bot_settings import BotSettingsStore
from cogs.welcome_settings import WelcomeSettingsStore

load_dotenv(Path(__file__).with_name(".env"))


class Bot(commands.Bot):
    def __init__(self):
        self.settings_store = BotSettingsStore()
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True
        intents.moderation = True
        intents.webhooks = True
        super().__init__(
            command_prefix=self._command_prefix,
            intents=intents,
            help_command=None,
            activity=discord.Game(name="ss!help | /help"),
        )
        self.welcome_store = WelcomeSettingsStore()
        self.dashboard_server = None

    async def _command_prefix(self, bot, message):
        if message.guild is None:
            return "ss!"
        saved = await asyncio.to_thread(self.settings_store.get, message.guild.id)
        return saved["settings"]["general"]["command_prefix"]

    async def setup_hook(self):
        await self.load_extension("cogs.utilities")
        await self.load_extension("cogs.moderation")
        await self.load_extension("cogs.economy")
        await self.load_extension("cogs.security")
        await self.load_extension("cogs.tickets")
        await self.load_extension("cogs.join_and_leave")
        await self.load_extension("cogs.help")
        await self.load_extension("cogs.messagecounter")
        await self.tree.sync()
        if os.getenv("SS_DASHBOARD_ENABLED", "true").lower() not in {
            "0",
            "false",
            "no",
        }:
            from dashboard.app import start_dashboard

            self.dashboard_server = await asyncio.to_thread(
                start_dashboard, self, self.welcome_store
            )

    async def close(self):
        if self.dashboard_server is not None:
            await asyncio.to_thread(self.dashboard_server.shutdown)
            self.dashboard_server = None
        await super().close()


bot = Bot()


@bot.event
async def on_ready():
    activity = await asyncio.to_thread(bot.settings_store.activity)
    await bot.change_presence(
        activity=discord.Game(name=activity) if activity else None
    )
    print(f"Synced {len(bot.tree.get_commands())} commands.")
    print(f"Successfully logged in as {bot.user}")


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    bot.run(os.getenv("DISCORD_TOKEN"))
