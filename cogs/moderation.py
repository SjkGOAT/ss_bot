from datetime import timedelta

import discord
from discord import app_commands
from discord.ext import commands


class Moderation(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="kick", description="Kick a member from the server.")
    @app_commands.describe(
        member="The member to kick.", reason="The reason for kicking the member."
    )
    async def kick(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: str = None,
    ):
        if not interaction.user.guild_permissions.kick_members:
            await interaction.response.send_message(
                "You do not have permission to kick members.", ephemeral=True
            )
            return
        try:
            await member.send(
                f"You have been kicked from {interaction.guild.name}.\nReason: {reason or 'No reason provided.'}"
            )
        except discord.Forbidden:
            pass
        await member.kick(reason=reason)
        await interaction.response.send_message(
            f"{member.mention} has been kicked from the server.", ephemeral=True
        )

    @app_commands.command(name="ban", description="Ban a member from the server.")
    @app_commands.describe(
        member="The member to ban.", reason="The reason for banning the member."
    )
    async def ban(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: str = None,
    ):
        if not interaction.user.guild_permissions.ban_members:
            await interaction.response.send_message(
                "You do not have permission to ban members.", ephemeral=True
            )
            return
        try:
            await member.send(
                f"You have been banned from {interaction.guild.name}.\nReason: {reason or 'No reason provided.'}"
            )
        except discord.Forbidden:
            pass
        await member.ban(reason=reason)
        await interaction.response.send_message(
            f"{member.mention} has been banned from the server.", ephemeral=True
        )

    @app_commands.command(
        name="tempban", description="Temporarily ban a member from the server."
    )
    @app_commands.describe(
        member="The member to temporarily ban.",
        duration="The duration of the temporary ban in minutes.",
        reason="The reason for temporarily banning the member.",
    )
    async def tempban(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        duration: int,
        reason: str = None,
    ):
        if not interaction.user.guild_permissions.ban_members:
            await interaction.response.send_message(
                "You do not have permission to temporarily ban members.", ephemeral=True
            )
            return
        if duration <= 0:
            await interaction.response.send_message(
                "Duration must be greater than 0 minutes.", ephemeral=True
            )
            return
        try:
            await member.send(
                f"You have been temporarily banned from {interaction.guild.name}.\nDuration: {duration} minutes\nReason: {reason or 'No reason provided.'}"
            )
        except discord.Forbidden:
            pass
        user = await self.bot.fetch_user(member.id)
        await member.ban(reason=reason)
        await interaction.response.send_message(
            f"{member.mention} has been temporarily banned from the server for {duration} minutes.",
            ephemeral=True,
        )
        await discord.utils.sleep_until(
            discord.utils.utcnow() + timedelta(minutes=duration)
        )
        await interaction.guild.unban(user, reason="Temporary ban expired.")
        try:
            await user.send(
                f"Your temporary ban from {interaction.guild.name} has expired. You have been unbanned."
            )
        except discord.Forbidden:
            pass

    @app_commands.command(name="unban", description="Unban a user from the server.")
    @app_commands.describe(
        user="The user to unban.", reason="The reason for unbanning the user."
    )
    async def unban(
        self, interaction: discord.Interaction, user: discord.User, reason: str = None
    ):
        if not interaction.user.guild_permissions.ban_members:
            await interaction.response.send_message(
                "You do not have permission to unban members.", ephemeral=True
            )
            return
        try:
            await interaction.guild.unban(user, reason=reason)
        except discord.NotFound:
            await interaction.response.send_message(
                "That user is not banned.", ephemeral=True
            )
            return
        try:
            await user.send(
                f"You have been unbanned from {interaction.guild.name}.\nReason: {reason or 'No reason provided.'}"
            )
        except discord.Forbidden:
            pass
        await interaction.response.send_message(
            f"{user.mention} has been unbanned from the server.", ephemeral=True
        )

    @app_commands.command(name="timeout", description="Timeout a member.")
    @app_commands.describe(
        member="The member to timeout.",
        duration="The duration of the timeout in minutes.",
        reason="The reason for the timeout.",
    )
    async def timeout(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        duration: int,
        reason: str = None,
    ):
        if not interaction.user.guild_permissions.moderate_members:
            await interaction.response.send_message(
                "You do not have permission to timeout members.", ephemeral=True
            )
            return
        if duration <= 0:
            await interaction.response.send_message(
                "Duration must be greater than 0 minutes.", ephemeral=True
            )
            return
        if duration > 40320:
            await interaction.response.send_message(
                "The maximum timeout duration is 28 days.", ephemeral=True
            )
            return
        await member.timeout(timedelta(minutes=duration), reason=reason)
        try:
            await member.send(
                f"You have been timed out in {interaction.guild.name}.\nDuration: {duration} minutes\nReason: {reason or 'No reason provided.'}"
            )
        except discord.Forbidden:
            pass
        await interaction.response.send_message(
            f"{member.mention} has been timed out for {duration} minutes.",
            ephemeral=True,
        )

    @app_commands.command(
        name="untimeout", description="Remove a timeout from a member."
    )
    @app_commands.describe(
        member="The member to remove the timeout from.",
        reason="The reason for removing the timeout.",
    )
    async def untimeout(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: str = None,
    ):
        if not interaction.user.guild_permissions.moderate_members:
            await interaction.response.send_message(
                "You do not have permission to remove timeouts.", ephemeral=True
            )
            return
        await member.timeout(None, reason=reason)
        try:
            await member.send(
                f"Your timeout in {interaction.guild.name} has been removed.\nReason: {reason or 'No reason provided.'}"
            )
        except discord.Forbidden:
            pass
        await interaction.response.send_message(
            f"{member.mention}'s timeout has been removed.", ephemeral=True
        )

    @app_commands.command(
        name="purge", description="Delete multiple messages from a channel."
    )
    @app_commands.describe(amount="The number of messages to delete.")
    async def purge(self, interaction: discord.Interaction, amount: int):
        if not interaction.user.guild_permissions.manage_messages:
            await interaction.response.send_message(
                "You do not have permission to delete messages.", ephemeral=True
            )
            return
        if amount <= 0 or amount > 100:
            await interaction.response.send_message(
                "The amount must be between 1 and 100.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        deleted = await interaction.channel.purge(limit=amount)
        await interaction.followup.send(
            f"Deleted {len(deleted)} messages.", ephemeral=True
        )


async def setup(bot):
    await bot.add_cog(Moderation(bot))
