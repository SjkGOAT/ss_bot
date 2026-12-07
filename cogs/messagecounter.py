import asyncio
import os
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from cogs.bot_settings import BotSettingsStore
from cogs.json_store import JsonDocumentStore


class MessageCounter(commands.Cog):
    def __init__(self, bot, path=None):
        self.bot = bot
        path = (
            path
            or os.getenv("MESSAGE_COUNTS_DATABASE")
            or Path(__file__).resolve().parents[1] / "data" / "bot.json"
        )
        self.json_store = JsonDocumentStore(path, {"message_counts": {}})
        self.settings_store = getattr(bot, "settings_store", None) or BotSettingsStore(
            path
        )

    def _record(self, message):
        config = self.settings_store.get(message.guild.id)["settings"]["messages"]
        channel_ids = {
            str(message.channel.id),
            str(getattr(message.channel, "parent_id", None)),
        }
        role_ids = {str(role.id) for role in getattr(message.author, "roles", [])}
        if (
            not config["enabled"]
            or channel_ids.intersection(config["ignored_channels"])
            or role_ids.intersection(config["ignored_roles"])
        ):
            return
        with self.json_store.document(write=True) as document:
            guild = document["message_counts"].setdefault(str(message.guild.id), {})
            user_id = str(message.author.id)
            guild[user_id] = guild.get(user_id, 0) + 1

    def count(self, guild_id, user_id):
        with self.json_store.document() as document:
            return (
                document["message_counts"].get(str(guild_id), {}).get(str(user_id), 0)
            )

    @commands.Cog.listener()
    async def on_message(self, message):
        if (
            message.guild is None
            or message.author.bot
            or getattr(message, "webhook_id", None)
        ):
            return
        await asyncio.to_thread(self._record, message)

    @app_commands.command(name="messagecount",description="Show how many messages a member has sent in this server.",)
    @app_commands.guild_only()
    async def message_count(
        self, interaction: discord.Interaction, member: discord.Member = None):
        member = member or interaction.user
        saved = await asyncio.to_thread(self.settings_store.get, interaction.guild_id)
        config = saved["settings"]["messages"]
        if not config["enabled"]:
            await interaction.response.send_message(
                "Message counting is disabled in this server.", ephemeral=True)
            return
        count = await asyncio.to_thread(self.count, interaction.guild_id, member.id)
        await interaction.response.send_message(
            f"{discord.utils.escape_markdown(member.display_name)} has sent **{count:,}** messages in this server.",
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def cog_unload(self):
        self.json_store.close()
        
    @app_commands.command(name="messagesreset", description="Reset the message count for a member in this server.")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def messages_reset(
        self, interaction: discord.Interaction, member: discord.Member = None):
        member = member or interaction.user
        saved = await asyncio.to_thread(self.settings_store.get, interaction.guild_id)
        config = saved["settings"]["messages"]
        if not config["enabled"]:
            await interaction.response.send_message(
                "Message counting is disabled in this server.", ephemeral=True)
            return
        with self.json_store.document(write=True) as document:
            guild = document["message_counts"].setdefault(str(interaction.guild_id), {})
            guild[str(member.id)] = 0
        await interaction.response.send_message(
            f"Message count for {discord.utils.escape_markdown(member.display_name)} has been reset.",
            allowed_mentions=discord.AllowedMentions.none(),
        )
        
    @app_commands.command(name="messagesremove", description="Remove a certain number of messages from a member's message count in this server.")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def messages_remove(
        self, interaction: discord.Interaction, member: discord.Member, amount: int):
        if amount < 0:
            await interaction.response.send_message(
                "Amount must be a positive integer.", ephemeral=True)
            return
        saved = await asyncio.to_thread(self.settings_store.get, interaction.guild_id)
        config = saved["settings"]["messages"]
        if not config["enabled"]:
            await interaction.response.send_message(
                "Message counting is disabled in this server.", ephemeral=True)
            return
        with self.json_store.document(write=True) as document:
            guild = document["message_counts"].setdefault(str(interaction.guild_id), {})
            current_count = guild.get(str(member.id), 0)
            new_count = max(0, current_count - amount)
            guild[str(member.id)] = new_count
        await interaction.response.send_message(
            f"Removed {amount} messages from {discord.utils.escape_markdown(member.display_name)}'s message count. New count: **{new_count:,}**.",
            allowed_mentions=discord.AllowedMentions.none(),
        )
        
    @app_commands.command(name="messagesadd", description="Add a certain number of messages to a member's message count in this server.")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def messages_add(
        self, interaction: discord.Interaction, member: discord.Member, amount: int):
        if amount < 0:
            await interaction.response.send_message(
                "Amount must be a positive integer.", ephemeral=True)
            return
        saved = await asyncio.to_thread(self.settings_store.get, interaction.guild_id)
        config = saved["settings"]["messages"]
        if not config["enabled"]:
            await interaction.response.send_message(
                "Message counting is disabled in this server.", ephemeral=True)
            return
        with self.json_store.document(write=True) as document:
            guild = document["message_counts"].setdefault(str(interaction.guild_id), {})
            current_count = guild.get(str(member.id), 0)
            new_count = current_count + amount
            guild[str(member.id)] = new_count
        await interaction.response.send_message(
            f"Added {amount} messages to {discord.utils.escape_markdown(member.display_name)}'s message count. New count: **{new_count:,}**.",
            allowed_mentions=discord.AllowedMentions.none(),
        )


async def setup(bot):
    await bot.add_cog(MessageCounter(bot))
