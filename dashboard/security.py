import asyncio
import copy
import hashlib
import json
import re
import time
import unicodedata

import discord
from flask import jsonify, request
from werkzeug.exceptions import NotFound, ServiceUnavailable

from cogs.security import (
    DANGEROUS_PERMISSIONS,
    DEFAULTS,
    LIMITS,
    REQUIRED_PERMISSIONS,
    protection_role_fields,
)
from cogs.welcome_settings import SettingsConflict

CHANNEL_FIELDS = ("log_channel", "verification_channel")
ROLE_FIELDS = ("quarantine_role", "unverified_role", "verified_role")
ID_LIST_FIELDS = ("trusted_users", "trusted_roles", "exempt_channels", "exempt_roles")
SNOWFLAKE = re.compile(r"[1-9][0-9]{0,19}\Z")


def security_revision(settings):
    value = json.dumps(
        settings, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def security_json(settings):
    result = copy.deepcopy(settings)
    for key in (*CHANNEL_FIELDS, *ROLE_FIELDS):
        result[key] = str(result[key]) if result[key] is not None else None
    for key in ID_LIST_FIELDS:
        result[key] = [str(value) for value in result[key]]
    return result


def snowflake(value, label):
    if (
        not isinstance(value, str)
        or not SNOWFLAKE.fullmatch(value)
        or int(value) > 2**64 - 1
    ):
        raise ValueError(f"{label}: enter a valid Discord ID as text.")
    return int(value)


def validate_security_settings(payload):
    if not isinstance(payload, dict) or set(payload) != set(DEFAULTS):
        raise ValueError(
            "Send all security settings, with no unknown fields. Reload the server and try again."
        )
    result = copy.deepcopy(payload)
    for key, default in DEFAULTS.items():
        label = key.replace("_", " ").capitalize()
        value = result[key]
        if type(default) is bool:
            if type(value) is not bool:
                raise ValueError(f"{label} must be on or off.")
        elif key in LIMITS:
            minimum, maximum = LIMITS[key]
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(
                    f"{label} must be a whole number from {minimum} to {maximum}."
                )
        elif key in (*CHANNEL_FIELDS, *ROLE_FIELDS):
            if value is not None:
                result[key] = snowflake(value, label)
        elif key in ID_LIST_FIELDS:
            if not isinstance(value, list) or len(value) > 100:
                raise ValueError(f"{label} must contain at most 100 Discord IDs.")
            result[key] = list(dict.fromkeys(snowflake(item, label) for item in value))
        elif key in ("blocked_words", "blocked_extensions"):
            if not isinstance(value, list) or len(value) > 100:
                raise ValueError(f"{label} must contain at most 100 entries.")
            normalized = []
            for item in value:
                if not isinstance(item, str) or not 1 <= len(item) <= 100:
                    raise ValueError(
                        f"{label}: each entry must contain 1 to 100 characters."
                    )
                item = unicodedata.normalize("NFKC", item).strip().casefold()
                if not item:
                    raise ValueError(f"{label} cannot contain empty entries.")
                if key == "blocked_extensions":
                    item = "." + item.lstrip(".")
                    if not re.fullmatch(r"\.[a-z0-9]{1,16}", item):
                        raise ValueError(
                            "Blocked extensions must look like .exe or .zip."
                        )
                normalized.append(item)
            result[key] = list(dict.fromkeys(normalized))
        elif key == "nuke_action" and value not in ("quarantine", "kick", "ban"):
            raise ValueError("Anti-nuke action must be quarantine, kick, or ban.")
    return result


def validate_guild_settings(cog, guild, candidate, current):
    for key in CHANNEL_FIELDS:
        active = (
            candidate["enabled"] if key == "log_channel" else candidate["verification"]
        )
        changed = candidate[key] != current[key]
        if candidate[key] is not None and (active or changed):
            channel = guild.get_channel(candidate[key])
            if active:
                cog.validate_message_channel(guild, channel)
            elif not isinstance(channel, discord.TextChannel):
                raise ValueError("Choose an existing text channel in this server.")
    if (
        candidate["verification"]
        and candidate["log_channel"] is not None
        and candidate["log_channel"] == candidate["verification_channel"]
    ):
        raise ValueError("Choose separate logging and verification channels.")
    for key in ROLE_FIELDS:
        active = (
            candidate["enabled"]
            if key == "quarantine_role"
            else candidate["verification"]
        )
        if (
            candidate[key] is not None
            and (active or candidate[key] != current[key])
            and not cog.safe_role(guild.get_role(candidate[key]))
        ):
            raise ValueError(
                f"Choose a safe {key.replace('_', ' ')} below the bot's role, without management permissions."
            )
    roles = [candidate[key] for key in ROLE_FIELDS if candidate[key] is not None]
    if candidate["verification"] and len(roles) != len(set(roles)):
        raise ValueError(
            "Quarantine, unverified, and verified roles must be different roles."
        )
    if candidate["enabled"]:
        cog.validate_setup_permissions(guild)
        if candidate["quarantine_role"] is None:
            raise ValueError(
                "Run core security setup first, or select a valid quarantine role."
            )
    if candidate["verification"] and any(
        candidate[key] is None for key in protection_role_fields(candidate)
    ):
        raise ValueError(
            "Set up verification first, or select valid quarantine, unverified, and verified roles."
        )
    if candidate["verification"] and candidate["verification_channel"] is None:
        raise ValueError("Choose a verification channel before enabling verification.")
    if candidate["quarantine_role"] != current["quarantine_role"] and cog.store.states(
        guild.id, "quarantine"
    ):
        raise ValueError(
            "Release existing quarantines before changing the quarantine role."
        )
    if candidate["unverified_role"] != current["unverified_role"] and (
        cog.store.states(guild.id, "pending")
        or any(
            state.get("pending")
            for _, state in cog.store.states(guild.id, "quarantine")
        )
    ):
        raise ValueError(
            "Release or verify pending members before changing the unverified role."
        )
    for key in ("trusted_roles", "exempt_roles"):
        for role_id in candidate[key]:
            if not candidate["enabled"] and role_id in current[key]:
                continue
            role = guild.get_role(role_id)
            if role is None or role.is_default() or role_id in roles:
                raise ValueError(
                    f"{key.replace('_', ' ').capitalize()}: choose existing roles other than @everyone or protection roles."
                )
    for channel_id in candidate["exempt_channels"]:
        if not candidate["enabled"] and channel_id in current["exempt_channels"]:
            continue
        if not isinstance(guild.get_channel(channel_id), discord.TextChannel):
            raise ValueError("Exempt channels must be text channels in this server.")
    for member_id in candidate["trusted_users"]:
        if cog.store.get_state(guild.id, "quarantine", member_id):
            raise ValueError("Release a quarantined member before trusting them.")


def security_status(cog, guild):
    config = cog.settings(guild.id)
    raid = cog.store.get_state(guild.id, "raid", "active")
    until = raid.get("until", 0) if raid else 0
    problems = []
    role_checks = []
    for key in ROLE_FIELDS:
        role = guild.get_role(config[key] or 0)
        ready = cog.safe_role(role)
        required = key == "quarantine_role" or config["verification"]
        role_checks.append(
            {
                "setting": key,
                "label": key.replace("_", " ").capitalize(),
                "id": str(config[key]) if config[key] is not None else None,
                "name": getattr(role, "name", None),
                "ready": ready,
                "required": required,
            }
        )
        if required and not ready:
            problems.append(f"Set up or repair the {key.replace('_', ' ')}.")
    permission_checks = []
    for name in REQUIRED_PERMISSIONS:
        granted = bool(guild.me and getattr(guild.me.guild_permissions, name))
        permission_checks.append(
            {
                "permission": name,
                "label": name.replace("_", " ").capitalize(),
                "granted": granted,
            }
        )
        if not granted:
            problems.append(f"Missing {name.replace('_', ' ')} permission.")
    dangerous_everyone = any(
        getattr(guild.default_role.permissions, name) for name in DANGEROUS_PERMISSIONS
    )
    if dangerous_everyone:
        problems.append("@everyone has dangerous management permissions.")
    channel_checks = []
    for key in CHANNEL_FIELDS:
        channel = guild.get_channel(config[key] or 0)
        ready = False
        if isinstance(channel, discord.TextChannel) and guild.me:
            permissions = channel.permissions_for(guild.me)
            ready = bool(
                permissions.view_channel
                and permissions.send_messages
                and permissions.embed_links
            )
        required = key == "log_channel" or config["verification"]
        channel_checks.append(
            {
                "setting": key,
                "label": key.replace("_", " ").capitalize(),
                "id": str(config[key]) if config[key] is not None else None,
                "name": getattr(channel, "name", None),
                "ready": ready,
                "required": required,
            }
        )
        if required and not ready:
            problems.append(
                f"Choose a {key.replace('_', ' ')} where the bot can view, send messages, and embed links."
            )
    intents = (
        getattr(cog.bot, "intents", None)
        if getattr(cog, "bot", None) is not None
        else None
    )
    intents_ready = True
    verification_intent_ready = True
    if intents is not None:
        core_intents = tuple(
            name
            for name, enabled in (
                ("members", config["antiraid"]),
                ("message_content", config["automod"]),
                ("moderation", config["antinuke"]),
            )
            if enabled
        )
        verification_intent_ready = bool(getattr(intents, "members", False))
        for name in set(core_intents) | (
            {"members"} if config["verification"] else set()
        ):
            if not getattr(intents, name, False):
                if name in core_intents:
                    intents_ready = False
                problems.append(
                    f"Enable the {name.replace('_', ' ')} bot intent in the bot configuration and Discord Developer Portal."
                )
    quarantined = len(cog.store.states(guild.id, "quarantine"))
    pending = len(cog.store.states(guild.id, "pending"))
    retry = set(cog.store.get_state(guild.id, "config", "pending_refresh") or [])
    retry.update(cog.store.get_state(guild.id, "config", "quarantine_refresh") or [])
    roles_ready = role_checks[0]["ready"]
    setup_ready = (
        roles_ready
        and all(item["granted"] for item in permission_checks)
        and not dangerous_everyone
        and intents_ready
    )
    setup_ready = setup_ready and channel_checks[0]["ready"]
    separate_channels = config["verification_channel"] != config["log_channel"]
    if (
        config["verification"]
        and config["verification_channel"] is not None
        and not separate_channels
    ):
        problems.append("Choose separate logging and verification channels.")
    return {
        "raid_active": bool(until > time.time()),
        "raid_until": until if until > time.time() else None,
        "quarantined": quarantined,
        "pending": pending,
        "members": {"quarantine": quarantined, "pending": pending},
        "role_checks": role_checks,
        "permission_checks": permission_checks,
        "channel_checks": channel_checks,
        "setup_ready": setup_ready,
        "verification_ready": all(item["ready"] for item in role_checks)
        and len({config[key] for key in ROLE_FIELDS}) == len(ROLE_FIELDS)
        and all(
            item["granted"]
            for item in permission_checks
            if item["permission"] in ("manage_roles", "manage_channels")
        )
        and not dangerous_everyone
        and verification_intent_ready
        and channel_checks[1]["ready"]
        and separate_channels,
        "retry_count": len(retry),
        "problems": problems,
    }


def register_security_routes(app, *, on_bot, guild_for, require_auth, json_body):
    locks = {}

    def context(guild_id):
        guild = guild_for(guild_id)
        cog = app.extensions["discord_bot"].get_cog("Security")
        if cog is None:
            raise ServiceUnavailable("The security module is not loaded.")
        return cog, guild

    def snapshot(cog, guild, message=None, warnings=None):
        config = cog.settings(guild.id)
        result = {
            "settings": security_json(config),
            "revision": security_revision(config),
            "status": security_status(cog, guild),
            "warnings": list(warnings or []),
        }
        if message:
            result["message"] = message
        if warnings:
            result["message"] = (
                "The operation completed with warnings. Some Discord changes need attention."
            )
        return result

    def selected_channel(guild, value, label):
        if value is None:
            return None
        channel = guild.get_channel(snowflake(value, label))
        if not isinstance(channel, discord.TextChannel):
            raise ValueError(f"{label}: choose a text channel in this server.")
        return channel

    @app.get("/api/guilds/<guild_id>/security/members")
    @require_auth
    def get_security_members(guild_id):
        kind = request.args.get("kind", "quarantine")
        page_text = request.args.get("page", "1")
        if kind not in ("quarantine", "pending"):
            raise ValueError("Choose quarantined or pending verification members.")
        if not re.fullmatch(r"[1-9][0-9]{0,8}", page_text):
            raise ValueError("Choose a valid member page number.")
        page = int(page_text)

        async def operation():
            cog, guild = context(guild_id)
            records = sorted(
                cog.store.states(guild.id, kind),
                key=lambda item: (
                    item[1].get("at", item[1].get("joined", 0)),
                    int(item[0]),
                ),
                reverse=True,
            )
            members = []
            get_member = getattr(guild, "get_member", None)
            for member_id, record in records[(page - 1) * 25 : page * 25]:
                member = get_member(int(member_id)) if callable(get_member) else None
                members.append(
                    {
                        "id": str(member_id),
                        "display_name": str(
                            getattr(member, "display_name", f"Member {member_id}")
                        ),
                        "reason": str(record.get("reason", "Awaiting verification"))[
                            :500
                        ],
                        "created_at": record.get("at", record.get("joined")),
                        "present": member is not None,
                    }
                )
            return {
                "members": members,
                "kind": kind,
                "page": page,
                "total": len(records),
                "has_more": page * 25 < len(records),
                "warnings": [],
            }

        return jsonify(on_bot(operation))

    @app.post("/api/guilds/<guild_id>/security/members/<member_id>/release")
    @require_auth
    def release_security_member(guild_id, member_id):
        target_id = snowflake(member_id, "Member")
        json_body()

        async def operation():
            cog, guild = context(guild_id)
            async with locks.setdefault(guild.id, asyncio.Lock()):
                if not cog.store.get_state(guild.id, "quarantine", target_id):
                    raise NotFound("This member has no saved quarantine case.")
                member = await cog.resolve_member(guild, target_id)
                if member is None:
                    raise ValueError(
                        "The member could not be found in this server. Their recovery record was retained."
                    )
                result = await cog.release_member(member)
                if result.startswith("Failed:"):
                    raise ValueError(result)
                warnings = (
                    [result]
                    if cog.store.get_state(guild.id, "quarantine", target_id)
                    or "Roles no longer manageable" in result
                    else []
                )
                return snapshot(cog, guild, result, warnings)

        return jsonify(on_bot(operation, timeout=120))

    @app.post("/api/guilds/<guild_id>/security/members/<member_id>/verify")
    @require_auth
    def verify_security_member(guild_id, member_id):
        target_id = snowflake(member_id, "Member")
        json_body()

        async def operation():
            cog, guild = context(guild_id)
            async with locks.setdefault(guild.id, asyncio.Lock()):
                if cog.store.get_state(guild.id, "quarantine", target_id):
                    raise ValueError(
                        "Review and release this member's quarantine before verifying them."
                    )
                if not cog.store.get_state(guild.id, "pending", target_id):
                    raise NotFound("This member has no pending verification record.")
                member = await cog.resolve_member(guild, target_id)
                if member is None:
                    raise ValueError(
                        "The member could not be found in this server. Their verification record was retained."
                    )
                success = await cog.release_pending(member)
                warnings = (
                    []
                    if success
                    else [
                        "Member access could not be fully restored. Their recovery record was retained; repair permissions and retry."
                    ]
                )
                return snapshot(
                    cog,
                    guild,
                    "Member verified." if success else "Verification needs attention.",
                    warnings,
                )

        return jsonify(on_bot(operation, timeout=120))

    @app.post("/api/guilds/<guild_id>/security/repair")
    @require_auth
    def repair_security(guild_id):
        json_body()

        async def operation():
            cog, guild = context(guild_id)
            async with locks.setdefault(guild.id, asyncio.Lock()):
                warnings = await cog.repair_protection(guild)
                return snapshot(
                    cog,
                    guild,
                    "Protection restrictions repaired using the saved settings.",
                    warnings,
                )

        return jsonify(on_bot(operation, timeout=120))

    @app.get("/api/guilds/<guild_id>/security")
    @require_auth
    def get_security(guild_id):
        async def operation():
            cog, guild = context(guild_id)
            return snapshot(cog, guild)

        return jsonify(on_bot(operation))

    @app.put("/api/guilds/<guild_id>/security")
    @require_auth
    def put_security(guild_id):
        data = json_body()
        revision = data.get("revision")
        if not isinstance(revision, str) or not revision:
            raise ValueError(
                "A security revision is required. Reload the server and try again."
            )
        candidate = validate_security_settings(data.get("settings"))

        async def operation():
            cog, guild = context(guild_id)
            async with locks.setdefault(guild.id, asyncio.Lock()):
                current = copy.deepcopy(cog.settings(guild.id))
                if security_revision(current) != revision:
                    raise SettingsConflict(
                        "Security settings changed elsewhere. Reload before saving."
                    )
                validate_guild_settings(cog, guild, candidate, current)
                restrictions_changed = any(
                    candidate[key] != current[key]
                    for key in (*ROLE_FIELDS, "verification_channel", "verification")
                )
                if candidate["enabled"] and (
                    restrictions_changed or not current["enabled"]
                ):
                    await cog.apply_role_restrictions(guild, candidate)
                if security_revision(cog.settings(guild.id)) != revision:
                    raise SettingsConflict(
                        "Security settings changed elsewhere. Reload before saving."
                    )
                cog.store.set_state(guild.id, "config", "settings", candidate)
                cog._settings[guild.id] = copy.deepcopy(candidate)
                warnings = []
                if (
                    current["verification"] != candidate["verification"]
                    or current["verification_channel"]
                    != candidate["verification_channel"]
                    or (
                        not candidate["verification"]
                        and cog.store.states(guild.id, "pending")
                    )
                ):
                    warnings = await cog.refresh_pending_members(guild)
                if not candidate["enabled"] or not candidate["antiraid"]:
                    cog.set_raid_hold(guild.id, False)
                return snapshot(
                    cog, guild, "Security settings saved and applied.", warnings
                )

        return jsonify(on_bot(operation, timeout=120))

    @app.post("/api/guilds/<guild_id>/security/setup")
    @require_auth
    def setup_security(guild_id):
        data = json_body()

        async def operation():
            cog, guild = context(guild_id)
            async with locks.setdefault(guild.id, asyncio.Lock()):
                log = selected_channel(guild, data.get("log_channel_id"), "Log channel")
                verification = selected_channel(
                    guild, data.get("verification_channel_id"), "Verification channel"
                )
                warnings = await cog.setup_protection(guild, log, verification)
                return snapshot(
                    cog,
                    guild,
                    "Protection roles and channel restrictions are ready. Security is enabled.",
                    warnings,
                )

        return jsonify(on_bot(operation, timeout=120))

    @app.post("/api/guilds/<guild_id>/security/panel")
    @require_auth
    def post_security_panel(guild_id):
        data = json_body()

        async def operation():
            cog, guild = context(guild_id)
            async with locks.setdefault(guild.id, asyncio.Lock()):
                channel = selected_channel(
                    guild, data.get("channel_id"), "Verification channel"
                )
                warnings = await cog.configure_verification(guild, channel)
                return snapshot(
                    cog,
                    guild,
                    f"Verification enabled and panel posted in #{channel.name}."
                    if channel
                    else "Verification enabled and its panel posted in the configured verification channel.",
                    warnings,
                )

        return jsonify(on_bot(operation, timeout=120))

    @app.post("/api/guilds/<guild_id>/security/raid")
    @require_auth
    def set_security_raid(guild_id):
        data = json_body()
        if type(data.get("active")) is not bool:
            raise ValueError("Raid hold must be on or off.")

        async def operation():
            cog, guild = context(guild_id)
            async with locks.setdefault(guild.id, asyncio.Lock()):
                cog.set_raid_hold(guild.id, data["active"])
                return snapshot(
                    cog,
                    guild,
                    "Raid hold enabled."
                    if data["active"]
                    else "Raid hold ended. Existing quarantines remain for review.",
                )

        return jsonify(on_bot(operation))
