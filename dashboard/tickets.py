import asyncio
import copy
import hashlib
import io
import json
import re

import discord
from flask import jsonify, send_file
from werkzeug.exceptions import GatewayTimeout, NotFound, ServiceUnavailable

from cogs.ticket_transcripts import MESSAGE_LIMIT
from cogs.tickets import DEFAULT_PANEL, normalize_panel, valid_channel_template
from cogs.welcome_settings import SettingsConflict


def panel_revision(panels):
    serialized = json.dumps(panels, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode()).hexdigest()


def serialize_panels(panels):
    result = []
    for serial, saved in sorted(panels.items(), key=lambda item: int(item[0])):
        panel = normalize_panel(saved)
        for field in ("category_id", "panel_channel_id", "panel_message_id"):
            if panel[field] is not None:
                panel[field] = str(panel[field])
        for field in ("staff_role_ids", "open_ping_role_ids"):
            panel[field] = [str(value) for value in panel[field]]
        result.append({"serial": str(serial), **panel})
    return result


def validate_panels(panels, guild):
    if not isinstance(panels, list) or len(panels) > 100:
        raise ValueError("Ticket panels must be a list of at most 100 panels.")
    result = []
    seen = set()
    for supplied in panels:
        if not isinstance(supplied, dict) or set(supplied) - (
            set(DEFAULT_PANEL) | {"serial"}
        ):
            raise ValueError("A ticket panel contains unknown fields.")
        serial = supplied.get("serial")
        if serial is not None:
            if (
                not isinstance(serial, str)
                or not re.fullmatch(r"[1-9][0-9]{0,9}", serial)
                or serial in seen
            ):
                raise ValueError(
                    "Each existing ticket panel needs a unique serial number."
                )
            seen.add(serial)
        for field in ("staff_role_ids", "open_ping_role_ids"):
            if field in supplied and not isinstance(supplied[field], list):
                raise ValueError("Ticket role selections must be lists of Discord IDs.")
        panel = normalize_panel(
            {key: value for key, value in supplied.items() if key != "serial"}
        )
        for field, limit in {
            "title": 256,
            "description": 4096,
            "button_label": 80,
            "ticket_message": 4096,
            "channel_name": 100,
        }.items():
            value = panel[field]
            if not isinstance(value, str) or not value.strip() or len(value) > limit:
                raise ValueError(
                    f"Panel {field.replace('_', ' ')} must contain 1 to {limit} characters."
                )
        if not valid_channel_template(panel["channel_name"]):
            raise ValueError(
                "Ticket channel names support only {number}, {serial}, and {user}."
            )
        if type(panel["color"]) is not int or not 0 <= panel["color"] <= 0xFFFFFF:
            raise ValueError("Choose a valid ticket embed color.")
        if panel["button_style"] not in ("blurple", "grey", "gray", "green", "red"):
            raise ValueError("Choose a valid ticket button style.")
        if (
            type(panel["max_open_per_user"]) is not int
            or not 1 <= panel["max_open_per_user"] <= 10
        ):
            raise ValueError(
                "The open ticket limit must be a whole number from 1 to 10."
            )
        if type(panel["allow_close_requests"]) is not bool:
            raise ValueError("Close requests must be enabled or disabled.")
        if type(panel["transcript_enabled"]) is not bool:
            raise ValueError("Automatic transcripts must be enabled or disabled.")
        if (
            type(panel["transcript_retention_days"]) is not int
            or not 1 <= panel["transcript_retention_days"] <= 365
        ):
            raise ValueError(
                "Transcript retention must be a whole number from 1 to 365 days."
            )
        category = panel["category_id"]
        if category is not None:
            category_id = snowflake(category, "Ticket category")
            if not isinstance(guild.get_channel(category_id), discord.CategoryChannel):
                raise ValueError("Choose an existing category in this server.")
            panel["category_id"] = category_id
        for field in ("staff_role_ids", "open_ping_role_ids"):
            values = panel[field]
            if not isinstance(values, list) or len(values) > 25:
                raise ValueError("Choose up to 25 ticket roles.")
            role_ids = []
            for value in values:
                role_id = snowflake(value, "Ticket role")
                role = guild.get_role(role_id)
                if role is None or role.is_default():
                    raise ValueError(
                        "Ticket roles must exist in this server and cannot be @everyone."
                    )
                if role_id not in role_ids:
                    role_ids.append(role_id)
            panel[field] = role_ids
        for field in ("panel_channel_id", "panel_message_id"):
            if panel[field] is not None:
                panel[field] = snowflake(panel[field], "Published panel ID")
        result.append((serial, panel))
    return result


