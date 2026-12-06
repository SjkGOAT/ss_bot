import copy
import hashlib
import json
import os
import re
import string
from pathlib import Path
from urllib.parse import urlsplit

import discord

from cogs.json_store import JsonDocumentStore

PLACEHOLDERS = {
    "user": "Member mention",
    "user_name": "Member username",
    "display_name": "Member display name",
    "user_id": "Member ID",
    "server": "Server name",
    "member_count": "Server member count",
    "avatar": "Member avatar URL",
    "server_icon": "Server icon URL",
}
_EMBED_DEFAULT = {
    "enabled": False,
    "title": "",
    "description": "",
    "color": "#5865f2",
    "author": "",
    "footer": "",
    "thumbnail": "avatar",
    "image_url": "",
}
_EVENT_DEFAULT = {
    "enabled": False,
    "channel_id": None,
    "content": "",
    "ignore_bots": True,
    "mention_user": False,
    "delete_after": 0,
    "embed": _EMBED_DEFAULT,
}
DEFAULT_SETTINGS = {
    "welcome": {
        **copy.deepcopy(_EVENT_DEFAULT),
        "content": "Welcome {user} to **{server}**!",
        "dm_enabled": False,
        "role_ids": [],
    },
    "leave": {
        **copy.deepcopy(_EVENT_DEFAULT),
        "content": "**{display_name}** has left **{server}**. We'll miss you!",
    },
}
_TEXT_LIMITS = {"title": 256, "description": 4096, "author": 256, "footer": 2048}


class SettingsConflict(ValueError):
    pass


