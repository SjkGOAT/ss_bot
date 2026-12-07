"""Authenticated webhook creation and a Discord message composer."""

import asyncio
import copy
import re
from datetime import datetime
from urllib.parse import urlsplit

import aiohttp
import discord
from flask import g, jsonify
from werkzeug.exceptions import BadGateway, Forbidden, NotFound

_SNOWFLAKE = re.compile(r"[1-9][0-9]{0,19}\Z")
_WEBHOOK_URL = re.compile(
    r"https://(?:(?:canary|ptb)\.)?discord(?:app)?\.com/api/"
    r"(?:v[0-9]+/)?webhooks/([1-9][0-9]{16,19})/([A-Za-z0-9._-]{60,200})/?\Z"
)


def snowflake(value, label):
    if (
        not isinstance(value, str)
        or not _SNOWFLAKE.fullmatch(value)
        or int(value) >= 2**64
    ):
        raise ValueError(f"{label} must be a valid Discord ID.")
    return int(value)


def text(value, label, maximum, *, required=False):
    if not isinstance(value, str) or len(value) > maximum:
        raise ValueError(f"{label} must be text with at most {maximum:,} characters.")
    if required and not value.strip():
        raise ValueError(f"{label} cannot be empty.")
    return value


def media_url(value, label):
    text(value, label, 2048, required=True)
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme in {"https", "http"}
            and parsed.hostname
            and parsed.username is None
            and parsed.password is None
            and not any(character.isspace() for character in value)
        )
        _ = parsed.port  # Access validates malformed/out-of-range ports.
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(f"{label} must be an HTTP or HTTPS URL.")
    return value


def normalize_webhook_url(value):
    if not isinstance(value, str):
        raise ValueError("Provide a Discord webhook URL.")  # noqa: TRY004 - invalid API input returns HTTP 400
    matched = _WEBHOOK_URL.fullmatch(value.strip())
    if matched is None or int(matched[1]) >= 2**64:
        raise ValueError(
            "Use a complete HTTPS Discord webhook URL, including its token."
        )
    # discord.py accepts the unversioned path. It builds its own Discord API
    # request; user input is never used as an arbitrary HTTP destination.
    return f"https://discord.com/api/webhooks/{matched[1]}/{matched[2]}"


def validate_embed(supplied, index):
    label = f"Embed {index}"
    allowed = {
        "type",
        "title",
        "description",
        "url",
        "color",
        "timestamp",
        "author",
        "footer",
        "fields",
        "image",
        "thumbnail",
    }
    if not isinstance(supplied, dict) or set(supplied) - allowed:
        raise ValueError(f"{label} contains unsupported fields.")
    embed = copy.deepcopy(supplied)
    if embed.get("type", "rich") != "rich":
        raise ValueError(f"{label} must be a rich embed.")
    embed.pop("type", None)
    for key, maximum in (("title", 256), ("description", 4096)):
        if key in embed:
            text(embed[key], f"{label} {key}", maximum)
    if "url" in embed:
        media_url(embed["url"], f"{label} title URL")
    if "color" in embed and (
        type(embed["color"]) is not int or not 0 <= embed["color"] <= 0xFFFFFF
    ):
        raise ValueError(f"{label} color must be a whole number from 0 to 16777215.")
    if "timestamp" in embed:
        value = embed["timestamp"]
        try:
            if not isinstance(value, str) or "T" not in value or len(value) > 40:
                raise ValueError
            datetime.fromisoformat(value)
        except ValueError:
            raise ValueError(f"{label} timestamp must be an ISO 8601 date and time.")
    for key in ("image", "thumbnail"):
        if key in embed:
            image = embed[key]
            if not isinstance(image, dict) or set(image) != {"url"}:
                raise ValueError(f"{label} {key} must contain a URL.")
            media_url(image["url"], f"{label} {key}")
    for key, required, maximum, allowed in (
        ("author", "name", 256, {"name", "url", "icon_url"}),
        ("footer", "text", 2048, {"text", "icon_url"}),
    ):
        if key not in embed:
            continue
        item = embed[key]
        if not isinstance(item, dict) or required not in item or set(item) - allowed:
            raise ValueError(
                f"{label} {key} must include {required} and supported URLs."
            )
        text(item[required], f"{label} {key} {required}", maximum, required=True)
        for url in ("url", "icon_url"):
            if url in item:
                media_url(item[url], f"{label} {key} {url}")
    if "fields" in embed:
        fields = embed["fields"]
        if not isinstance(fields, list) or len(fields) > 25:
            raise ValueError(f"{label} can contain at most 25 fields.")
        for field in fields:
            if (
                not isinstance(field, dict)
                or not {"name", "value"} <= set(field)
                or set(field) - {"name", "value", "inline"}
            ):
                raise ValueError(
                    f"Every field in {label.lower()} needs a name and value."
                )
            text(field["name"], f"{label} field name", 256, required=True)
            text(field["value"], f"{label} field value", 1024, required=True)
            if "inline" in field and type(field["inline"]) is not bool:
                raise ValueError(f"{label} field inline must be true or false.")
    if not any(
        embed.get(key)
        for key in (
            "title",
            "description",
            "author",
            "footer",
            "fields",
            "image",
            "thumbnail",
        )
    ):
        raise ValueError(f"{label} needs text, fields, or an image.")
    return embed


