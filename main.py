import discord
from discord import app_commands
import os
from dotenv import load_dotenv

load_dotenv()

intents = discord.Intents.default()
intents.message_content = True
client = discord.Client(intents=intents)
client.tree = app_commands.CommandTree(client)

async def setup_hook():
    await client.tree.sync()

# what the code does when the bot logs in properly
@client.event
async def on_ready():
    await setup_hook()
    print(f"successfully logged in as {client.user}")

# ping command
@client.tree.command(name="ping", description="Check bot latency.")
async def ping(interaction: discord.Interaction):
    await interaction.response.send_message(f"Latency: {round(client.latency * 1000)}ms")
    
@client.tree.command(name="sync", description="Syncs all bot commands.")
async def sync(interaction: discord.Interaction):
    await setup_hook()
    await interaction.response.send_message("Commands synced successfully.")

# required to run the bot, don't remove this.
client.run(os.getenv("DISCORD_TOKEN"))