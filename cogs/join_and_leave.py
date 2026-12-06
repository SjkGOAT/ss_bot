import asyncio
import logging

import discord
from discord import app_commands
from discord.ext import commands

from cogs.welcome_settings import WelcomeSettingsStore, build_message


class JoinLeave(commands.Cog):
    welcome = app_commands.Group(
        name="welcome",
        description="Configure member welcome messages.",
        guild_only=True,
        default_permissions=discord.Permissions(manage_guild=True),
    )
    leave = app_commands.Group(
        name="leave",
        description="Configure member departure messages.",
        guild_only=True,
        default_permissions=discord.Permissions(manage_guild=True),
    )

    def __init__(self, bot, store=None):
        self.bot = bot
        self.store = (
            store or getattr(bot, "welcome_store", None) or WelcomeSettingsStore()
        )
        self.logger = logging.getLogger(__name__)

    async def cog_app_command_error(self, interaction, error):
        original = getattr(error, "original", error)
        if isinstance(original, (ValueError, app_commands.CheckFailure)):
            message = str(original) or "Manage Server permission is required."
        elif isinstance(original, discord.Forbidden):
            message = "Discord denied this action. Check the bot's channel and role permissions."
        elif isinstance(original, discord.HTTPException):
            message = "Discord could not send the message. Please try again."
        else:
            self.logger.error(
                "Welcome command failed",
                exc_info=(type(original), original, original.__traceback__),
            )
            message = "The welcome settings could not be updated. Check the bot logs."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)

    async def interaction_check(self, interaction):
        if (
            interaction.guild is None
            or not interaction.user.guild_permissions.manage_guild
        ):
            raise app_commands.CheckFailure(
                "You need Manage Server permission to change welcome and leave settings."
            )
        return True

    def _validate_channel(self, guild, event, settings):
        channel = None
        if settings["channel_id"]:
            channel = guild.get_channel(int(settings["channel_id"]))
            if not isinstance(channel, discord.TextChannel):
                raise ValueError(
                    f"The {event} channel must be an existing text channel in this server."
                )
            if guild.me is None:
                raise ValueError(
                    "The bot's server membership is not ready yet. Please try again."
                )
            permissions = channel.permissions_for(guild.me)
            if not permissions.view_channel or not permissions.send_messages:
                raise ValueError(
                    f"The bot needs View Channel and Send Messages in #{channel.name}."
                )
            if settings["embed"]["enabled"] and not permissions.embed_links:
                raise ValueError(
                    f"The bot needs Embed Links in #{channel.name} to send this embed."
                )
        if (
            settings["enabled"]
            and channel is None
            and not (event == "welcome" and settings["dm_enabled"])
        ):
            raise ValueError(f"Select a {event} channel before enabling messages.")
        return channel

    def _validate_roles(self, guild, settings):
        roles = []
        if settings["role_ids"]:
            if guild.me is None or not guild.me.guild_permissions.manage_roles:
                raise ValueError(
                    "The bot needs Manage Roles before it can assign welcome roles."
                )
            for role_id in settings["role_ids"]:
                role = guild.get_role(int(role_id))
                if (
                    role is None
                    or role.is_default()
                    or role.managed
                    or role >= guild.me.top_role
                ):
                    raise ValueError(
                        "Welcome roles must exist, be unmanaged, and sit below the bot's highest role."
                    )
                if role.permissions.administrator:
                    raise ValueError(
                        "Administrator roles cannot be assigned automatically to new members."
                    )
                roles.append(role)
        return roles

    def validate_delivery(self, guild, event, settings):
        if event not in ("welcome", "leave"):
            raise ValueError("Choose welcome or leave.")
        channel = self._validate_channel(guild, event, settings)
        if event == "welcome":
            self._validate_roles(guild, settings)
        if guild.me is None:
            raise ValueError(
                "The bot's server membership is not ready yet. Please try again."
            )
        build_message(settings, guild.me)
        return channel

    async def _send_channel(self, member, event, settings):
        channel = self._validate_channel(member.guild, event, settings)
        if channel is None:
            return None
        return await channel.send(**build_message(settings, member))

    async def _handle_event(self, member, event):
        try:
            settings = (await asyncio.to_thread(self.store.get, member.guild.id))[event]
        except (ValueError, OSError):
            self.logger.exception(
                "Cannot read %s settings for guild %s", event, member.guild.id
            )
            return
        if not settings["enabled"] or (settings["ignore_bots"] and member.bot):
            return
        if event == "welcome" and settings["role_ids"]:
            try:
                roles = self._validate_roles(member.guild, settings)
                await member.add_roles(
                    *roles, reason="Welcome roles configured by server administrators"
                )
            except (discord.HTTPException, ValueError):
                self.logger.exception(
                    "Cannot assign welcome roles in guild %s", member.guild.id
                )
        if settings["channel_id"]:
            try:
                await self._send_channel(member, event, settings)
            except (discord.HTTPException, ValueError):
                self.logger.exception(
                    "Cannot send %s message in guild %s", event, member.guild.id
                )
        if event == "welcome" and settings["dm_enabled"]:
            try:
                await member.send(**build_message(settings, member))
            except discord.Forbidden:
                self.logger.info(
                    "Welcome DM unavailable for member %s in guild %s",
                    member.id,
                    member.guild.id,
                )
            except (discord.HTTPException, ValueError):
                self.logger.exception(
                    "Cannot send welcome DM in guild %s", member.guild.id
                )

    @commands.Cog.listener()
    async def on_member_join(self, member):
        await self._handle_event(member, "welcome")

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        await self._handle_event(member, "leave")

    async def send_test(self, guild, event):
        if event not in ("welcome", "leave"):
            raise ValueError("Choose welcome or leave.")
        settings = (await asyncio.to_thread(self.store.get, guild.id))[event]
        if not settings["channel_id"]:
            raise ValueError("Choose and save a channel before sending a test message.")
        if guild.me is None:
            raise ValueError(
                "The bot's server membership is not ready yet. Please try again."
            )

        return await self._send_channel(guild.me, event, settings)

    async def _change(self, interaction, event, changes):
        await interaction.response.defer(ephemeral=True)
        settings = await asyncio.to_thread(self.store.get, interaction.guild_id)
        revision = settings.pop("revision")
        settings[event].update(changes)
        if settings[event]["enabled"]:
            self.validate_delivery(interaction.guild, event, settings[event])
        await asyncio.to_thread(
            self.store.save, interaction.guild_id, settings, revision
        )
        await interaction.followup.send(
            f"{event.title()} settings saved. Changes apply to the next member event.",
            ephemeral=True,
        )

    async def _show(self, interaction, event):
        settings = (await asyncio.to_thread(self.store.get, interaction.guild_id))[
            event
        ]
        channel = (
            f"<#{settings['channel_id']}>" if settings["channel_id"] else "Not selected"
        )
        description = (
            f"**Status:** {'Enabled' if settings['enabled'] else 'Disabled'}\n"
            f"**Channel:** {channel}\n"
            f"**Embed:** {'Enabled' if settings['embed']['enabled'] else 'Disabled'}\n"
            f"**Ignore bots:** {'Yes' if settings['ignore_bots'] else 'No'}\n"
            f"**Mention member:** {'Yes' if settings['mention_user'] else 'No'}\n"
        )
        if event == "welcome":
            description += f"**Welcome DMs:** {'Enabled' if settings['dm_enabled'] else 'Disabled'}\n"
            description += f"**Welcome roles:** {len(settings['role_ids'])}\n"
        embed = discord.Embed(
            title=f"{event.title()} settings", description=description, color=0x5865F2
        )
        embed.add_field(
            name="Message template",
            value=settings["content"][:1024] or "Embed only",
            inline=False,
        )
        embed.set_footer(
            text="Use the dashboard to edit templates, appearance, and delivery options."
        )
        await interaction.response.send_message(
            embed=embed,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @welcome.command(
        name="channel",
        description="Select the channel for welcome messages and enable them.",
    )
    async def welcome_channel(
        self, interaction: discord.Interaction, channel: discord.TextChannel
    ):
        await self._change(
            interaction, "welcome", {"channel_id": str(channel.id), "enabled": True}
        )

    @welcome.command(
        name="toggle",
        description="Enable or disable welcome messages and welcome roles.",
    )
    async def welcome_toggle(self, interaction: discord.Interaction, enabled: bool):
        await self._change(interaction, "welcome", {"enabled": enabled})

    @welcome.command(
        name="message",
        description="Change the welcome message. Supports {user}, {server}, and other tokens.",
    )
    async def welcome_message(self, interaction: discord.Interaction, content: str):
        await self._change(interaction, "welcome", {"content": content})

    @welcome.command(
        name="test", description="Send the saved welcome message to its channel."
    )
    async def welcome_test(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        await self.send_test(interaction.guild, "welcome")
        await interaction.followup.send("Welcome test message sent.", ephemeral=True)

    @welcome.command(
        name="settings", description="Show the saved welcome configuration."
    )
    async def welcome_settings(self, interaction: discord.Interaction):
        await self._show(interaction, "welcome")

    @leave.command(
        name="channel",
        description="Select the channel for departure messages and enable them.",
    )
    async def leave_channel(
        self, interaction: discord.Interaction, channel: discord.TextChannel
    ):
        await self._change(
            interaction, "leave", {"channel_id": str(channel.id), "enabled": True}
        )

    @leave.command(name="toggle", description="Enable or disable departure messages.")
    async def leave_toggle(self, interaction: discord.Interaction, enabled: bool):
        await self._change(interaction, "leave", {"enabled": enabled})

    @leave.command(
        name="message",
        description="Change the departure message. Supports {display_name} and {server} tokens.",
    )
    async def leave_message(self, interaction: discord.Interaction, content: str):
        await self._change(interaction, "leave", {"content": content})

    @leave.command(
        name="test", description="Send the saved departure message to its channel."
    )
    async def leave_test(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        await self.send_test(interaction.guild, "leave")
        await interaction.followup.send("Leave test message sent.", ephemeral=True)

    @leave.command(
        name="settings", description="Show the saved departure configuration."
    )
    async def leave_settings(self, interaction: discord.Interaction):
        await self._show(interaction, "leave")


async def setup(bot):
    await bot.add_cog(JoinLeave(bot))
