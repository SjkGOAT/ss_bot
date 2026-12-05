import asyncio
import copy
import os
import re
import string
import weakref
from datetime import datetime, timezone
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from cogs.json_store import JsonDocumentStore


DEFAULT_PANEL = {
    "title": "Support Tickets",
    "description": "Open a private ticket with the support team.",
    "color": 0x5865F2,
    "button_label": "Open Ticket",
    "button_style": "green",
    "category_id": None,
    "staff_role_ids": [],
    "open_ping_role_ids": [],
    "ticket_message": "Please describe your issue. A member of the support team will be with you shortly.",
    "channel_name": "ticket-{number}",
    "max_open_per_user": 1,
    "allow_close_requests": True,
    "panel_channel_id": None,
    "panel_message_id": None,
}


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def as_datetime(value):
    result = datetime.fromisoformat(value)
    return result if result.tzinfo else result.replace(tzinfo=timezone.utc)


def channel_name(value):
    value = re.sub(r"[^a-zA-Z0-9-]+", "-", value).strip("-").lower()
    return value[:90] or "ticket"


def button_style(value):
    return {
        "blurple": discord.ButtonStyle.blurple,
        "grey": discord.ButtonStyle.grey,
        "gray": discord.ButtonStyle.grey,
        "green": discord.ButtonStyle.green,
        "red": discord.ButtonStyle.red,
    }.get(value, discord.ButtonStyle.green)


def normalize_panel(panel):
    """Fill fields added in later versions when reading older saved panels."""
    normalized = copy.deepcopy(DEFAULT_PANEL)
    normalized.update(panel or {})
    normalized["staff_role_ids"] = list(normalized.get("staff_role_ids") or [])
    normalized["open_ping_role_ids"] = list(normalized.get("open_ping_role_ids") or [])
    return normalized


def valid_channel_template(value):
    allowed = {"number", "serial", "user"}
    try:
        parts = list(string.Formatter().parse(value))
    except ValueError:
        return False
    return all(
        field is None or (field in allowed and not conversion and not format_spec)
        for _, field, format_spec, conversion in parts
    )


class TicketPanelView(discord.ui.View):
    def __init__(self, cog, guild_id, serial, panel):
        super().__init__(timeout=None)
        button = discord.ui.Button(
            label=panel["button_label"],
            style=button_style(panel["button_style"]),
            custom_id=f"ticket:open:{guild_id}:{serial}",
        )
        button.callback = self.open_ticket
        self.cog = cog
        self.guild_id = guild_id
        self.serial = serial
        self.add_item(button)

    async def open_ticket(self, interaction):
        await self.cog.open_ticket(interaction, self.guild_id, self.serial)


class TicketControlView(discord.ui.View):
    def __init__(self, cog, channel_id):
        super().__init__(timeout=None)
        self.cog = cog
        self.channel_id = channel_id
        request = discord.ui.Button(
            label="Request Close",
            style=discord.ButtonStyle.secondary,
            custom_id=f"ticket:request-close:{channel_id}",
        )
        close = discord.ui.Button(
            label="Close Ticket",
            style=discord.ButtonStyle.danger,
            custom_id=f"ticket:close:{channel_id}",
        )
        cancel = discord.ui.Button(
            label="Cancel Request",
            style=discord.ButtonStyle.secondary,
            custom_id=f"ticket:cancel-close:{channel_id}",
        )
        request.callback = self.request_close
        close.callback = self.close_ticket
        cancel.callback = self.cancel_request
        self.add_item(request)
        self.add_item(close)
        self.add_item(cancel)

    async def request_close(self, interaction):
        await self.cog.request_close(interaction, self.channel_id)

    async def close_ticket(self, interaction):
        await self.cog.close_from_interaction(interaction, self.channel_id)

    async def cancel_request(self, interaction):
        await self.cog.cancel_close_request(interaction, self.channel_id)