def _snowflake(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", value):
        raise ValueError(f"{label} must be a Discord ID encoded as a string.")
    if int(value) >= 2**64:
        raise ValueError(f"{label} is outside the Discord ID range.")
    return value


def _check_template(value, limit, label):
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text.")
    if len(value) > limit:
        raise ValueError(f"{label} must be {limit} characters or fewer.")
    try:
        parts = list(string.Formatter().parse(value))
    except ValueError as error:
        raise ValueError(
            f"{label} has an unmatched brace. Use {{{{ and }}}} for literal braces."
        ) from error
    for _, field, format_spec, conversion in parts:
        if field is not None and (
            field not in PLACEHOLDERS or format_spec or conversion
        ):
            raise ValueError(
                f"{label} contains an unsupported placeholder: {{{field}}}."
            )


def _check_url(value, label):
    if not value:
        return
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme in {"http", "https"}
            and parsed.hostname
            and not parsed.username
            and not parsed.password
            and not re.search(r"[\s<>]", value)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(f"{label} must be a complete HTTP or HTTPS image URL.")


def validate_settings(payload):
    if not isinstance(payload, dict):
        raise ValueError("Settings must be a JSON object.")
    if set(payload) - {"welcome", "leave", "revision"}:
        raise ValueError("Settings contain unknown fields.")
    result = copy.deepcopy(DEFAULT_SETTINGS)
    for event in ("welcome", "leave"):
        supplied = payload.get(event, {})
        if not isinstance(supplied, dict):
            raise ValueError(f"{event.title()} settings must be an object.")
        if set(supplied) - set(result[event]):
            raise ValueError(f"{event.title()} settings contain unknown fields.")
        config = result[event]
        config.update(
            copy.deepcopy(
                {key: value for key, value in supplied.items() if key != "embed"}
            )
        )
        embed = supplied.get("embed", {})
        if not isinstance(embed, dict) or set(embed) - set(_EMBED_DEFAULT):
            raise ValueError(
                f"{event.title()} embed must be an object with known fields."
            )
        config["embed"].update(copy.deepcopy(embed))
        for field in ("enabled", "ignore_bots", "mention_user"):
            if type(config[field]) is not bool:
                raise ValueError(f"{event.title()} {field} must be true or false.")
        if config["channel_id"] is not None:
            _snowflake(config["channel_id"], f"{event.title()} channel")
        delay = config["delete_after"]
        if type(delay) is not int or not 0 <= delay <= 3600:
            raise ValueError(
                f"{event.title()} delete_after must be an integer from 0 to 3600."
            )
        _check_template(config["content"], 2000, f"{event.title()} message")
        if event == "welcome":
            if type(config["dm_enabled"]) is not bool:
                raise ValueError("Welcome dm_enabled must be true or false.")
            roles = config["role_ids"]
            if not isinstance(roles, list) or len(roles) > 25:
                raise ValueError("Choose at most 25 welcome roles.")
            for role_id in roles:
                _snowflake(role_id, "Welcome role")
            config["role_ids"] = list(dict.fromkeys(roles))
        embed = config["embed"]
        if type(embed["enabled"]) is not bool:
            raise ValueError(f"{event.title()} embed enabled must be true or false.")
        for field, limit in _TEXT_LIMITS.items():
            _check_template(embed[field], limit, f"{event.title()} embed {field}")
        if not isinstance(embed["color"], str) or not re.fullmatch(
            r"#[0-9a-fA-F]{6}", embed["color"]
        ):
            raise ValueError(
                f"{event.title()} embed color must be a six-digit hex color, such as #5865f2."
            )
        embed["color"] = embed["color"].lower()
        if embed["thumbnail"] not in ("none", "avatar", "server"):
            raise ValueError(
                f"{event.title()} thumbnail must be none, avatar, or server."
            )
        _check_template(embed["image_url"], 2048, f"{event.title()} image URL")
        if embed["image_url"] not in ("{avatar}", "{server_icon}"):
            _check_url(embed["image_url"], f"{event.title()} image URL")
        if sum(len(embed[field]) for field in _TEXT_LIMITS) > 6000:
            raise ValueError(
                f"{event.title()} embed text cannot exceed 6000 characters in total."
            )
        meaningful_embed = any(embed[field].strip() for field in _TEXT_LIMITS) or (
            embed["image_url"] or embed["thumbnail"] != "none"
        )
        if not config["content"].strip() and not (
            embed["enabled"] and meaningful_embed
        ):
            raise ValueError(
                f"{event.title()} needs a message or an embed with content."
            )
        if (
            config["enabled"]
            and config["channel_id"] is None
            and not (event == "welcome" and config["dm_enabled"])
        ):
            raise ValueError(f"Choose a {event} channel before enabling messages.")
    return result


def _revision(settings):
    serialized = json.dumps(
        settings, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


class WelcomeSettingsStore:
    def __init__(self, root=None):
        default = Path(__file__).resolve().parent.parent / "configs"
        self.root = (
            Path(root or os.getenv("SS_CONFIG_DIR") or default).expanduser().resolve()
        )

    def _document(self, guild_id):
        guild_id = _snowflake(str(guild_id), "Server")
        return JsonDocumentStore(self.root / f"{guild_id}.json", {})

    @staticmethod
    def _settings(document):
        saved = document.get("join_leave")
        if saved is None:
            saved = copy.deepcopy(DEFAULT_SETTINGS)
            legacy = document.get("welcome_channel")
            if legacy is not None:
                saved["welcome"]["channel_id"] = str(legacy)
                saved["welcome"]["enabled"] = True
        return validate_settings(saved)

    def get(self, guild_id):
        with self._document(guild_id).document() as document:
            settings = self._settings(document)
        return {**settings, "revision": _revision(settings)}

    def save(self, guild_id, payload, expected_revision=None):
        settings = validate_settings(payload)
        with self._document(guild_id).document(write=True) as document:
            current = self._settings(document)
            if expected_revision is not None and expected_revision != _revision(
                current
            ):
                raise SettingsConflict(
                    "Settings changed elsewhere. Reload the latest settings before saving."
                )
            document["join_leave"] = settings
            document.pop("welcome_channel", None)
        return {**copy.deepcopy(settings), "revision": _revision(settings)}


def template_values(member):
    guild = member.guild
    icon = getattr(guild, "icon", None)
    avatar = getattr(member, "display_avatar", None)

    def safe(value):
        return discord.utils.escape_mentions(discord.utils.escape_markdown(str(value)))

    return {
        "user": f"<@{member.id}>",
        "user_name": safe(member.name),
        "display_name": safe(member.display_name),
        "user_id": str(member.id),
        "server": safe(guild.name),
        "member_count": str(guild.member_count or 0),
        "avatar": str(avatar.url) if avatar else "",
        "server_icon": str(icon.url) if icon else "",
    }


def render_template(text, member):
    _check_template(text, 10000, "Message template")
    return text.format_map(template_values(member))


def build_message(settings, member):
    content = render_template(settings["content"], member)
    if len(content) > 2000:
        raise ValueError(
            "The rendered message exceeds Discord's 2000-character limit. Shorten the template."
        )
    config = settings["embed"]
    embed = None
    if config["enabled"]:
        rendered = {
            field: render_template(config[field], member) for field in _TEXT_LIMITS
        }
        for field, limit in _TEXT_LIMITS.items():
            if len(rendered[field]) > limit:
                raise ValueError(
                    f"The rendered embed {field} exceeds Discord's {limit}-character limit."
                )
        embed = discord.Embed(
            title=rendered["title"] or None,
            description=rendered["description"] or None,
            color=int(config["color"][1:], 16),
        )
        if rendered["author"]:
            embed.set_author(name=rendered["author"])
        if rendered["footer"]:
            embed.set_footer(text=rendered["footer"])
        values = template_values(member)
        thumbnail = {
            "none": "",
            "avatar": values["avatar"],
            "server": values["server_icon"],
        }[config["thumbnail"]]
        if thumbnail:
            embed.set_thumbnail(url=thumbnail)
        image_url = render_template(config["image_url"], member)
        if image_url:
            _check_url(image_url, "Rendered image URL")
            embed.set_image(url=image_url)
        if len(embed) > 6000:
            raise ValueError(
                "The rendered embed exceeds Discord's 6000-character total limit."
            )
        if not any(rendered.values()) and not thumbnail and not image_url:
            embed = None
    if not content.strip() and embed is None:
        raise ValueError(
            "The rendered message is empty. Add message text or embed content."
        )
    return {
        "content": content or None,
        "embed": embed,
        "allowed_mentions": discord.AllowedMentions(
            everyone=False,
            roles=False,
            replied_user=False,
            users=[discord.Object(id=member.id)] if settings["mention_user"] else False,
        ),
        "delete_after": settings["delete_after"] or None,
    }
