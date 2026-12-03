import os

import discord
from discord import app_commands
from discord.ext import commands


class Utility(commands.Cog):

    def __init__(self, bot):
        self.bot = bot

    # /ping
    @app_commands.command(
        name="ping",
        description="Check bot latency."
    )
    async def ping(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            f"Latency: {round(self.bot.latency * 1000)}ms"
        )

    # /sync
    @app_commands.command(
        name="sync",
        description="Syncs all commands."
    )
    async def sync(self, interaction: discord.Interaction):
        await interaction.response.defer()

        await self.bot.tree.sync()

        await interaction.followup.send(
            "Commands synced successfully."
        )

    # /sync_guild
    @app_commands.command(
        name="sync_guild",
        description="Syncs commands to a specific guild (Owner only)."
    )
    async def sync_guild(
        self,
        interaction: discord.Interaction,
        guild_id: str
    ):
        owner_id = int(os.getenv("OWNER_ID"))

        if interaction.user.id != owner_id:
            await interaction.response.send_message(
                "You do not have permission to use this command.",
                ephemeral=True
            )
            return

        await interaction.response.defer()

        guild = discord.Object(id=int(guild_id))

        await self.bot.tree.sync(guild=guild)

        await interaction.followup.send(
            "Commands synced successfully to the specified guild."
        )

    # /userinfo
    @app_commands.command(
        name="userinfo",
        description="Displays information about a user."
    )
    async def userinfo(
        self,
        interaction: discord.Interaction,
        member: discord.Member
    ):
        embed = discord.Embed(
            title=f"User Info - {member}"
        )

        embed.add_field(
            name="Username",
            value=member.name,
            inline=False
        )

        embed.add_field(
            name="ID",
            value=member.id,
            inline=False
        )

        embed.add_field(
            name="Status",
            value=member.status,
            inline=False
        )

        embed.add_field(
            name="Activity",
            value=member.activity or "None",
            inline=False
        )

        if member.avatar:
            embed.set_thumbnail(url=member.avatar.url)

        await interaction.response.send_message(
            embed=embed
        )

    # /serverinfo
    @app_commands.command(
        name="serverinfo",
        description="Displays information about the server."
    )
    async def serverinfo(
        self,
        interaction: discord.Interaction
    ):
        guild = interaction.guild

        if guild is None:
            await interaction.response.send_message(
                "This command can only be used inside a server.",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title=f"Server Info - {guild.name}"
        )

        embed.add_field(
            name="Server Name",
            value=guild.name,
            inline=True
        )

        embed.add_field(
            name="Server ID",
            value=guild.id,
            inline=True
        )

        embed.add_field(
            name="Member Count",
            value=guild.member_count,
            inline=True
        )

        embed.add_field(
            name="Owner",
            value=guild.owner or "Unknown",
            inline=True
        )

        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)

        await interaction.response.send_message(
            embed=embed
        )

    # /embed
    @app_commands.command(
        name="embed",
        description="Sends a customizable embed message."
    )
    async def embed(
        self,
        interaction: discord.Interaction,
        title: str,
        description: str,
        color: str = "blue"
    ):
        color_method = getattr(
            discord.Color,
            color.lower(),
            None
        )

        if color_method is None:
            await interaction.response.send_message(
                f"Invalid color: `{color}`",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title=title,
            description=description,
            color=color_method()
        )

        await interaction.response.send_message(
            embed=embed
        )

    @app_commands.command(name="avatar", description="Get the avatar of a user.")
    @app_commands.describe(user="The user to get the avatar of.")
    async def avatar(self, interaction: discord.Interaction, user: discord.User):
        embed = discord.Embed(
            title=f"{user}'s Avatar",
            color=discord.Color.blurple()
        )
        if user.avatar:
            embed.set_image(url=user.avatar.url)
        await interaction.response.send_message(embed=embed)
        
async def setup(bot):
    await bot.add_cog(Utility(bot))