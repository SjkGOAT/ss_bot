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

        super().__init__(
            command_prefix="!",
            intents=intents
        )

    async def setup_hook(self):
        await self.load_extension("cogs.utilities")
        await self.tree.sync()


bot = Bot()


@bot.event
async def on_ready():
    print(f"Synced {len(bot.tree.get_commands())} commands.")
    print(f"Successfully logged in as {bot.user}")


bot.run(os.getenv("DISCORD_TOKEN"))