def validate_message(data):
    """Return send kwargs without accepting arbitrary Discord API parameters."""
    allowed = {
        "webhook_id",
        "webhook_url",
        "content",
        "embeds",
        "username",
        "avatar_url",
        "tts",
        "silent",
    }
    if not isinstance(data, dict) or set(data) - allowed:
        raise ValueError("The webhook message contains unsupported fields.")
    selected = bool(data.get("webhook_id"))
    custom = bool(data.get("webhook_url"))
    if selected == custom:
        raise ValueError("Choose a server webhook or enter one webhook URL.")
    if selected:
        snowflake(data["webhook_id"], "Webhook")
    else:
        normalize_webhook_url(data["webhook_url"])
    result = {"content": text(data.get("content", ""), "Message", 2000)}
    supplied = data.get("embeds", [])
    if not isinstance(supplied, list) or len(supplied) > 10:
        raise ValueError("A message can contain at most 10 embeds.")
    embeds = [validate_embed(embed, index) for index, embed in enumerate(supplied, 1)]
    result["embeds"] = [discord.Embed.from_dict(embed) for embed in embeds]
    if sum(len(embed) for embed in result["embeds"]) > 6000:
        raise ValueError(
            "All embeds together must contain at most 6,000 text characters."
        )
    if not result["content"].strip() and not embeds:
        raise ValueError("Add a message or at least one embed before sending.")
    for key in ("tts", "silent"):
        value = data.get(key, False)
        if type(value) is not bool:
            raise ValueError(f"{key.upper()} must be true or false.")
        result[key] = value
    if "username" in data:
        username = text(data["username"], "Webhook username", 80)
        if username:
            text(username, "Webhook username", 80, required=True)
            result["username"] = username
    if "avatar_url" in data and data["avatar_url"] != "":
        result["avatar_url"] = media_url(data["avatar_url"], "Webhook avatar")
    result["allowed_mentions"] = discord.AllowedMentions.none()
    result["wait"] = True
    return result


def webhook_info(webhook):
    avatar = webhook.avatar
    return {
        "id": str(webhook.id),
        "name": webhook.name or "Webhook",
        "channel_id": str(webhook.channel_id),
        "avatar_url": str(avatar.url) if avatar else None,
    }


