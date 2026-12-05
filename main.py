import discord
from discord.ext import commands
import os
from dotenv import load_dotenv

load_dotenv()

# class to define bot's objects and initialize the variable "self"
class Bot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True
        intents.moderation = True
        intents.webhooks = True

        super().__init__(
            command_prefix="ss!",
            intents=intents,
            help_command=None,
            activity=discord.Game(name='ss!help | /help'),
        )

    async def setup_hook(self):
        await self.load_extension("cogs.utilities")
        await self.load_extension("cogs.moderation")
        await self.load_extension("cogs.economy")
        await self.load_extension("cogs.security")
        await self.load_extension("cogs.tickets")
        await self.load_extension("cogs.help")
        await self.tree.sync()

# defines the bot variable and initializes it with the Bot class
bot = Bot()

# handles the event that occurs when the bot is ready
@bot.event
async def on_ready():
    print(f"Synced {len(bot.tree.get_commands())} commands.")
    print(f"Successfully logged in as {bot.user}")

# required to run the bot
bot.run(os.getenv("DISCORD_TOKEN"))
