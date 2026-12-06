import asyncio
import logging

import discord
from flask import g, jsonify
from werkzeug.exceptions import Forbidden

from cogs.bot_settings import BotSettingsStore, validate_settings
from cogs.welcome_settings import SettingsConflict

logger = logging.getLogger(__name__)


def register_general_routes(app, *, on_bot, guild_for, require_auth, json_body):
    bot = app.extensions["discord_bot"]
    store = getattr(bot, "settings_store", None) or BotSettingsStore()
    app.extensions["bot_settings_store"] = store
    mutation_lock = asyncio.Lock()

    @app.get("/api/guilds/<guild_id>/general")
    @require_auth
    def get_general(guild_id):
        async def operation():
            guild_for(guild_id)
            return await asyncio.to_thread(store.get, guild_id)

        return jsonify(on_bot(operation))

    @app.put("/api/guilds/<guild_id>/general")
    @require_auth
    def save_general(guild_id):
        data = json_body()
        if set(data) != {"settings", "revision"}:
            raise ValueError("Provide settings and their revision.")
        candidate = validate_settings(data["settings"])
        if not isinstance(data["revision"], str) or not data["revision"]:
            raise ValueError("Reload the settings before saving.")
        can_manage_bot = bool(getattr(g, "can_manage_bot", False))

        async def operation():
            guild = guild_for(guild_id)
            async with mutation_lock:
                return await apply_settings(guild)

        async def apply_settings(guild):
            previous = await asyncio.to_thread(store.get, guild_id)
            if previous["revision"] != data["revision"]:
                raise SettingsConflict(
                    "These settings changed elsewhere. Reload the latest settings before saving."
                )
            activity_changed = (
                candidate["general"]["activity"]
                != previous["settings"]["general"]["activity"]
            )
            if activity_changed and not can_manage_bot:
                raise Forbidden(
                    "Only the bot owner can change its activity across all servers."
                )
            for channel_id in candidate["messages"]["ignored_channels"]:
                if (
                    guild.get_channel(int(channel_id)) is None
                    and channel_id
                    not in previous["settings"]["messages"]["ignored_channels"]
                ):
                    raise ValueError(
                        "An ignored channel no longer exists in this server."
                    )
            for role_id in candidate["messages"]["ignored_roles"]:
                if (
                    guild.get_role(int(role_id)) is None
                    and role_id not in previous["settings"]["messages"]["ignored_roles"]
                ):
                    raise ValueError("An ignored role no longer exists in this server.")
            saved = await asyncio.to_thread(
                store.save, guild_id, candidate, data["revision"]
            )
            if activity_changed:
                activity = candidate["general"]["activity"]
                try:
                    await bot.change_presence(
                        activity=discord.Game(name=activity) if activity else None
                    )
                except (discord.HTTPException, OSError):
                    logger.exception(
                        "Saved bot activity could not be applied to Discord"
                    )
                    saved["message"] = (
                        "Settings saved. Bot activity will update when Discord reconnects."
                    )
            return saved

        return jsonify(on_bot(operation))