def register_webhook_routes(app, *, on_bot, guild_for, require_auth, json_body):
    bot = app.extensions["discord_bot"]

    def permissions(guild, channel):
        return (
            channel.permissions_for(guild.me)
            if guild.me
            else discord.Permissions.none()
        )

    def channel_for(guild, channel_id, *, manage=False):
        channel = guild.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            raise ValueError("Choose an existing text channel in this server.")  # noqa: TRY004 - invalid API input returns HTTP 400
        access = permissions(guild, channel)
        if not access.view_channel or (manage and not access.manage_webhooks):
            raise Forbidden(
                "The bot needs View Channel and Manage Webhooks in this channel."
            )
        return channel

    async def incoming_webhooks(guild):
        eligible = [
            channel
            for channel in guild.text_channels
            if permissions(guild, channel).view_channel
            and permissions(guild, channel).manage_webhooks
        ]
        if not eligible:
            return []
        if guild.me.guild_permissions.manage_webhooks:
            hooks = await guild.webhooks()
        else:
            semaphore = asyncio.Semaphore(4)

            async def channel_hooks(channel):
                async with semaphore:
                    return await channel.webhooks()

            batches = await asyncio.gather(
                *(channel_hooks(channel) for channel in eligible)
            )
            hooks = [hook for batch in batches for hook in batch]
        channel_ids = {channel.id for channel in eligible}
        return [
            hook
            for hook in hooks
            if hook.type is discord.WebhookType.incoming
            and hook.token
            and hook.channel_id in channel_ids
            and hook.guild_id == guild.id
        ]

    def discord_error(error):
        if isinstance(error, discord.Forbidden):
            return Forbidden(
                "Discord denied this action. Check the webhook and bot channel permissions."
            )
        if isinstance(error, discord.NotFound):
            return NotFound(
                "This webhook no longer exists. Refresh the list or check its URL."
            )
        return BadGateway(
            "Discord could not complete the webhook request. Check the message and try again."
        )

    @app.get("/api/guilds/<guild_id>/webhooks")
    @require_auth
    def get_webhooks(guild_id):
        async def operation():
            guild = guild_for(guild_id)
            try:
                hooks = await incoming_webhooks(guild)
            except (discord.HTTPException, aiohttp.ClientError) as error:
                raise discord_error(error) from None
            return {
                "channels": [
                    {
                        "id": str(channel.id),
                        "name": channel.name,
                        "can_manage_webhooks": permissions(
                            guild, channel
                        ).manage_webhooks,
                    }
                    for channel in guild.text_channels
                    if permissions(guild, channel).view_channel
                ],
                "webhooks": [webhook_info(hook) for hook in hooks],
            }

        return jsonify(on_bot(operation, timeout=20))

    @app.post("/api/guilds/<guild_id>/webhooks")
    @require_auth
    def create_webhook(guild_id):
        data = json_body()
        if set(data) != {"channel_id", "name"}:
            raise ValueError("Provide a channel and a webhook name.")
        channel_id = snowflake(data["channel_id"], "Channel")
        name = text(data["name"], "Webhook name", 80, required=True).strip()
        actor_id = g.dashboard_user["id"]

        async def operation():
            guild = guild_for(guild_id)
            channel = channel_for(guild, channel_id, manage=True)
            try:
                hook = await channel.create_webhook(
                    name=name,
                    reason=f"Dashboard webhook created by Discord user {actor_id}",
                )
            except (discord.HTTPException, aiohttp.ClientError) as error:
                raise discord_error(error) from None
            return {"webhook": webhook_info(hook), "message": "Webhook created."}

        return jsonify(on_bot(operation, timeout=20)), 201

    @app.post("/api/guilds/<guild_id>/webhooks/send")
    @require_auth
    def send_webhook(guild_id):
        data = json_body()
        kwargs = validate_message(data)
        custom_url = (
            normalize_webhook_url(data["webhook_url"])
            if data.get("webhook_url")
            else None
        )

        async def operation():
            guild = guild_for(guild_id)
            try:
                if custom_url:
                    hook = await discord.Webhook.from_url(custom_url, client=bot).fetch(
                        prefer_auth=False
                    )
                    if hook.guild_id != guild.id:
                        raise Forbidden("This webhook belongs to a different server.")
                    channel_for(guild, hook.channel_id)
                else:
                    hook_id = int(data["webhook_id"])
                    hook = next(
                        (
                            item
                            for item in await incoming_webhooks(guild)
                            if item.id == hook_id
                        ),
                        None,
                    )
                    if hook is None:
                        raise NotFound(
                            "Choose an available incoming webhook in this server."
                        )
                    channel_for(guild, hook.channel_id, manage=True)
                message = await hook.send(**kwargs)
                return {
                    "message": "Webhook message sent.",
                    "message_url": message.jump_url,
                }
            except (discord.HTTPException, aiohttp.ClientError) as error:
                raise discord_error(error) from None

        return jsonify(on_bot(operation, timeout=20))