class Ticket(commands.Cog):
    ticket = app_commands.Group(
        name="ticket",
        description="Create and manage support tickets.",
        guild_only=True,
    )

    def __init__(self, bot):
        self.bot = bot
        self._opening_locks = weakref.WeakValueDictionary()
        path = os.getenv("TICKETS_JSON_DATABASE") or os.path.join(
            os.path.dirname(os.path.dirname(__file__)), "data", "bot.json"
        )
        self.ticket_store = JsonDocumentStore(path, {
            "version": 1,
            "tickets": {"guilds": {}},
        })

    async def cog_load(self):
        with self.ticket_store.document() as document:
            guilds = copy.deepcopy(document["tickets"].get("guilds", {}))
        for guild_id, state in guilds.items():
            for serial, panel in state.get("panels", {}).items():
                message_id = panel.get("panel_message_id")
                if message_id:
                    self.bot.add_view(
                    TicketPanelView(self, int(guild_id), int(serial), normalize_panel(panel)),
                        message_id=int(message_id),
                    )
            for channel_id, ticket in state.get("tickets", {}).items():
                if ticket.get("status") in {"open", "close_requested", "closing"}:
                    message_id = ticket.get("control_message_id")
                    view = TicketControlView(self, int(channel_id))
                    if message_id:
                        self.bot.add_view(view, message_id=int(message_id))
                    else:
                        self.bot.add_view(view)

    async def cog_unload(self):
        self.ticket_store.close()

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):
        self.close_ticket_channel(channel)

    def _guild_state(self, document, guild_id):
        guilds = document["tickets"].setdefault("guilds", {})
        state = guilds.setdefault(str(guild_id), {
            "next_panel_serial": 1,
            "next_ticket_number": 1,
            "panels": {},
            "tickets": {},
        })
        state.setdefault("next_panel_serial", 1)
        state.setdefault("next_ticket_number", 1)
        state.setdefault("panels", {})
        state.setdefault("tickets", {})
        return state

    def _panel(self, guild_id, serial):
        with self.ticket_store.document() as document:
            panel = document["tickets"]["guilds"].get(str(guild_id), {}).get("panels", {}).get(str(serial))
            return normalize_panel(panel) if panel else None

    def _ticket_panel(self, guild_id, ticket):
        return self._panel(guild_id, ticket["panel_serial"]) or normalize_panel(ticket.get("panel_snapshot"))

    def _find_ticket(self, channel):
        channel_id = str(getattr(channel, "id", channel))
        guild_id = getattr(getattr(channel, "guild", None), "id", None)
        with self.ticket_store.document() as document:
            guilds = document["tickets"].get("guilds", {})
            if guild_id is not None:
                ticket = guilds.get(str(guild_id), {}).get("tickets", {}).get(channel_id)
                if ticket:
                    return int(guild_id), copy.deepcopy(ticket)
            for key, state in guilds.items():
                ticket = state.get("tickets", {}).get(channel_id)
                if ticket:
                    return int(key), copy.deepcopy(ticket)
        return None, None

    def get_ticket_data(self):
        with self.ticket_store.document() as document:
            return copy.deepcopy(document["tickets"])

    def save_ticket_data(self, data):
        with self.ticket_store.document(write=True) as document:
            document["tickets"] = copy.deepcopy(data)

    def get_ticket_info(self, channel):
        return self._find_ticket(channel)[1]

    def is_ticket_channel(self, channel):
        return self.get_ticket_info(channel) is not None

    def get_ticket_user(self, channel):
        info = self.get_ticket_info(channel)
        return self.bot.get_user(info["user_id"]) if info else None

    def get_ticket_age(self, channel):
        info = self.get_ticket_info(channel)
        if not info:
            return None
        return datetime.now(timezone.utc) - as_datetime(info["created_at"])

    def get_ticket_number(self, channel):
        info = self.get_ticket_info(channel)
        return info["ticket_number"] if info else None

    def ticket_exists_for_user(self, user, guild=None, panel_serial=None):
        guild_id = getattr(guild, "id", None)
        with self.ticket_store.document() as document:
            guilds = document["tickets"].get("guilds", {})
            states = [guilds[str(guild_id)]] if guild_id is not None and str(guild_id) in guilds else guilds.values()
            return any(
                ticket.get("user_id") == user.id
                and ticket.get("status") in {"open", "close_requested", "closing"}
                and (panel_serial is None or ticket.get("panel_serial") == panel_serial)
                for state in states
                for ticket in state.get("tickets", {}).values()
            )

    def count_open_tickets(self, user, guild, panel_serial):
        with self.ticket_store.document() as document:
            state = document["tickets"].get("guilds", {}).get(str(guild.id), {})
            return sum(
                ticket.get("user_id") == user.id
                and ticket.get("panel_serial") == panel_serial
                and ticket.get("status") in {"open", "close_requested", "closing"}
                for ticket in state.get("tickets", {}).values()
            )

    def _is_staff(self, member, panel):
        permissions = getattr(member, "guild_permissions", discord.Permissions.none())
        if permissions.administrator or permissions.manage_channels or permissions.manage_guild:
            return True
        role_ids = {role.id for role in getattr(member, "roles", [])}
        return bool(role_ids.intersection(panel.get("staff_role_ids", [])))

    def _panel_embed(self, panel):
        return discord.Embed(
            title=panel["title"],
            description=panel["description"],
            color=panel["color"],
        )

    def _overwrites(self, guild, user, panel):
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
            ),
        }
        for role_id in panel.get("staff_role_ids", []):
            role = guild.get_role(role_id)
            if role:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                )
        for role in getattr(guild, "roles", []):
            if role != guild.default_role and (role.permissions.manage_channels or role.permissions.manage_guild):
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                )
        bot_member = getattr(guild, "me", None)
        if bot_member is not None:
            overwrites[bot_member] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_channels=True,
            )
        return overwrites

    async def create_ticket_channel(self, guild, user, serial):
        panel = self._panel(guild.id, serial)
        if panel is None:
            raise ValueError("That panel does not exist.")
        with self.ticket_store.document(write=True) as document:
            state = self._guild_state(document, guild.id)
            number = state["next_ticket_number"]
            state["next_ticket_number"] += 1
        name = panel["channel_name"].format(number=number, serial=serial, user=user.id)
        category = guild.get_channel(panel["category_id"]) if panel.get("category_id") else None
        kwargs = {
            "overwrites": self._overwrites(guild, user, panel),
            "reason": f"Ticket #{number} opened by {user}",
        }
        if isinstance(category, discord.CategoryChannel):
            kwargs["category"] = category
        channel = await guild.create_text_channel(channel_name(name), **kwargs)
        with self.ticket_store.document(write=True) as document:
            state = self._guild_state(document, guild.id)
            state["tickets"][str(channel.id)] = {
                "guild_id": guild.id,
                "channel_id": channel.id,
                "ticket_number": number,
                "panel_serial": serial,
                "panel_snapshot": copy.deepcopy(panel),
                "user_id": user.id,
                "created_at": now_iso(),
                "status": "open",
                "close_requester_id": None,
                "close_requested_at": None,
                "closed_at": None,
                "closer_id": None,
                "claimed_by": None,
                "control_message_id": None,
            }
        return channel

    async def open_ticket(self, interaction, guild_id, serial):
        panel = self._panel(guild_id, serial)
        if panel is None:
            await interaction.response.send_message("This ticket panel is no longer available.", ephemeral=True)
            return
        if panel.get("panel_message_id") and interaction.message.id != panel["panel_message_id"]:
            await interaction.response.send_message("This panel has been replaced. Use the latest panel message.", ephemeral=True)
            return
        lock_key = (guild_id, interaction.user.id, serial)
        lock = self._opening_locks.setdefault(lock_key, asyncio.Lock())
        async with lock:
            if self.count_open_tickets(interaction.user, interaction.guild, serial) >= panel["max_open_per_user"]:
                await interaction.response.send_message(
                    f"You have reached this panel's limit of {panel['max_open_per_user']} open ticket(s).",
                    ephemeral=True,
                )
                return
            await interaction.response.defer(ephemeral=True)
            channel = None
            try:
                channel = await self.create_ticket_channel(interaction.guild, interaction.user, serial)
                embed = discord.Embed(
                    title=f"Ticket #{self.get_ticket_number(channel)}",
                    description=panel["ticket_message"],
                    color=panel["color"],
                )
                content = " ".join(
                    f"<@&{role_id}>"
                    for role_id in panel.get("open_ping_role_ids", [])
                    if interaction.guild.get_role(role_id)
                )
                message = await channel.send(
                    content=content or None,
                    embed=embed,
                    view=TicketControlView(self, channel.id),
                    allowed_mentions=discord.AllowedMentions(roles=True),
                )
                with self.ticket_store.document(write=True) as document:
                    document["tickets"]["guilds"][str(guild_id)]["tickets"][str(channel.id)]["control_message_id"] = message.id
                await interaction.followup.send(f"Ticket created: {channel.mention}", ephemeral=True)
            except (discord.HTTPException, discord.Forbidden, ValueError) as error:
                if channel is not None:
                    try:
                        await channel.delete(reason="Ticket setup failed")
                        self.close_ticket_channel(channel)
                    except discord.HTTPException:
                        pass
                await interaction.followup.send(f"I could not create the ticket: {error}", ephemeral=True)

    async def request_close(self, interaction, channel_id):
        guild_id, ticket = self._find_ticket(interaction.channel)
        panel = self._ticket_panel(guild_id, ticket) if ticket else None
        if guild_id is None or ticket is None or panel is None or str(channel_id) != str(ticket["channel_id"]):
            await interaction.response.send_message("This is not an active ticket.", ephemeral=True)
            return
        if not panel.get("allow_close_requests", True):
            await interaction.response.send_message("Close requests are disabled for this panel.", ephemeral=True)
            return
        if interaction.user.id != ticket["user_id"] and not self._is_staff(interaction.user, panel):
            await interaction.response.send_message("Only the ticket owner or support staff can request a close.", ephemeral=True)
            return
        if ticket["status"] == "close_requested":
            await interaction.response.send_message("A close request is already pending.", ephemeral=True)
            return
        if ticket["status"] != "open":
            await interaction.response.send_message("This ticket is not open.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        with self.ticket_store.document(write=True) as document:
            record = document["tickets"]["guilds"][str(guild_id)]["tickets"][str(channel_id)]
            record["status"] = "close_requested"
            record["close_requester_id"] = interaction.user.id
            record["close_requested_at"] = now_iso()
        mentions = " ".join(
            f"<@&{role_id}>"
            for role_id in panel.get("staff_role_ids", [])
            if interaction.guild.get_role(role_id)
        )
        try:
            await interaction.channel.send(
                f"{mentions + ' ' if mentions else ''}Close requested by {interaction.user.mention}. "
                "A staff member can approve it with Close Ticket.",
                allowed_mentions=discord.AllowedMentions(roles=True),
            )
        except discord.HTTPException:
            with self.ticket_store.document(write=True) as document:
                record = document["tickets"]["guilds"][str(guild_id)]["tickets"].get(str(channel_id))
                if (record and record.get("status") == "close_requested"
                        and record.get("close_requester_id") == interaction.user.id):
                    record["status"] = "open"
                    record["close_requester_id"] = None
                    record["close_requested_at"] = None
            await interaction.followup.send("I could not notify staff, so the close request was not saved.", ephemeral=True)
            return
        await interaction.followup.send("Your close request has been sent to staff.", ephemeral=True)

    async def cancel_close_request(self, interaction, channel_id):
        guild_id, ticket = self._find_ticket(interaction.channel)
        panel = self._ticket_panel(guild_id, ticket) if ticket else None
        if (guild_id is None or ticket is None or panel is None
                or str(channel_id) != str(ticket["channel_id"])):
            await interaction.response.send_message("This is not an active ticket.", ephemeral=True)
            return
        if not self._is_staff(interaction.user, panel):
            await interaction.response.send_message("Only support staff can cancel a close request.", ephemeral=True)
            return
        if ticket["status"] != "close_requested":
            await interaction.response.send_message("There is no pending close request to cancel.", ephemeral=True)
            return
        with self.ticket_store.document(write=True) as document:
            record = document["tickets"]["guilds"][str(guild_id)]["tickets"][str(channel_id)]
            record["status"] = "open"
            record["close_requester_id"] = None
            record["close_requested_at"] = None
        await interaction.response.send_message("The close request was cancelled.", ephemeral=True)

    async def close_from_interaction(self, interaction, channel_id):
        guild_id, ticket = self._find_ticket(interaction.channel)
        panel = self._ticket_panel(guild_id, ticket) if ticket else None
        if (guild_id is None or ticket is None or panel is None
                or str(channel_id) != str(ticket["channel_id"])
                or ticket["status"] not in {"open", "close_requested", "closing"}):
            await interaction.response.send_message("This is not an active ticket.", ephemeral=True)
            return
        if not self._is_staff(interaction.user, panel):
            await interaction.response.send_message(
                "Only support staff can close a ticket. Use Request Close to ask staff to close it.",
                ephemeral=True,
            )
            return
        await self._delete_ticket(interaction, guild_id, channel_id, interaction.user.id)

    async def _delete_ticket(self, interaction, guild_id, channel_id, closer_id):
        already_closed = False
        with self.ticket_store.document(write=True) as document:
            record = document["tickets"]["guilds"][str(guild_id)]["tickets"].get(str(channel_id))
            if record is None or record["status"] == "closed":
                already_closed = True
            elif record["status"] not in {"open", "close_requested", "closing"}:
                already_closed = True
            else:
                closing_at = record.get("closing_at")
                if record["status"] == "closing" and closing_at:
                    try:
                        if (datetime.now(timezone.utc) - as_datetime(closing_at)).total_seconds() < 60:
                            already_closed = True
                    except (TypeError, ValueError):
                        pass
                if not already_closed:
                    record["closing_previous_status"] = (
                        record.get("closing_previous_status")
                        if record["status"] == "closing"
                        else record["status"]
                    )
                    record["status"] = "closing"
                    record["closer_id"] = closer_id
                    record["closing_at"] = now_iso()
        if already_closed:
            await interaction.response.send_message("This ticket is already closed or closing.", ephemeral=True)
            return
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        deleted = False
        try:
            await interaction.channel.delete(reason=f"Ticket closed by {closer_id}")
            deleted = True
        except discord.NotFound:
            deleted = True
        except discord.HTTPException:
            with self.ticket_store.document(write=True) as document:
                record = document["tickets"]["guilds"][str(guild_id)]["tickets"][str(channel_id)]
                record["status"] = record.pop("closing_previous_status", "open")
                record["closer_id"] = None
                record["closing_at"] = None
            await interaction.followup.send("The channel could not be deleted, so the ticket remains open.", ephemeral=True)
            return
        if deleted:
            with self.ticket_store.document(write=True) as document:
                record = document["tickets"]["guilds"][str(guild_id)]["tickets"][str(channel_id)]
                record["status"] = "closed"
                record["closed_at"] = now_iso()
                record["closing_at"] = None
                record.pop("closing_previous_status", None)
        await interaction.followup.send("Ticket closed.", ephemeral=True)

    def close_ticket_channel(self, channel, closer_id=None):
        guild_id, ticket = self._find_ticket(channel)
        if guild_id is None or ticket is None:
            return False
        with self.ticket_store.document(write=True) as document:
            record = document["tickets"]["guilds"][str(guild_id)]["tickets"][str(channel.id)]
            record["status"] = "closed"
            record["closed_at"] = now_iso()
            if closer_id is not None:
                record["closer_id"] = closer_id
        return True

    @ticket.command(name="panel-create", description="Create a customizable ticket panel.")
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.choices(button_style=[
        app_commands.Choice(name="Blurple", value="blurple"),
        app_commands.Choice(name="Gray", value="gray"),
        app_commands.Choice(name="Green", value="green"),
        app_commands.Choice(name="Red", value="red"),
    ])
    @app_commands.describe(
        title="Panel title.",
        description="Panel description.",
        color="Embed color as a decimal integer.",
        button_label="Open button label.",
        category="Category for new ticket channels.",
        staff_role="Role that can close tickets.",
        max_open="Maximum active tickets per user from this panel.",
        ticket_message="Message posted inside each new ticket.",
        button_style="Color of the panel's open button.",
        open_ping_role="Role notified when a ticket opens.",
        channel_name="Channel template. Supports {number}, {serial}, and {user}.",
        allow_close_requests="Allow owners to request a staff-approved close.",
    )
    async def panel_create(
        self,
        interaction: discord.Interaction,
        title: str = "Support Tickets",
        description: str = "Open a private ticket with the support team.",
        color: int = 0x5865F2,
        button_label: str = "Open Ticket",
        category: Optional[discord.CategoryChannel] = None,
        staff_role: Optional[discord.Role] = None,
        max_open: app_commands.Range[int, 1, 10] = 1,
        ticket_message: str = "Please describe your issue. A member of the support team will be with you shortly.",
        button_style: Optional[app_commands.Choice[str]] = None,
        open_ping_role: Optional[discord.Role] = None,
        channel_name: str = "ticket-{number}",
        allow_close_requests: bool = True,
    ):
        if not 0 <= color <= 0xFFFFFF:
            await interaction.response.send_message("Color must be between 0 and 16777215.", ephemeral=True)
            return
        if (not 1 <= len(title) <= 256 or not 1 <= len(description) <= 4096
                or not 1 <= len(button_label) <= 80 or not 1 <= len(ticket_message) <= 4096
                or not 1 <= len(channel_name) <= 100 or not valid_channel_template(channel_name)):
            await interaction.response.send_message("One of the panel fields exceeds Discord's limits.", ephemeral=True)
            return
        with self.ticket_store.document(write=True) as document:
            state = self._guild_state(document, interaction.guild_id)
            serial = state["next_panel_serial"]
            state["next_panel_serial"] += 1
            panel = copy.deepcopy(DEFAULT_PANEL)
            panel.update({
                "title": title,
                "description": description,
                "color": color,
                "button_label": button_label,
                "button_style": button_style.value if button_style else "green",
                "category_id": category.id if category else None,
                "staff_role_ids": [staff_role.id] if staff_role else [],
                "open_ping_role_ids": [open_ping_role.id] if open_ping_role else [],
                "max_open_per_user": max_open,
                "ticket_message": ticket_message,
                "channel_name": channel_name,
                "allow_close_requests": allow_close_requests,
            })
            state["panels"][str(serial)] = panel
        await interaction.response.send_message(
            f"Created ticket panel #{serial}. Use /ticket panel-post with this serial to publish it.",
            ephemeral=True,
        )

    @ticket.command(name="panel-edit", description="Edit a ticket panel by serial number.")
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.choices(button_style=[
        app_commands.Choice(name="Blurple", value="blurple"),
        app_commands.Choice(name="Gray", value="gray"),
        app_commands.Choice(name="Green", value="green"),
        app_commands.Choice(name="Red", value="red"),
    ])
    async def panel_edit(
        self,
        interaction: discord.Interaction,
        serial: int,
        title: Optional[str] = None,
        description: Optional[str] = None,
        color: Optional[int] = None,
        button_label: Optional[str] = None,
        category: Optional[discord.CategoryChannel] = None,
        staff_role: Optional[discord.Role] = None,
        max_open: Optional[app_commands.Range[int, 1, 10]] = None,
        ticket_message: Optional[str] = None,
        button_style: Optional[app_commands.Choice[str]] = None,
        channel_name: Optional[str] = None,
        allow_close_requests: Optional[bool] = None,
        clear_category: bool = False,
        clear_staff_roles: bool = False,
    ):
        if color is not None and not 0 <= color <= 0xFFFFFF:
            await interaction.response.send_message("Color must be between 0 and 16777215.", ephemeral=True)
            return
        if category is not None and clear_category:
            await interaction.response.send_message("Choose a category or clear_category, not both.", ephemeral=True)
            return
        if staff_role is not None and clear_staff_roles:
            await interaction.response.send_message("Choose a staff role or clear_staff_roles, not both.", ephemeral=True)
            return
        if (title is not None and not 1 <= len(title) <= 256
                or description is not None and not 1 <= len(description) <= 4096
                or button_label is not None and not 1 <= len(button_label) <= 80
                or ticket_message is not None and not 1 <= len(ticket_message) <= 4096
                or channel_name is not None and (not 1 <= len(channel_name) <= 100 or not valid_channel_template(channel_name))):
            await interaction.response.send_message("A panel field is empty, too long, or has an invalid channel-name template.", ephemeral=True)
            return
        with self.ticket_store.document(write=True) as document:
            state = self._guild_state(document, interaction.guild_id)
            panel = state["panels"].get(str(serial))
            if panel is None:
                not_found = True
                updated = None
            else:
                not_found = False
                panel = normalize_panel(panel)
                values = {
                    "title": title,
                    "description": description,
                    "color": color,
                    "button_label": button_label,
                    "max_open_per_user": max_open,
                    "ticket_message": ticket_message,
                    "channel_name": channel_name,
                    "allow_close_requests": allow_close_requests,
                }
                if category is not None:
                    values["category_id"] = category.id
                elif clear_category:
                    values["category_id"] = None
                if button_style is not None:
                    values["button_style"] = button_style.value
                for key, value in values.items():
                    if value is not None:
                        panel[key] = value
                if staff_role is not None:
                    panel["staff_role_ids"] = [staff_role.id]
                elif clear_staff_roles:
                    panel["staff_role_ids"] = []
                updated = copy.deepcopy(panel)
        if not_found:
            await interaction.response.send_message("That panel serial does not exist.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        if updated["panel_message_id"] and updated["panel_channel_id"]:
            target = interaction.guild.get_channel(updated["panel_channel_id"])
            refreshed = True
            if target:
                try:
                    message = await target.fetch_message(updated["panel_message_id"])
                    await message.edit(
                        embed=self._panel_embed(updated),
                        view=TicketPanelView(self, interaction.guild_id, serial, updated),
                    )
                except discord.HTTPException:
                    refreshed = False
            else:
                refreshed = False
        else:
            refreshed = True
        reply = f"Updated ticket panel #{serial}."
        if not refreshed:
            reply += " The saved settings could not be applied to its posted message; run /ticket panel-post to refresh it."
        await interaction.followup.send(reply, ephemeral=True)

    @ticket.command(name="panel-role-add", description="Add a staff or ticket-open notification role to a panel.")
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.choices(role_type=[
        app_commands.Choice(name="Ticket staff", value="staff"),
        app_commands.Choice(name="Open notification", value="ping"),
    ])
    async def panel_role_add(
        self,
        interaction: discord.Interaction,
        serial: int,
        role: discord.Role,
        role_type: app_commands.Choice[str],
    ):
        with self.ticket_store.document(write=True) as document:
            panel = self._guild_state(document, interaction.guild_id)["panels"].get(str(serial))
            if panel is None:
                not_found = True
            else:
                not_found = False
                key = "staff_role_ids" if role_type.value == "staff" else "open_ping_role_ids"
                panel = normalize_panel(panel)
                if role.id not in panel[key]:
                    panel[key].append(role.id)
                saved = copy.deepcopy(panel)
                document["tickets"]["guilds"][str(interaction.guild_id)]["panels"][str(serial)] = saved
        if not_found:
            await interaction.response.send_message("That panel serial does not exist.", ephemeral=True)
            return
        await interaction.response.send_message(f"Added {role.mention} to panel #{serial}.", ephemeral=True)

    @ticket.command(name="panel-role-remove", description="Remove a staff or ticket-open notification role.")
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.choices(role_type=[
        app_commands.Choice(name="Ticket staff", value="staff"),
        app_commands.Choice(name="Open notification", value="ping"),
    ])
    async def panel_role_remove(
        self,
        interaction: discord.Interaction,
        serial: int,
        role: discord.Role,
        role_type: app_commands.Choice[str],
    ):
        with self.ticket_store.document(write=True) as document:
            panel = self._guild_state(document, interaction.guild_id)["panels"].get(str(serial))
            if panel is None:
                not_found = True
            else:
                not_found = False
                key = "staff_role_ids" if role_type.value == "staff" else "open_ping_role_ids"
                panel = normalize_panel(panel)
                panel[key] = [role_id for role_id in panel[key] if role_id != role.id]
                document["tickets"]["guilds"][str(interaction.guild_id)]["panels"][str(serial)] = panel
        if not_found:
            await interaction.response.send_message("That panel serial does not exist.", ephemeral=True)
            return
        await interaction.response.send_message(f"Removed {role.mention} from panel #{serial}.", ephemeral=True)

    @ticket.command(name="panel-list", description="List ticket panels and their serial numbers.")
    @app_commands.checks.has_permissions(administrator=True)
    async def panel_list(self, interaction: discord.Interaction):
        with self.ticket_store.document() as document:
            state = self._guild_state(document, interaction.guild_id)
            panels = copy.deepcopy(state["panels"])
        if not panels:
            await interaction.response.send_message("No ticket panels have been configured.", ephemeral=True)
            return
        embed = discord.Embed(title="Ticket Panels", color=discord.Color.blurple())
        for serial, panel in sorted(panels.items(), key=lambda item: int(item[0]))[:25]:
            embed.add_field(
            name=f"Panel #{serial}: {normalize_panel(panel)['title'][:210]}",
            value=f"Button: {normalize_panel(panel)['button_label']} · Posted: {'yes' if panel.get('panel_message_id') else 'no'}",
                inline=False,
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @ticket.command(name="panel-delete", description="Delete a ticket panel by serial number.")
    @app_commands.checks.has_permissions(administrator=True)
    async def panel_delete(self, interaction: discord.Interaction, serial: int):
        removed = None
        with self.ticket_store.document(write=True) as document:
            state = self._guild_state(document, interaction.guild_id)
            if str(serial) not in state["panels"]:
                not_found = True
            else:
                not_found = False
                removed = normalize_panel(state["panels"].pop(str(serial)))
                for ticket in state.get("tickets", {}).values():
                    if ticket.get("panel_serial") == serial:
                        ticket["panel_snapshot"] = copy.deepcopy(removed)
        if not_found:
            await interaction.response.send_message("That panel serial does not exist.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        if removed.get("panel_channel_id") and removed.get("panel_message_id"):
            target = interaction.guild.get_channel(removed["panel_channel_id"])
            if target:
                try:
                    message = await target.fetch_message(removed["panel_message_id"])
                    retired_embed = self._panel_embed(removed)
                    retired_embed.title = f"{removed['title']} (Retired)"[:256]
                    retired_embed.description = "This ticket panel has been removed."
                    await message.edit(embed=retired_embed, view=None)
                except discord.HTTPException:
                    pass
        await interaction.followup.send(
            f"Deleted ticket panel #{serial}. Existing tickets remain available.",
            ephemeral=True,
        )

    @ticket.command(name="panel-post", description="Post or refresh a ticket panel.")
    @app_commands.checks.has_permissions(administrator=True)
    async def panel_post(
        self,
        interaction: discord.Interaction,
        serial: int,
        channel: Optional[discord.TextChannel] = None,
    ):
        panel = self._panel(interaction.guild_id, serial)
        if panel is None:
            await interaction.response.send_message("That panel serial does not exist.", ephemeral=True)
            return
        target = channel or interaction.channel
        await interaction.response.defer(ephemeral=True)
        try:
            message = None
            if panel.get("panel_message_id") and panel.get("panel_channel_id") == target.id:
                try:
                    message = await target.fetch_message(panel["panel_message_id"])
                except discord.NotFound:
                    message = None
                if message is not None:
                    await message.edit(
                        embed=self._panel_embed(panel),
                        view=TicketPanelView(self, interaction.guild_id, serial, panel),
                    )
            if message is None:
                message = await target.send(
                    embed=self._panel_embed(panel),
                    view=TicketPanelView(self, interaction.guild_id, serial, panel),
                )
        except discord.HTTPException:
            await interaction.followup.send("I could not post or refresh that panel in the selected channel.", ephemeral=True)
            return
        if (panel.get("panel_message_id") and panel.get("panel_channel_id")
                and panel.get("panel_channel_id") != target.id):
            old_channel = interaction.guild.get_channel(panel["panel_channel_id"])
            if old_channel:
                try:
                    old_message = await old_channel.fetch_message(panel["panel_message_id"])
                    await old_message.edit(view=None)
                except discord.HTTPException:
                    pass
        with self.ticket_store.document(write=True) as document:
            state = self._guild_state(document, interaction.guild_id)
            state["panels"][str(serial)]["panel_channel_id"] = target.id
            state["panels"][str(serial)]["panel_message_id"] = message.id
        await interaction.followup.send(
            f"Posted ticket panel #{serial} in {target.mention}.",
            ephemeral=True,
        )

    @ticket.command(name="close", description="Close the current ticket.")
    async def close_ticket(self, interaction: discord.Interaction):
        await self.close_from_interaction(interaction, getattr(interaction.channel, "id", 0))

    @ticket.command(name="request-close", description="Ask support staff to close the current ticket.")
    async def request_close_command(self, interaction: discord.Interaction):
        await self.request_close(interaction, getattr(interaction.channel, "id", 0))

    @ticket.command(name="info", description="Show information about the current ticket.")
    async def ticket_info(self, interaction: discord.Interaction):
        _, info = self._find_ticket(interaction.channel)
        if info is None:
            await interaction.response.send_message("This is not a ticket channel.", ephemeral=True)
            return
        embed = discord.Embed(title=f"Ticket #{info['ticket_number']}", color=discord.Color.blurple())
        embed.add_field(name="Owner", value=f"<@{info['user_id']}>")
        embed.add_field(name="Panel", value=f"#{info['panel_serial']}")
        embed.add_field(name="Status", value=info["status"])
        embed.add_field(name="Created", value=f"<t:{int(as_datetime(info['created_at']).timestamp())}:R>")
        if info.get("close_requested_at"):
            embed.add_field(
                name="Close requested",
                value=f"<t:{int(as_datetime(info['close_requested_at']).timestamp())}:R>",
            )
        if info.get("claimed_by"):
            embed.add_field(name="Claimed by", value=f"<@{info['claimed_by']}>")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @ticket.command(name="claim", description="Claim this ticket as the assigned staff member.")
    async def ticket_claim(self, interaction: discord.Interaction):
        guild_id, info = self._find_ticket(interaction.channel)
        panel = self._ticket_panel(guild_id, info) if info else None
        if not info or not panel or info["status"] not in {"open", "close_requested"}:
            await interaction.response.send_message("This is not an active ticket.", ephemeral=True)
            return
        if not self._is_staff(interaction.user, panel):
            await interaction.response.send_message("Only support staff can claim a ticket.", ephemeral=True)
            return
        claimed_by = info.get("claimed_by")
        if claimed_by and claimed_by != interaction.user.id:
            await interaction.response.send_message(f"This ticket is already claimed by <@{claimed_by}>.", ephemeral=True)
            return
        with self.ticket_store.document(write=True) as document:
            record = document["tickets"]["guilds"][str(guild_id)]["tickets"][str(interaction.channel.id)]
            record["claimed_by"] = interaction.user.id
        await interaction.response.send_message(f"{interaction.user.mention} claimed this ticket.")

    @ticket.command(name="unclaim", description="Remove the staff assignment from this ticket.")
    async def ticket_unclaim(self, interaction: discord.Interaction):
        guild_id, info = self._find_ticket(interaction.channel)
        panel = self._ticket_panel(guild_id, info) if info else None
        if not info or not panel or info["status"] not in {"open", "close_requested"}:
            await interaction.response.send_message("This is not an active ticket.", ephemeral=True)
            return
        if not self._is_staff(interaction.user, panel):
            await interaction.response.send_message("Only support staff can unclaim a ticket.", ephemeral=True)
            return
        permissions = interaction.user.guild_permissions
        if (info.get("claimed_by") not in (None, interaction.user.id)
                and not (permissions.administrator or permissions.manage_channels or permissions.manage_guild)):
            await interaction.response.send_message("Only the assigned staff member or an administrator can unclaim it.", ephemeral=True)
            return
        with self.ticket_store.document(write=True) as document:
            document["tickets"]["guilds"][str(guild_id)]["tickets"][str(interaction.channel.id)]["claimed_by"] = None
        await interaction.response.send_message(f"{interaction.user.mention} unclaimed this ticket.")

    @ticket.command(name="rename", description="Rename this ticket channel.")
    @app_commands.describe(name="New channel name.")
    async def ticket_rename(self, interaction: discord.Interaction, name: str):
        guild_id, info = self._find_ticket(interaction.channel)
        panel = self._ticket_panel(guild_id, info) if info else None
        if not info or not panel or info["status"] not in {"open", "close_requested"}:
            await interaction.response.send_message("This is not an active ticket.", ephemeral=True)
            return
        if not self._is_staff(interaction.user, panel):
            await interaction.response.send_message("Only support staff can rename a ticket.", ephemeral=True)
            return
        if not 1 <= len(name) <= 100:
            await interaction.response.send_message("The channel name must contain 1 to 100 characters.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await interaction.channel.edit(name=channel_name(name), reason=f"Ticket renamed by {interaction.user}")
        except discord.HTTPException:
            await interaction.followup.send("I could not rename the ticket channel.", ephemeral=True)
            return
        await interaction.followup.send("Ticket renamed.", ephemeral=True)

    @ticket.command(name="add-member", description="Give a member access to this ticket.")
    async def ticket_add_member(self, interaction: discord.Interaction, member: discord.Member):
        guild_id, info = self._find_ticket(interaction.channel)
        panel = self._ticket_panel(guild_id, info) if info else None
        if not info or not panel or info["status"] not in {"open", "close_requested"}:
            await interaction.response.send_message("This is not an active ticket.", ephemeral=True)
            return
        if not self._is_staff(interaction.user, panel):
            await interaction.response.send_message("Only support staff can add ticket members.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await interaction.channel.set_permissions(
                member,
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                reason=f"Added to ticket by {interaction.user}",
            )
        except discord.HTTPException:
            await interaction.followup.send("I could not add that member to the ticket.", ephemeral=True)
            return
        await interaction.followup.send(f"Added {member.mention} to this ticket.", ephemeral=True)

    @ticket.command(name="remove-member", description="Remove a member's access to this ticket.")
    async def ticket_remove_member(self, interaction: discord.Interaction, member: discord.Member):
        guild_id, info = self._find_ticket(interaction.channel)
        panel = self._ticket_panel(guild_id, info) if info else None
        if not info or not panel or info["status"] not in {"open", "close_requested"}:
            await interaction.response.send_message("This is not an active ticket.", ephemeral=True)
            return
        if not self._is_staff(interaction.user, panel):
            await interaction.response.send_message("Only support staff can remove ticket members.", ephemeral=True)
            return
        if member.id == info["user_id"]:
            await interaction.response.send_message("The ticket owner cannot be removed.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await interaction.channel.set_permissions(member, overwrite=None, reason=f"Removed from ticket by {interaction.user}")
        except discord.HTTPException:
            await interaction.followup.send("I could not remove that member from the ticket.", ephemeral=True)
            return
        await interaction.followup.send(f"Removed {member.mention} from this ticket.", ephemeral=True)

    @ticket.command(name="list", description="List active tickets in this server.")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ticket_list(self, interaction: discord.Interaction):
        with self.ticket_store.document() as document:
            tickets = copy.deepcopy(
                document["tickets"].get("guilds", {}).get(str(interaction.guild_id), {}).get("tickets", {})
            )
        active = [item for item in tickets.values() if item.get("status") in {"open", "close_requested", "closing"}]
        if not active:
            await interaction.response.send_message("There are no active tickets.", ephemeral=True)
            return
        active.sort(key=lambda item: item.get("ticket_number", 0))
        embed = discord.Embed(title="Active Tickets", color=discord.Color.blurple())
        for item in active[:25]:
            embed.add_field(
                name=f"Ticket #{item['ticket_number']} · Panel #{item['panel_serial']}",
                value=f"Channel: <#{item['channel_id']}> · Owner: <@{item['user_id']}> · Status: {item['status']}",
                inline=False,
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @ticket.command(name="settings", description="Show the configured ticket panels.")
    @app_commands.checks.has_permissions(administrator=True)
    async def ticket_settings(self, interaction: discord.Interaction):
        with self.ticket_store.document() as document:
            state = self._guild_state(document, interaction.guild_id)
            panels = copy.deepcopy(state["panels"])
        if not panels:
            await interaction.response.send_message("No ticket panels have been configured.", ephemeral=True)
            return
        embed = discord.Embed(title="Ticket Configuration", color=discord.Color.blurple())
        for serial, panel in sorted(panels.items(), key=lambda item: int(item[0]))[:25]:
            panel = normalize_panel(panel)
            category_label = f"<#{panel['category_id']}>" if panel["category_id"] else "None"
            embed.add_field(
                name=f"Panel #{serial} — {panel['title'][:220]}",
                value=(
                    f"Button: {panel['button_label']} ({panel['button_style']})\n"
                    f"Color: #{panel['color']:06X} · Max open: {panel['max_open_per_user']}\n"
                    f"Category: {category_label}\n"
                    f"Staff roles: {len(panel['staff_role_ids'])} · Open pings: {len(panel['open_ping_role_ids'])}\n"
                    f"Close requests: {'enabled' if panel['allow_close_requests'] else 'disabled'}\n"
                    f"Channel template: `{panel['channel_name']}`"
                ),
                inline=False,
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Ticket(bot))