def snowflake(value, label):
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[1-9][0-9]{0,19}", value)
        or int(value) >= 2**64
    ):
        raise ValueError(f"{label} must be a valid Discord ID.")
    return int(value)


def register_ticket_routes(app, *, on_bot, guild_for, require_auth, json_body):
    def ticket_cog():
        cog = app.extensions["discord_bot"].get_cog("Ticket")
        if cog is None:
            raise ServiceUnavailable("The tickets module is not loaded.")
        return cog

    def snapshot(cog, guild):
        with cog.ticket_store.document() as document:
            state = document["tickets"].get("guilds", {}).get(str(guild.id), {})
            panels = copy.deepcopy(state.get("panels", {}))
            pending = [
                channel_id
                for channel_id, ticket in state.get("tickets", {}).items()
                if ticket.get("staff_access_pending")
                and ticket.get("status") in {"open", "close_requested"}
            ]
        return {
            "panels": serialize_panels(panels),
            "revision": panel_revision(panels),
            "warnings": [
                f"Staff access for ticket channel {channel_id} is pending. Check permissions, then save or post its panel again."
                for channel_id in pending
            ],
        }

    def transcript_json(record):
        result = dict(record)
        result["download_url"] = (
            f"/api/guilds/{record['guild_id']}/transcripts/{record['id']}/download"
        )
        return result

    def transcript_id(value):
        if not re.fullmatch(r"[a-f0-9]{32}", value):
            raise NotFound("That transcript does not exist.")
        return value

    @app.get("/api/guilds/<guild_id>/transcripts")
    @require_auth
    def list_transcripts(guild_id):
        async def operation():
            guild = guild_for(guild_id)
            records = await asyncio.to_thread(ticket_cog().transcripts.list, guild.id)
            return {
                "transcripts": [transcript_json(record) for record in records],
                "limits": {"message_limit": MESSAGE_LIMIT},
            }

        return jsonify(on_bot(operation))

    @app.get("/api/guilds/<guild_id>/transcripts/<archive_id>/download")
    @require_auth
    def download_transcript(guild_id, archive_id):
        archive_id = transcript_id(archive_id)

        async def operation():
            guild = guild_for(guild_id)
            try:
                return await asyncio.to_thread(
                    ticket_cog().transcripts.read, guild.id, archive_id
                )
            except FileNotFoundError as error:
                raise NotFound(
                    "That transcript does not exist or has expired."
                ) from error

        metadata, content = on_bot(operation)
        response = send_file(
            io.BytesIO(content),
            mimetype="text/html",
            as_attachment=True,
            download_name=f"ticket-{metadata['channel_id']}-{archive_id[:8]}.html",
            max_age=0,
        )
        response.headers["Content-Security-Policy"] = (
            "sandbox; default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
        )
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.delete("/api/guilds/<guild_id>/transcripts/<archive_id>")
    @require_auth
    def delete_transcript(guild_id, archive_id):
        archive_id = transcript_id(archive_id)

        async def operation():
            guild = guild_for(guild_id)
            deleted = await asyncio.to_thread(
                ticket_cog().transcripts.delete, guild.id, archive_id
            )
            if not deleted:
                raise NotFound("That transcript does not exist or has expired.")
            return {"message": "Transcript permanently deleted from this dashboard."}

        return jsonify(on_bot(operation))

    @app.post("/api/guilds/<guild_id>/tickets/<channel_id>/transcript")
    @require_auth
    def export_ticket(guild_id, channel_id):
        channel_id = snowflake(channel_id, "Ticket channel")
        data = json_body()
        if data:
            raise ValueError("This action does not accept export options.")
        from flask import g

        user_id = g.dashboard_user["id"]

        async def operation():
            guild = guild_for(guild_id)
            channel = guild.get_channel(channel_id)
            if not isinstance(channel, discord.TextChannel):
                raise NotFound("That ticket channel does not exist.")
            try:
                archive = await ticket_cog().export_ticket(guild, channel, user_id)
            except asyncio.TimeoutError as error:
                raise GatewayTimeout(
                    "Transcript export timed out. The ticket remains open; try again later."
                ) from error
            return {
                "transcript": transcript_json(archive),
                "message": "Partial transcript saved. Earlier messages were omitted; the ticket remains open."
                if archive["truncated"]
                else "Transcript saved. The ticket remains open.",
            }

        return jsonify(on_bot(operation, timeout=90))

    @app.get("/api/guilds/<guild_id>/tickets")
    @require_auth
    def get_tickets(guild_id):
        async def operation():
            return snapshot(ticket_cog(), guild_for(guild_id))

        return jsonify(on_bot(operation))

    @app.put("/api/guilds/<guild_id>/tickets")
    @require_auth
    def save_tickets(guild_id):
        data = json_body()
        if not isinstance(data.get("revision"), str) or not data["revision"]:
            raise ValueError("Reload the ticket settings before saving.")

        async def operation():
            guild = guild_for(guild_id)
            cog = ticket_cog()
            candidates = validate_panels(data.get("panels"), guild)
            removed = []
            changed = set()
            with cog.ticket_store.document(write=True) as document:
                state = cog._guild_state(document, guild.id)
                if panel_revision(state["panels"]) != data["revision"]:
                    raise SettingsConflict(
                        "Ticket settings changed elsewhere. Reload before saving."
                    )
                updated = {}
                for serial, panel in candidates:
                    if serial is None:
                        if panel["panel_channel_id"] or panel["panel_message_id"]:
                            raise ValueError(
                                "Publish new panels using the Post panel button."
                            )
                        serial = str(state["next_panel_serial"])
                        state["next_panel_serial"] += 1
                    else:
                        previous = state["panels"].get(serial)
                        if previous is None:
                            raise ValueError("An edited ticket panel no longer exists.")
                        cog.preserve_ticket_snapshots(state, serial, previous)
                        for field in ("panel_channel_id", "panel_message_id"):
                            panel[field] = previous.get(field)
                        if panel != normalize_panel(previous):
                            changed.add(serial)
                    updated[serial] = panel
                for serial, panel in state["panels"].items():
                    if serial not in updated:
                        removed.append(copy.deepcopy(panel))
                        cog.retire_panel_snapshots(state, serial, panel)
                state["panels"] = updated
            warnings = []
            for panel in removed:
                if panel.get("panel_channel_id") and panel.get("panel_message_id"):
                    channel = guild.get_channel(panel["panel_channel_id"])
                    if channel:
                        try:
                            message = await channel.fetch_message(
                                panel["panel_message_id"]
                            )
                            embed = cog._panel_embed(normalize_panel(panel))
                            embed.title = f"{panel['title']} (Retired)"[:256]
                            embed.description = "This ticket panel has been removed."
                            await message.edit(embed=embed, view=None)
                        except discord.HTTPException:
                            warnings.append(
                                "A retired panel message could not be updated."
                            )
            for serial, panel in updated.items():
                warnings.extend(await cog.sync_panel_access(guild, int(serial)))
                if (
                    serial in changed
                    and panel.get("panel_channel_id")
                    and panel.get("panel_message_id")
                ):
                    try:
                        await cog.publish_panel(
                            guild,
                            int(serial),
                            guild.get_channel(panel["panel_channel_id"]),
                        )
                    except (discord.HTTPException, ValueError):
                        warnings.append(
                            f"Panel #{serial} was saved. Use Post panel to refresh its Discord message."
                        )
            return {
                **snapshot(cog, guild),
                "message": "Ticket settings saved.",
                "warnings": warnings,
            }

        return jsonify(on_bot(operation, timeout=60))

    @app.post("/api/guilds/<guild_id>/tickets/<serial>/post")
    @require_auth
    def post_panel(guild_id, serial):
        data = json_body()
        channel_id = snowflake(data.get("channel_id"), "Destination channel")
        if not re.fullmatch(r"[1-9][0-9]{0,9}", serial):
            raise NotFound("That ticket panel does not exist.")

        async def operation():
            guild = guild_for(guild_id)
            cog = ticket_cog()
            channel = guild.get_channel(channel_id)
            if not isinstance(channel, discord.TextChannel):
                raise ValueError("Choose a text channel in this server.")
            message = await cog.publish_panel(guild, int(serial), channel)
            warnings = await cog.sync_panel_access(guild, int(serial))
            return {
                **snapshot(cog, guild),
                "message": "Ticket panel published.",
                "message_url": message.jump_url,
                "warnings": warnings,
            }

        return jsonify(on_bot(operation, timeout=30))
