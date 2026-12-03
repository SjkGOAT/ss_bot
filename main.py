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

# sync command (don't remove the awaits)
@client.tree.command(name="sync", description="Syncs all commands.")
async def sync(interaction: discord.Interaction):
    await interaction.response.defer()
    await client.tree.sync()
    await interaction.followup.send("Commands synced successfully.")
    
# userinfo command
@client.tree.command(name="userinfo", description="Displays information about a user.")
async def userinfo(interaction: discord.Interaction, member: discord.Member):
    embed = discord.Embed(title=f"User Info - {member}")
    embed.add_field(name="Username", value=member.name, inline=False)
    embed.add_field(name="ID", value=member.id, inline=False)
    embed.add_field(name="Status", value=member.status, inline=False)
    embed.add_field(name="Activity", value=member.activity, inline=False)
    embed.set_thumbnail(url=member.avatar.url)
    await interaction.response.send_message(embed=embed)

# serverinfo command
@client.tree.command(name="serverinfo", description="Displays information about the server.")
async def serverinfo(interaction: discord.Interaction):
    guild = interaction.guild
    embed = discord.Embed(title=f"Server Info - {guild.name}")
    embed.add_field(name="Server Name", value=guild.name, inline=True)
    embed.add_field(name="Server ID", value=guild.id, inline=True)
    embed.add_field(name="Member Count", value=guild.member_count, inline=True)
    embed.add_field(name="Owner", value=guild.owner, inline=True)
    embed.set_thumbnail(url=guild.icon.url)
    await interaction.response.send_message(embed=embed)

# required to run the bot, don't remove this.
client.run(os.getenv("DISCORD_TOKEN"))