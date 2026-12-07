import asyncio
import copy
import hashlib
import json
import logging
import os
import re
import secrets
import time
import unicodedata
import weakref
from collections import deque
from datetime import timedelta
from pathlib import Path
from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands, tasks

from cogs.json_store import JsonDocumentStore

logger = logging.getLogger(__name__)

DEFAULTS = {
    "enabled": False,
    "antinuke": True,
    "antiraid": True,
    "automod": True,
    "verification": False,
    "log_channel": None,
    "verification_channel": None,
    "quarantine_role": None,
    "unverified_role": None,
    "verified_role": None,
    "nuke_limit": 3,
    "nuke_window": 10,
    "nuke_action": "quarantine",
    "block_bots": True,
    "block_webhooks": False,
    "raid_joins": 8,
    "raid_window": 10,
    "raid_cooldown": 300,
    "min_account_age_hours": 24,
    "verification_timeout_minutes": 30,
    "spam_messages": 6,
    "spam_window": 5,
    "duplicate_messages": 3,
    "mention_limit": 5,
    "attachment_limit": 10,
    "timeout_minutes": 10,
    "block_invites": True,
    "block_links": False,
    "blocked_words": [],
    "blocked_extensions": [".exe", ".scr", ".bat", ".cmd", ".ps1", ".jar"],
    "trusted_users": [],
    "trusted_roles": [],
    "exempt_channels": [],
    "exempt_roles": [],
}

LIMITS = {
    "nuke_limit": (1, 20),
    "nuke_window": (3, 120),
    "raid_joins": (2, 100),
    "raid_window": (3, 120),
    "raid_cooldown": (30, 3600),
    "min_account_age_hours": (0, 8760),
    "verification_timeout_minutes": (1, 1440),
    "spam_messages": (3, 30),
    "spam_window": (2, 60),
    "duplicate_messages": (2, 20),
    "mention_limit": (2, 50),
    "attachment_limit": (1, 10),
    "timeout_minutes": (1, 40320),
}

REQUIRED_PERMISSIONS = (
    "view_audit_log",
    "manage_roles",
    "manage_channels",
    "manage_messages",
    "manage_webhooks",
    "moderate_members",
    "kick_members",
    "ban_members",
)

VERIFICATION_ROLE_FIELDS = ("unverified_role", "verified_role")


def protection_role_fields(config):
    return ("quarantine_role",) + (
        VERIFICATION_ROLE_FIELDS if config["verification"] else ()
    )


DANGEROUS_PERMISSIONS = (
    "administrator",
    "manage_guild",
    "manage_roles",
    "manage_channels",
    "manage_webhooks",
    "ban_members",
    "kick_members",
    "moderate_members",
    "mention_everyone",
    "manage_messages",
    "manage_threads",
    "manage_events",
)

GATE_PERMISSIONS = (
    "view_channel",
    "send_messages",
    "send_messages_in_threads",
    "add_reactions",
    "create_public_threads",
    "create_private_threads",
    "connect",
    "speak",
    "stream",
    "use_application_commands",
    "create_instant_invite",
    "manage_messages",
    "manage_threads",
    "manage_webhooks",
    "mention_everyone",
)


class SecurityStore:
    def __init__(self, path):
        self.database = JsonDocumentStore(path, {"version": 1, "security_state": {}})

    def get_state(self, guild_id, kind, key):
        with self.database.document() as document:
            return (
                document["security_state"]
                .get(str(guild_id), {})
                .get(kind, {})
                .get(str(key))
            )

    def set_state(self, guild_id, kind, key, value):
        with self.database.document(write=True) as document:
            guild = document["security_state"].setdefault(str(guild_id), {})
            guild.setdefault(kind, {})[str(key)] = value

    def delete_state(self, guild_id, kind, key):
        with self.database.document(write=True) as document:
            guild = document["security_state"].get(str(guild_id), {})
            entries = guild.get(kind, {})
            entries.pop(str(key), None)
            if not entries:
                guild.pop(kind, None)
            if not guild:
                document["security_state"].pop(str(guild_id), None)

    def states(self, guild_id, kind):
        with self.database.document() as document:
            values = document["security_state"].get(str(guild_id), {}).get(kind, {})
            return list(values.items())

    def close(self):
        self.database.close()


class VerificationModal(discord.ui.Modal):
    answer = discord.ui.TextInput(label="Answer", max_length=8)

    def __init__(self, security, member_id, token, left, right):
        super().__init__(title="Server verification", timeout=120)
        self.security = security
        self.member_id = member_id
        self.token = token
        self.answer.label = f"What is {left} + {right}?"

    async def on_submit(self, interaction):
        if interaction.user.id != self.member_id:
            await interaction.response.send_message(
                "This challenge belongs to another member.", ephemeral=True
            )
            return
        await self.security.complete_verification(
            interaction, self.token, self.answer.value
        )

    async def on_error(self, interaction, error):
        logger.error("Verification failed", exc_info=error)
        await self.security.respond(
            interaction,
            "Verification failed. Please try again or contact the server owner.",
        )


class VerificationView(discord.ui.View):
    def __init__(self, security):
        super().__init__(timeout=None)
        self.security = security

    @discord.ui.button(
        label="Verify",
        style=discord.ButtonStyle.success,
        custom_id="ss:security:verify:v1",
    )
    async def verify(self, interaction, button):
        await self.security.begin_verification(interaction)

    async def on_error(self, interaction, error, item):
        logger.error("Verification panel failed", exc_info=error)
        await self.security.respond(
            interaction, "Verification is unavailable. Please contact the server owner."
        )


class AntiNukeMixin:
    def _init_antinuke(self):
        self._nuke_seen = {}
        self._nuke_events = {}
        self._nuke_incidents = {}
        self._nuke_deleted = {}
        self._nuke_recovered = {}
        self._nuke_locks = {}
        self._nuke_permissions = discord.Permissions(
            administrator=True,
            manage_guild=True,
            manage_roles=True,
            manage_channels=True,
            manage_webhooks=True,
            ban_members=True,
            kick_members=True,
            moderate_members=True,
            mention_everyone=True,
        ).value

    def _nuke_cleanup(self):
        now = time.monotonic()
        for mapping in (self._nuke_seen, self._nuke_incidents, self._nuke_recovered):
            for key, expires in list(mapping.items()):
                if expires <= now:
                    mapping.pop(key, None)
            while len(mapping) > 10000:
                mapping.pop(next(iter(mapping)))
        for key, (expires, _) in list(self._nuke_deleted.items()):
            if expires <= now:
                self._nuke_deleted.pop(key, None)
        while len(self._nuke_deleted) > 2000:
            self._nuke_deleted.pop(next(iter(self._nuke_deleted)))
        for key, events in list(self._nuke_events.items()):
            if not events or events[-1][0] < now - 120:
                self._nuke_events.pop(key, None)
                lock = self._nuke_locks.get(key)
                if lock is not None and not lock.locked():
                    self._nuke_locks.pop(key, None)

    def _nuke_dangerous(self, before, after):
        old = getattr(before, "value", 0) if before is not None else 0
        new = getattr(after, "value", 0) if after is not None else 0
        return bool((new & ~old) & self._nuke_permissions)

    def _nuke_immediate(self, entry, config):
        action = entry.action.name
        if action == "bot_add":
            return config["block_bots"]
        if action == "webhook_create":
            return config.get("block_webhooks", False)
        if action in ("role_create", "role_update"):
            return self._nuke_dangerous(
                getattr(entry.before, "permissions", None),
                getattr(entry.after, "permissions", None),
            )
        if action == "member_role_update":
            for role in getattr(entry.after, "roles", []):
                live = entry.guild.get_role(role.id)
                if live and live.permissions.value & self._nuke_permissions:
                    return True
                if (
                    config["verification"]
                    and role.id == config["verified_role"]
                    and self.store.get_state(
                        entry.guild.id, "pending", str(entry.target.id)
                    )
                ):
                    return True
            return any(
                role.id == config["quarantine_role"]
                for role in getattr(entry.before, "roles", [])
            )
        if action.startswith("overwrite_"):
            return self._nuke_dangerous(
                getattr(entry.before, "allow", None),
                getattr(entry.after, "allow", None),
            )
        if action == "channel_update":
            previous = {
                target.id: overwrite
                for target, overwrite in getattr(entry.before, "overwrites", []) or []
            }
            for target, overwrite in getattr(entry.after, "overwrites", []) or []:
                old = previous.get(target.id, discord.PermissionOverwrite())
                if self._nuke_dangerous(old.pair()[0], overwrite.pair()[0]):
                    return True
        if action == "guild_update":
            for key in ("verification_level", "explicit_content_filter"):
                before = getattr(entry.before, key, None)
                after = getattr(entry.after, key, None)
                if (
                    before is not None
                    and after is not None
                    and after.value < before.value
                ):
                    return True
        if action == "member_prune":
            return True
        return False

    @commands.Cog.listener("on_guild_channel_delete")
    async def _nuke_channel_deleted(self, channel):
        config = self.settings(channel.guild.id)
        if config["enabled"] and config["antinuke"]:
            self._nuke_deleted[(channel.guild.id, channel.id)] = (
                time.monotonic() + 120,
                channel,
            )
            self._nuke_cleanup()

    @commands.Cog.listener("on_guild_role_delete")
    async def _nuke_role_deleted(self, role):
        config = self.settings(role.guild.id)
        if config["enabled"] and config["antinuke"]:
            self._nuke_deleted[(role.guild.id, role.id)] = (
                time.monotonic() + 120,
                role,
            )
            self._nuke_cleanup()

    @commands.Cog.listener("on_audit_log_entry_create")
    async def _nuke_audit_entry(self, entry):
        config = self.settings(entry.guild.id)
        if not config["enabled"] or not config["antinuke"]:
            return
        actions = {
            "channel_create",
            "channel_delete",
            "channel_update",
            "role_create",
            "role_delete",
            "role_update",
            "webhook_create",
            "webhook_delete",
            "webhook_update",
            "kick",
            "ban",
            "unban",
            "member_prune",
            "bot_add",
            "member_role_update",
            "guild_update",
            "overwrite_create",
            "overwrite_update",
            "overwrite_delete",
            "automod_rule_delete",
            "automod_rule_update",
            "integration_create",
            "integration_delete",
            "emoji_delete",
            "sticker_delete",
            "thread_delete",
        }
        if entry.action.name not in actions or entry.user_id is None:
            return
        now = time.monotonic()
        self._nuke_cleanup()
        if entry.id in self._nuke_seen:
            return
        if abs((discord.utils.utcnow() - entry.created_at).total_seconds()) > 120:
            return
        self._nuke_seen[entry.id] = now + 180
        guild = entry.guild
        if entry.user_id in (guild.owner_id, self.bot.user.id):
            return
        if entry.user_id in config["trusted_users"]:
            return
        member = await self.resolve_member(guild, entry.user_id)
        if member is not None and self.is_trusted(member):
            return
        if entry.action.name == "bot_add" and not config["block_bots"]:
            return
        if entry.action.name == "member_role_update" and not (
            getattr(entry.before, "roles", []) or getattr(entry.after, "roles", [])
        ):
            return
        key = (guild.id, entry.user_id)
        lock = self._nuke_locks.setdefault(key, asyncio.Lock())
        async with lock:
            now = time.monotonic()
            events = self._nuke_events.setdefault(key, deque(maxlen=100))
            while events and events[0][0] < now - config["nuke_window"]:
                events.popleft()
            events.append((now, entry))
            incident = self._nuke_incidents.get(key, 0) > now
            if (
                not incident
                and not self._nuke_immediate(entry, config)
                and len(events) < config["nuke_limit"]
            ):
                return
            pending = [item for _, item in events]
            events.clear()
            self._nuke_incidents[key] = now + max(30, config["nuke_window"])
            reason = f"Anti-nuke: {entry.action.name.replace('_', ' ')}"
            result = "Actor has left the server."
            if incident:
                result = "Continuing attack blocked."
            elif member is not None:
                try:
                    result = await self.punish(member, reason)
                except discord.HTTPException as error:
                    result = f"Action failed: {type(error).__name__}. Check permissions and role hierarchy."
            restored = []
            for previous in reversed(pending):
                try:
                    restored.append(
                        await self._nuke_rollback(previous, entry.user_id, reason)
                    )
                except (discord.HTTPException, ValueError, TypeError) as error:
                    restored.append(
                        f"{previous.action.name}: recovery failed ({type(error).__name__})."
                    )
            await self.log(
                guild,
                "Anti-nuke protection",
                f"Actor: <@{entry.user_id}> (`{entry.user_id}`)\n"
                f"Trigger: {entry.action.name.replace('_', ' ')}\n{result}\n"
                + "\n".join(item for item in restored if item)[:2800],
            )

    async def _nuke_webhook(self, guild, webhook_id):
        for hook in await guild.webhooks():
            if hook.id == webhook_id:
                return hook
        return None

    async def _nuke_rollback(self, entry, actor_id, reason):
        guild = entry.guild
        action = entry.action.name
        target_id = getattr(entry.target, "id", None)
        config = self.settings(guild.id)
        if action == "channel_create":
            channel = guild.get_channel(target_id)
            if channel is not None:
                await channel.delete(reason=reason)
                return f"Removed created channel `{target_id}`."
        elif action == "channel_delete":
            key = (guild.id, target_id)
            if key in self._nuke_recovered:
                return None
            saved = self._nuke_deleted.get(key)
            if saved is None:
                await asyncio.sleep(0.5)
                saved = self._nuke_deleted.get(key)
            if saved is not None:
                old = saved[1]
                replacement = await old.clone(reason=reason)
                self._nuke_recovered[key] = time.monotonic() + 180
                await replacement.edit(position=old.position, reason=reason)
                for setting in ("log_channel", "verification_channel"):
                    if config.get(setting) == target_id:
                        config[setting] = replacement.id
                        self.save_settings(guild.id)
                return f"Recreated channel `{target_id}` as `{replacement.id}`; messages cannot be restored."
            return "Deleted channel could not be recovered from cache."
        elif action == "channel_update":
            channel = guild.get_channel(target_id)
            if channel is not None:
                fields = (
                    "name",
                    "topic",
                    "nsfw",
                    "slowmode_delay",
                    "bitrate",
                    "user_limit",
                    "default_auto_archive_duration",
                    "default_thread_slowmode_delay",
                    "position",
                )
                changes = self._nuke_changed_fields(entry, channel, fields)
                old_overwrites = getattr(entry.before, "overwrites", None)
                new_overwrites = getattr(entry.after, "overwrites", None)
                if old_overwrites is not None and new_overwrites is not None:
                    current = {
                        target.id: overwrite
                        for target, overwrite in channel.overwrites.items()
                    }
                    expected = {
                        target.id: overwrite for target, overwrite in new_overwrites
                    }
                    if current == expected:
                        changes["overwrites"] = {
                            live: overwrite
                            for target, overwrite in old_overwrites
                            if (
                                live := guild.get_role(target.id)
                                or guild.get_member(target.id)
                            )
                            is not None
                        }
                if changes:
                    await channel.edit(reason=reason, **changes)
                    return f"Reverted channel changes for `{target_id}`."
        elif action == "role_create":
            role = guild.get_role(target_id)
            if role is not None and role.is_assignable():
                await role.delete(reason=reason)
                return f"Removed created role `{target_id}`."
        elif action == "role_delete":
            key = (guild.id, target_id)
            if key in self._nuke_recovered:
                return None
            before = entry.before
            saved = self._nuke_deleted.get(key)
            old = saved[1] if saved else before
            name = getattr(old, "name", None)
            if name:
                role = await guild.create_role(
                    name=name,
                    permissions=getattr(old, "permissions", None)
                    or discord.Permissions.none(),
                    colour=getattr(old, "colour", None) or discord.Colour.default(),
                    hoist=bool(getattr(old, "hoist", False)),
                    mentionable=bool(getattr(old, "mentionable", False)),
                    reason=reason,
                )
                self._nuke_recovered[key] = time.monotonic() + 180
                for setting in ("quarantine_role", "verified_role", "unverified_role"):
                    if config.get(setting) == target_id:
                        config[setting] = role.id
                        self.save_settings(guild.id)
                return f"Recreated role `{target_id}` as `{role.id}`; assignments need review."
            return "Deleted role could not be recovered."
        elif action == "role_update":
            role = guild.get_role(target_id)
            if role is not None:
                fields = ("name", "permissions", "colour", "hoist", "mentionable")
                changes = self._nuke_changed_fields(entry, role, fields)
                if changes:
                    await role.edit(reason=reason, **changes)
                    return f"Reverted role changes for `{target_id}`."
        elif action.startswith("overwrite_"):
            channel = guild.get_channel(target_id)
            overwritten = entry.extra
            if channel is not None and overwritten is not None:
                if not isinstance(overwritten, (discord.Role, discord.Member)):
                    overwritten = guild.get_role(
                        overwritten.id
                    ) or await self.resolve_member(guild, overwritten.id)
                if overwritten is not None:
                    current_allow, current_deny = channel.overwrites_for(
                        overwritten
                    ).pair()
                    for field, current in (
                        ("allow", current_allow),
                        ("deny", current_deny),
                    ):
                        expected = getattr(entry.after, field, None)
                        if expected is not None and current != expected:
                            return "Skipped overwrite recovery because newer permissions are present."
                    if action == "overwrite_create":
                        overwrite = None
                    else:
                        if (
                            action == "overwrite_delete"
                            and overwritten in channel.overwrites
                        ):
                            return "Skipped overwrite recovery because a newer overwrite is present."
                        old_allow = getattr(entry.before, "allow", None)
                        old_deny = getattr(entry.before, "deny", None)
                        overwrite = discord.PermissionOverwrite.from_pair(
                            current_allow if old_allow is None else old_allow,
                            current_deny if old_deny is None else old_deny,
                        )
                    await channel.set_permissions(
                        overwritten, overwrite=overwrite, reason=reason
                    )
                    return f"Reverted permission overwrite in `{target_id}`."
        elif action == "webhook_create":
            webhook = await self._nuke_webhook(guild, target_id)
            if webhook is not None:
                await webhook.delete(reason=reason)
                return f"Removed created webhook `{target_id}`."
        elif action == "webhook_update":
            webhook = await self._nuke_webhook(guild, target_id)
            if webhook is not None:
                changes = self._nuke_changed_fields(entry, webhook, ("name", "channel"))
                if changes:
                    await webhook.edit(reason=reason, **changes)
                    return f"Reverted webhook changes for `{target_id}`."
        elif action == "webhook_delete":
            return "Deleted webhook tokens and integrations cannot be restored."
        elif action == "ban":
            if target_id != actor_id:
                await guild.unban(discord.Object(id=target_id), reason=reason)
                return f"Reverted ban for `{target_id}`."
        elif action == "bot_add":
            target = await self.resolve_member(guild, target_id)
            if target is not None and target.bot:
                await target.kick(reason=reason)
                return f"Removed untrusted bot `{target_id}`."
        elif action == "member_role_update":
            target = await self.resolve_member(guild, target_id)
            if target is not None:
                added = [
                    role
                    for item in getattr(entry.after, "roles", [])
                    if (role := guild.get_role(item.id)) is not None
                    and role.is_assignable()
                ]
                if added:
                    await target.remove_roles(*added, reason=reason)
                quarantined = self.store.get_state(
                    guild.id, "quarantine", str(target_id)
                )
                if target_id != actor_id and not quarantined:
                    removed = [
                        role
                        for item in getattr(entry.before, "roles", [])
                        if (role := guild.get_role(item.id)) is not None
                        and role.is_assignable()
                    ]
                    if removed:
                        await target.add_roles(*removed, reason=reason)
                return f"Reverted member role changes for `{target_id}`."
        elif action == "guild_update":
            fields = (
                "name",
                "description",
                "verification_level",
                "explicit_content_filter",
                "default_notifications",
                "afk_timeout",
                "afk_channel",
                "system_channel",
                "rules_channel",
                "public_updates_channel",
                "system_channel_flags",
            )
            changes = self._nuke_changed_fields(entry, guild, fields)
            if changes:
                await guild.edit(reason=reason, **changes)
                return "Reverted server settings."
        elif action in (
            "kick",
            "member_prune",
            "thread_delete",
            "emoji_delete",
            "sticker_delete",
        ):
            return f"{action.replace('_', ' ').capitalize()} detected; removed members or content cannot be restored."
        return None

    def _nuke_changed_fields(self, entry, target, fields):
        changes = {}
        for key in fields:
            if not hasattr(entry.before, key) or not hasattr(entry.after, key):
                continue
            before = getattr(entry.before, key)
            after = getattr(entry.after, key)
            if before == after:
                continue
            current = getattr(target, key, None)
            if current == after:
                changes[key] = before
        return changes


class MessageRaidMixin:
    def _init_automod(self):
        self._message_events = {}
        self._moderation_cooldowns = {}
        self._warning_cooldowns = {}
        self._recent_joins = {}
        self._raid_locks = {}
        self._automod_locks = {}
        self._word_patterns = {}
        self._removed_messages = {}

    def _automod_normalize(self, value):
        value = unicodedata.normalize("NFKC", value).casefold()
        return " ".join(
            "".join(
                char for char in value if unicodedata.category(char) != "Cf"
            ).split()
        )

    def _automod_bucket(self, key):
        if key not in self._message_events:
            if len(self._message_events) >= 10000:
                self._message_events.pop(next(iter(self._message_events)))
            self._message_events[key] = deque(maxlen=100)
        return self._message_events[key]

    async def _automod_warn(self, message, reason):
        key = (message.guild.id, message.webhook_id or message.author.id)
        now = time.time()
        if now - self._warning_cooldowns.get(key, 0) < 30:
            return
        self._warning_cooldowns[key] = now
        try:
            await message.channel.send(
                f"Security removed a message: {reason}.",
                allowed_mentions=discord.AllowedMentions.none(),
                delete_after=8,
            )
        except discord.HTTPException:
            pass

    async def _automod_delete(self, messages):
        deleted = 0
        seen = set()
        for message in messages:
            if message.id in seen or message.id in self._removed_messages:
                continue
            seen.add(message.id)
            try:
                await message.delete()
                deleted += 1
            except discord.NotFound:
                pass
            except discord.HTTPException:
                break
            if len(self._removed_messages) >= 10000:
                self._removed_messages.pop(next(iter(self._removed_messages)))
            self._removed_messages[message.id] = time.time()
        return deleted

    async def _automod_webhook(self, message):
        channel = (
            message.channel.parent
            if isinstance(message.channel, discord.Thread)
            else message.channel
        )
        if not hasattr(channel, "webhooks"):
            return "Webhook removal is unavailable in this channel."
        try:
            hooks = await channel.webhooks()
            hook = discord.utils.get(hooks, id=message.webhook_id)
            if hook:
                await hook.delete(reason="Security: abusive webhook messages")
                return "Abusive webhook deleted."
            return "Webhook is already unavailable."
        except discord.HTTPException as error:
            return f"Could not remove the webhook ({error.status})."

    async def _automod_sanction(self, message, reason, config):
        if message.webhook_id:
            return await self._automod_webhook(message)
        member = message.author
        if not isinstance(member, discord.Member):
            member = await self.resolve_member(message.guild, member.id)
        if member is None or self.is_trusted(member):
            return "No member action was available."
        me = message.guild.me
        if (
            me is None
            or member.id == message.guild.owner_id
            or member.top_role >= me.top_role
        ):
            return "The member is above the bot's role."
        if (
            member.bot
            or member.guild_permissions.administrator
            or not me.guild_permissions.moderate_members
        ):
            return await self.quarantine_member(member, reason)
        until = discord.utils.utcnow() + timedelta(minutes=config["timeout_minutes"])
        try:
            if member.timed_out_until is None or member.timed_out_until < until:
                await member.timeout(until, reason=f"Security: {reason}"[:512])
            return f"Member timed out for {config['timeout_minutes']} minutes."
        except discord.HTTPException:
            return await self.quarantine_member(member, reason)

    async def _automod_violation(self, message, reason, messages, config):
        key = (message.guild.id, message.webhook_id or message.author.id)
        lock = self._automod_locks.setdefault(key, asyncio.Lock())
        async with lock:
            now = time.time()
            deleted = await self._automod_delete(messages[-25:])
            if now - self._moderation_cooldowns.get(key, 0) < 15:
                return
            self._moderation_cooldowns[key] = now
            action = await self._automod_sanction(message, reason, config)
            await self.log(
                message.guild,
                "Auto-moderation",
                f"Actor: {message.webhook_id or message.author.id}\nChannel: {message.channel.mention}\n"
                f"Reason: {reason}\nDeleted messages: {deleted}\n{action}",
            )
            await self._automod_warn(message, reason)

    def _automod_reason(self, message, config, events, normalized, edited):
        mention_count = len(re.findall(r"<@(?:!|&)?\d+>", message.content))
        if message.mention_everyone or mention_count >= config["mention_limit"]:
            return "mass mentions"
        if config["block_invites"] and re.search(
            r"(?:discord(?:app)?\.com/invite|discord\.gg)\s*/\s*[a-z0-9-]+", normalized
        ):
            return "Discord invite links"
        if config["block_links"] and re.search(
            r"(?:https?://|www\.)\S+|\b(?:[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?\.)+[a-z]{2,63}\b",
            normalized,
        ):
            return "links are disabled"
        words = tuple(config["blocked_words"])
        cached = self._word_patterns.get(message.guild.id)
        if cached is None or cached[0] != words:
            patterns = [
                re.compile(
                    r"(?<!\w)" + re.escape(self._automod_normalize(word)) + r"(?!\w)"
                )
                for word in words
                if word.strip()
            ]
            self._word_patterns[message.guild.id] = (words, patterns)
        else:
            patterns = cached[1]
        if any(pattern.search(normalized) for pattern in patterns):
            return "blocked words"
        extensions = tuple(
            extension.casefold()
            for extension in config["blocked_extensions"]
            if extension
        )
        if extensions and any(
            self._automod_normalize(attachment.filename)
            .rstrip(". ")
            .endswith(extensions)
            for attachment in message.attachments
        ):
            return "blocked attachment type"
        if len(message.attachments) > config.get("attachment_limit", 10):
            return "too many attachments"
        if not edited and len(events) >= config["spam_messages"]:
            return "message spam"
        if normalized:
            digest = hashlib.sha256(normalized.encode()).digest()
            matches = sum(event[3] == digest for event in events)
            if edited and not any(event[1] == message.id for event in events):
                matches += 1
            if matches >= config["duplicate_messages"]:
                return "repeated messages"
        return None

    async def _check_security_message(self, message, edited=False):
        if message.guild is None or message.author.id == self.bot.user.id:
            return
        config = self.settings(message.guild.id)
        if not config["enabled"]:
            return
        member = message.author if isinstance(message.author, discord.Member) else None
        if member is not None and self.is_trusted(member):
            return
        if not message.webhook_id:
            quarantined = self.store.get_state(
                message.guild.id, "quarantine", message.author.id
            )
            pending = (
                self.store.get_state(message.guild.id, "pending", message.author.id)
                if config["verification"]
                else None
            )
            if (
                quarantined
                or pending
                and message.channel.id != config["verification_channel"]
            ):
                await self._automod_delete([message])
                await self._automod_warn(
                    message,
                    "verification is required" if pending else "member is quarantined",
                )
                return
        parent_id = getattr(message.channel, "parent_id", None)
        if (
            not config["automod"]
            or message.channel.id in config["exempt_channels"]
            or parent_id in config["exempt_channels"]
        ):
            return
        if member is not None and any(
            role.id in config["exempt_roles"] for role in member.roles
        ):
            return
        now = time.time()
        key = (message.guild.id, message.webhook_id or message.author.id)
        events = self._automod_bucket(key)
        cutoff = now - config["spam_window"]
        while events and events[0][0] < cutoff:
            events.popleft()
        normalized = self._automod_normalize(message.content)
        if not normalized and message.attachments:
            normalized = " ".join(
                item.filename.casefold() for item in message.attachments
            )
        digest = hashlib.sha256(normalized.encode()).digest() if normalized else None
        if edited:
            for index, event in enumerate(events):
                if event[1] == message.id:
                    events[index] = (
                        event[0],
                        message.id,
                        message.channel.id,
                        digest,
                        message,
                    )
                    break
        else:
            events.append((now, message.id, message.channel.id, digest, message))
        reason = self._automod_reason(message, config, events, normalized, edited)
        if reason:
            messages = (
                [event[4] for event in events]
                if reason in ("message spam", "repeated messages")
                else []
            )
            await self._automod_violation(message, reason, messages + [message], config)

    @commands.Cog.listener()
    async def on_message(self, message):
        await self._check_security_message(message)

    @commands.Cog.listener()
    async def on_message_edit(self, before, after):
        if before.content != after.content or before.attachments != after.attachments:
            await self._check_security_message(after, edited=True)

    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload):
        if payload.cached_message is not None or payload.guild_id is None:
            return
        if "content" not in payload.data and "attachments" not in payload.data:
            return
        guild = self.bot.get_guild(payload.guild_id)
        if guild is None:
            return
        config = self.settings(guild.id)
        if not config["enabled"]:
            return
        channel = guild.get_channel_or_thread(payload.channel_id)
        if channel is None or not hasattr(channel, "fetch_message"):
            return
        try:
            message = await channel.fetch_message(payload.message_id)
        except discord.HTTPException:
            return
        await self._check_security_message(message, edited=True)

    async def _raid_quarantine(self, member, reason):
        if self.is_trusted(member):
            return
        result = await self.quarantine_member(member, reason)
        await self.log(
            member.guild,
            "Join protection",
            f"Member: {member.id}\nReason: {reason}\n{result}",
        )

    @commands.Cog.listener()
    async def on_member_join(self, member):
        config = self.settings(member.guild.id)
        if not config["enabled"] or self.is_trusted(member):
            return
        if self.store.get_state(member.guild.id, "quarantine", member.id):
            await self._raid_quarantine(
                member, "Existing quarantine reapplied after rejoining"
            )
            return
        suspects = []
        raid_active = False
        raid_started = False
        if config["antiraid"]:
            lock = self._raid_locks.setdefault(member.guild.id, asyncio.Lock())
            async with lock:
                now = time.time()
                joins = self._recent_joins.setdefault(
                    member.guild.id, deque(maxlen=1000)
                )
                while joins and joins[0][0] < now - config["raid_window"]:
                    joins.popleft()
                joins.append((now, member.id))
                raid = self.store.get_state(member.guild.id, "raid", "active")
                raid_active = bool(raid and raid["until"] > now)
                if len(joins) >= config["raid_joins"] and not raid_active:
                    self.store.set_state(
                        member.guild.id,
                        "raid",
                        "active",
                        {"until": now + config["raid_cooldown"]},
                    )
                    raid_active = raid_started = True
                    suspects = list(dict.fromkeys(user_id for _, user_id in joins))
            if raid_started:
                await self.log(
                    member.guild,
                    "Raid detected",
                    f"{len(suspects)} joins within {config['raid_window']} seconds. "
                    f"New arrivals will be quarantined for {config['raid_cooldown']} seconds.",
                )
            for user_id in suspects:
                if user_id == member.id:
                    continue
                suspect = await self.resolve_member(member.guild, user_id)
                if suspect is not None and not self.store.get_state(
                    member.guild.id, "quarantine", user_id
                ):
                    await self._raid_quarantine(
                        suspect, "Joined during a detected raid"
                    )
            if raid_active:
                await self._raid_quarantine(member, "Joined during an active raid")
                return
            if member.bot and config["block_bots"]:
                await self._raid_quarantine(member, "Untrusted bot addition")
                return
            age = (discord.utils.utcnow() - member.created_at).total_seconds() / 3600
            if not member.bot and age < config["min_account_age_hours"]:
                await self._raid_quarantine(
                    member, "Account is younger than the configured minimum age"
                )
                return
        if config["verification"] and not member.bot:
            await self.mark_pending(member)

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        self.store.delete_state(member.guild.id, "pending", member.id)
        key = (member.guild.id, member.id)
        self._message_events.pop(key, None)
        self._moderation_cooldowns.pop(key, None)
        self._warning_cooldowns.pop(key, None)

    async def _security_maintenance(self):
        now = time.time()
        for key, events in list(self._message_events.items()):
            while events and events[0][0] < now - 300:
                events.popleft()
            if not events:
                self._message_events.pop(key, None)
        for cache in (self._moderation_cooldowns, self._warning_cooldowns):
            for key, timestamp in list(cache.items()):
                if now - timestamp > 600:
                    cache.pop(key, None)
        for message_id, timestamp in list(self._removed_messages.items()):
            if now - timestamp > 300:
                self._removed_messages.pop(message_id, None)
        for key, lock in list(self._automod_locks.items()):
            if (
                key not in self._message_events
                and not lock.locked()
                and not getattr(lock, "_waiters", None)
            ):
                self._automod_locks.pop(key, None)
        guild_ids = {guild.id for guild in self.bot.guilds}
        for guild_id in list(self._recent_joins):
            joins = self._recent_joins[guild_id]
            while joins and joins[0][0] < now - 300:
                joins.popleft()
            if not joins or guild_id not in guild_ids:
                self._recent_joins.pop(guild_id, None)
                self._raid_locks.pop(guild_id, None)
        for guild_id in list(self._word_patterns):
            if guild_id not in guild_ids:
                self._word_patterns.pop(guild_id, None)
        for guild in self.bot.guilds:
            config = self.settings(guild.id)
            raid = self.store.get_state(guild.id, "raid", "active")
            if raid and raid["until"] <= now:
                self.store.delete_state(guild.id, "raid", "active")
            retry = self.store.get_state(guild.id, "config", "pending_refresh")
            if not config["verification"] or retry:
                await self.refresh_pending_members(guild, limit=25, retry_only=True)
            if self.store.get_state(guild.id, "config", "quarantine_refresh"):
                await self.refresh_quarantined_members(guild, limit=25, retry_only=True)
            if (
                not config["enabled"]
                or not config["verification"]
                or config["verification_timeout_minutes"] <= 0
            ):
                continue
            processed = 0
            for user_id, pending in self.store.states(guild.id, "pending"):
                if (
                    now - pending.get("joined", now)
                    < config["verification_timeout_minutes"] * 60
                ):
                    continue
                member = await self.resolve_member(guild, int(user_id))
                if member is None or self.is_trusted(member):
                    self.store.delete_state(guild.id, "pending", user_id)
                else:
                    await self._raid_quarantine(member, "Verification deadline expired")
                processed += 1
                if processed >= 25:
                    break


class Security(AntiNukeMixin, MessageRaidMixin, commands.Cog):
    security = app_commands.Group(
        name="security",
        description="Configure server protection and verification.",
        guild_only=True,
        default_permissions=discord.Permissions(administrator=True),
    )

    def __init__(self, bot):
        self.bot = bot
        path = (
            os.getenv("SECURITY_JSON_DATABASE")
            or Path(__file__).resolve().parent.parent / "data" / "bot.json"
        )
        self.store = SecurityStore(path)
        self._settings = {}
        self._member_locks = weakref.WeakValueDictionary()
        self._challenges = {}
        self._log_times = {}
        self._verification_view = VerificationView(self)
        self._init_antinuke()
        self._init_automod()

    async def cog_load(self):
        self.bot.add_view(self._verification_view)
        self.maintenance.start()

    async def cog_unload(self):
        self._verification_view.stop()
        task = self.maintenance.get_task()
        self.maintenance.cancel()
        if task:
            try:
                await task
            except asyncio.CancelledError:
                pass
        self.store.close()

    async def interaction_check(self, interaction):
        if interaction.command and interaction.command.root_parent is self.security:
            if (
                not interaction.guild
                or interaction.user.id != interaction.guild.owner_id
            ):
                await self.respond(
                    interaction, "Only the server owner can manage security."
                )
                return False
        return True

    async def cog_app_command_error(self, interaction, error):
        original = getattr(error, "original", error)
        if isinstance(original, discord.Forbidden):
            message = "Discord denied this action. Check my permissions and role position. Saved recovery records were retained."
        elif isinstance(original, discord.HTTPException):
            message = "Discord could not complete this action. Please retry. Saved recovery records were retained."
        else:
            logger.error("Security command failed", exc_info=original)
            message = "Security could not complete this action. Check the bot logs."
        await self.respond(interaction, message)

    async def respond(self, interaction, message=None, **kwargs):
        kwargs.setdefault("ephemeral", True)
        kwargs.setdefault("allowed_mentions", discord.AllowedMentions.none())
        if interaction.response.is_done():
            await interaction.followup.send(message, **kwargs)
        else:
            await interaction.response.send_message(message, **kwargs)

    def settings(self, guild_id):
        if guild_id not in self._settings:
            config = copy.deepcopy(DEFAULTS)
            config.update(self.store.get_state(guild_id, "config", "settings") or {})
            self._settings[guild_id] = config
        return self._settings[guild_id]

    def save_settings(self, guild_id):
        self.store.set_state(guild_id, "config", "settings", self.settings(guild_id))

    def member_lock(self, guild_id, member_id):
        key = (guild_id, member_id)
        lock = self._member_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._member_locks[key] = lock
        return lock

    def is_trusted(self, member):
        if (
            member.id == member.guild.owner_id
            or self.bot.user
            and member.id == self.bot.user.id
        ):
            return True
        config = self.settings(member.guild.id)
        return member.id in config["trusted_users"] or any(
            role.id in config["trusted_roles"] for role in member.roles
        )

    async def resolve_member(self, guild, member_id):
        try:
            return await guild.fetch_member(member_id)
        except discord.NotFound:
            return None
        except discord.HTTPException:
            return guild.get_member(member_id)

    def can_manage(self, member):
        me = member.guild.me
        return bool(
            me
            and member.id not in (member.guild.owner_id, me.id)
            and me.top_role > member.top_role
        )

    def safe_role(self, role):
        return bool(
            role
            and not role.is_default()
            and not role.managed
            and role < role.guild.me.top_role
            and not any(
                getattr(role.permissions, name) for name in DANGEROUS_PERMISSIONS
            )
        )

    async def log(self, guild, title, description, color=None):
        now = time.monotonic()
        key = (guild.id, title, description[:120])
        if now - self._log_times.get(key, -60) < 5:
            return
        self._log_times[key] = now
        channel = guild.get_channel(self.settings(guild.id)["log_channel"] or 0)
        if not isinstance(channel, discord.TextChannel):
            logger.warning("Security [%s] %s: %s", guild.id, title, description)
            return
        embed = discord.Embed(
            title=title[:256],
            description=description[:4000],
            color=color or discord.Color.orange(),
            timestamp=discord.utils.utcnow(),
        )
        try:
            await channel.send(
                embed=embed, allowed_mentions=discord.AllowedMentions.none()
            )
        except discord.HTTPException:
            logger.warning(
                "Could not deliver security log for guild %s: %s", guild.id, title
            )

    async def _apply_gate(self, member, mode, channels=None):
        guild = member.guild
        config = self.settings(guild.id)
        state = self.store.get_state(guild.id, "gate", member.id) or {"channels": {}}
        state["mode"] = mode
        failures = 0
        channels = [
            channel
            for channel in (guild.channels if channels is None else channels)
            if not isinstance(channel, discord.CategoryChannel)
        ]
        for channel in channels:
            current = channel.overwrites_for(member)
            overwrite = copy.deepcopy(current)
            visible = mode == "pending" and channel.id == config["verification_channel"]
            for name in GATE_PERMISSIONS:
                setattr(overwrite, name, False)
            if visible:
                overwrite.view_channel = True
                overwrite.send_messages = True
                overwrite.use_application_commands = True
            if overwrite == current:
                continue
            key = str(channel.id)
            if key not in state["channels"]:
                allow, deny = current.pair()
                state["channels"][key] = {"allow": allow.value, "deny": deny.value}
            allow, deny = overwrite.pair()
            state["channels"][key].update(
                applied_allow=allow.value, applied_deny=deny.value
            )
            self.store.set_state(guild.id, "gate", member.id, state)
            try:
                await channel.set_permissions(
                    member, overwrite=overwrite, reason=f"Security: {mode} access gate"
                )
            except discord.NotFound:
                state["channels"].pop(key, None)
            except discord.HTTPException:
                failures += 1
        self.store.set_state(guild.id, "gate", member.id, state)
        if failures:
            await self.log(
                guild,
                "Access gate incomplete",
                f"Member {member.id}: could not restrict {failures} channels. Check permissions.",
            )
        return failures == 0

    async def _restore_gate(self, member):
        guild = member.guild
        state = self.store.get_state(guild.id, "gate", member.id)
        if not state:
            return True
        for channel_id, saved in list(state["channels"].items()):
            channel = guild.get_channel(int(channel_id))
            if channel:
                current = channel.overwrites_for(member)
                original = discord.PermissionOverwrite.from_pair(
                    discord.Permissions(saved["allow"]),
                    discord.Permissions(saved["deny"]),
                )
                applied = discord.PermissionOverwrite.from_pair(
                    discord.Permissions(saved["applied_allow"]),
                    discord.Permissions(saved["applied_deny"]),
                )
                for name in GATE_PERMISSIONS:
                    if getattr(current, name) == getattr(applied, name):
                        setattr(current, name, getattr(original, name))
                try:
                    await channel.set_permissions(
                        member,
                        overwrite=None if current.is_empty() else current,
                        reason="Security: restore member access",
                    )
                except discord.NotFound:
                    pass
                except discord.HTTPException:
                    return False
            state["channels"].pop(channel_id, None)
            self.store.set_state(guild.id, "gate", member.id, state)
        self.store.delete_state(guild.id, "gate", member.id)
        return True

    async def quarantine_member(self, member, reason, existing_only=False):
        async with self.member_lock(member.guild.id, member.id):
            guild = member.guild
            member = await self.resolve_member(guild, member.id)
            if member is None:
                return "Failed: member is no longer in the server."
            state = self.store.get_state(guild.id, "quarantine", member.id)
            if existing_only and not state:
                return "Quarantine was already released."
            if not self.can_manage(member) or self.is_trusted(member) and not state:
                return (
                    "Failed: member is trusted, owns the server, or is above my role."
                )
            config = self.settings(guild.id)
            role = guild.get_role(config["quarantine_role"] or 0)
            if not self.safe_role(role):
                return "Failed: run /security setup to repair the quarantine role."
            retained = [r for r in member.roles if r.managed]
            if any(
                any(getattr(r.permissions, name) for name in DANGEROUS_PERMISSIONS)
                for r in [guild.default_role, *retained]
            ):
                await self.log(
                    guild,
                    "Quarantine blocked",
                    f"Member {member.id} has unremovable dangerous permissions. Use kick/ban or repair those roles.",
                )
                return "Failed: dangerous permissions on @everyone or a managed role cannot be removed."
            if not state:
                state = {
                    "roles": [
                        r.id
                        for r in member.roles
                        if not r.is_default() and not r.managed and r != role
                    ],
                    "reason": reason[:500],
                    "at": time.time(),
                    "pending": self.store.get_state(guild.id, "pending", member.id),
                    "unverified_role": config["unverified_role"],
                }
                self.store.set_state(guild.id, "quarantine", member.id, state)
            try:
                await member.edit(
                    roles=[*retained, role],
                    reason=f"Security quarantine: {reason}"[:512],
                )
            except discord.HTTPException as error:
                await self.log(
                    guild,
                    "Quarantine failed",
                    f"Member {member.id}: {error}. Recovery snapshot retained.",
                )
                return "Failed: Discord could not remove roles. The recovery snapshot was saved."
            complete = await self._apply_gate(member, "quarantine")
            self.store.delete_state(guild.id, "pending", member.id)
            if member.voice and guild.me.guild_permissions.move_members:
                try:
                    await member.move_to(None, reason="Security quarantine")
                except discord.HTTPException:
                    complete = False
            await self.log(
                guild,
                "Member quarantined",
                f"Member: {member.id}\nReason: {reason}\nAccess gate: {'complete' if complete else 'incomplete; check permissions'}",
            )
            return (
                "Quarantined."
                if complete
                else "Quarantined roles; some channel or voice restrictions failed. Check permissions."
            )

    async def release_member(self, member):
        async with self.member_lock(member.guild.id, member.id):
            guild = member.guild
            state = self.store.get_state(guild.id, "quarantine", member.id)
            if not state:
                return "This member is not quarantined."
            member = await self.resolve_member(guild, member.id)
            if member is None:
                return "Failed: the member is no longer in the server."
            if not self.can_manage(member):
                return "Failed: this member is above my role."
            config = self.settings(guild.id)
            inactive_roles = (
                {config["unverified_role"], state.get("unverified_role")}
                if not config["verification"]
                else set()
            )
            roles = [
                r
                for r in member.roles
                if not r.is_default()
                and r.id != config["quarantine_role"]
                and r.id not in inactive_roles
            ]
            missing = []
            for role_id in state["roles"]:
                if role_id in inactive_roles:
                    continue
                role = guild.get_role(role_id)
                if self.safe_role(role):
                    if role not in roles:
                        roles.append(role)
                else:
                    missing.append(str(role_id))
            await member.edit(roles=roles, reason="Security: owner released quarantine")
            pending = state.get("pending") if config["verification"] else None
            if pending:
                self.store.set_state(
                    guild.id, "pending", member.id, {"joined": time.time()}
                )
            restored = (
                await self._apply_gate(member, "pending")
                if pending
                else await self._restore_gate(member)
            )
            if not restored:
                await self._apply_gate(member, "quarantine")
                return "Release incomplete. Recovery records were retained; retry after repairing permissions."
            self.store.delete_state(guild.id, "quarantine", member.id)
            await self.log(
                guild,
                "Quarantine released",
                f"Member {member.id}. Unrestorable role IDs: {', '.join(missing) or 'none'}.",
            )
            return "Quarantine released." + (
                f" Roles no longer manageable: {', '.join(missing)}." if missing else ""
            )

    async def punish(self, member, reason):
        if self.is_trusted(member) or not self.can_manage(member):
            await self.log(
                member.guild,
                "Security action blocked",
                f"Member {member.id}: trusted or above my role.\n{reason}",
            )
            return "Failed: member is trusted or above my role."
        action = self.settings(member.guild.id)["nuke_action"]
        if action == "quarantine":
            return await self.quarantine_member(member, reason)
        try:
            if action == "ban":
                await member.ban(
                    reason=f"Security: {reason}"[:512], delete_message_seconds=0
                )
            else:
                await member.kick(reason=f"Security: {reason}"[:512])
        except discord.HTTPException:
            return await self.quarantine_member(member, reason)
        await self.log(
            member.guild,
            "Security enforcement",
            f"Member {member.id}: {action}.\n{reason}",
        )
        return f"Applied {action}."

    async def mark_pending(self, member, existing_only=False):
        async with self.member_lock(member.guild.id, member.id):
            guild = member.guild
            config = self.settings(guild.id)
            if not config["enabled"] or not config["verification"]:
                return False
            pending = self.store.get_state(guild.id, "pending", member.id)
            if existing_only and not pending:
                return False
            if (
                self.is_trusted(member)
                and not pending
                or member.bot
                or self.store.get_state(guild.id, "quarantine", member.id)
            ):
                return False
            role = guild.get_role(config["unverified_role"] or 0)
            if (
                not self.safe_role(role)
                or not self.can_manage(member)
                or member.guild_permissions.administrator
            ):
                await self.log(
                    guild,
                    "Verification gate failed",
                    f"Member {member.id}: check role hierarchy and verification roles.",
                )
                return False
            if not self.store.get_state(guild.id, "pending", member.id):
                self.store.set_state(
                    guild.id, "pending", member.id, {"joined": time.time()}
                )
            try:
                await member.add_roles(role, reason="Security: verification required")
            except discord.HTTPException:
                await self.log(
                    guild,
                    "Verification role failed",
                    f"Could not mark member {member.id} unverified.",
                )
            config = self.settings(guild.id)
            if not config["enabled"] or not config["verification"]:
                return False
            return await self._apply_gate(member, "pending")

    async def release_pending(self, member):
        async with self.member_lock(member.guild.id, member.id):
            guild = member.guild
            config = self.settings(guild.id)
            if self.store.get_state(guild.id, "quarantine", member.id):
                return False
            member = await self.resolve_member(guild, member.id)
            if member is None:
                return False
            verified = guild.get_role(config["verified_role"] or 0)
            safe_verified = self.safe_role(verified)
            if (config["verification"] and not safe_verified) or not self.can_manage(
                member
            ):
                return False
            unverified = guild.get_role(config["unverified_role"] or 0)
            if config["verification"] and safe_verified:
                await member.add_roles(
                    verified, reason="Security: verification completed"
                )
            if unverified and unverified in member.roles:
                await member.remove_roles(
                    unverified, reason="Security: verification completed"
                )
            if not await self._restore_gate(member):
                if self.settings(guild.id)["verification"]:
                    await self._apply_gate(member, "pending")
                return False
            self.store.delete_state(guild.id, "pending", member.id)
            await self.log(
                guild,
                "Member verified"
                if config["verification"]
                else "Verification gate released",
                f"Member {member.id} completed verification."
                if config["verification"]
                else f"Restored access for member {member.id} after verification was disabled.",
                discord.Color.green(),
            )
            return True

    async def begin_verification(self, interaction):
        guild = interaction.guild
        member = interaction.user
        if not guild or not isinstance(member, discord.Member):
            await self.respond(interaction, "Verify inside the server.")
            return
        config = self.settings(guild.id)
        if not config["enabled"] or not config["verification"]:
            await self.respond(interaction, "Verification is currently disabled.")
            return
        if self.store.get_state(guild.id, "quarantine", member.id):
            await self.respond(
                interaction, "You are quarantined. Contact the server owner for review."
            )
            return
        raid = self.store.get_state(guild.id, "raid", "active") or {}
        if raid.get("until", 0) > time.time():
            await self.respond(
                interaction,
                "Verification is paused while raid protection is active. Please try again later.",
            )
            return
        if (
            self.is_trusted(member)
            or config["verified_role"] in [role.id for role in member.roles]
            and not self.store.get_state(guild.id, "pending", member.id)
        ):
            await self.respond(interaction, "You are already verified.")
            return
        if (discord.utils.utcnow() - member.created_at).total_seconds() < config[
            "min_account_age_hours"
        ] * 3600:
            await self.respond(
                interaction,
                "Your account is too new for this server. Contact the server owner.",
            )
            return
        key = (guild.id, member.id)
        previous = self._challenges.get(key, {})
        if previous.get("blocked_until", 0) > time.time():
            await self.respond(
                interaction, "Too many attempts. Please wait five minutes."
            )
            return
        if previous.get("issued", 0) + 5 > time.time():
            await self.respond(
                interaction,
                "Please wait a few seconds before requesting another challenge.",
            )
            return
        left, right = secrets.randbelow(40) + 10, secrets.randbelow(40) + 10
        token = secrets.token_hex(16)
        self._challenges[key] = {
            "answer": str(left + right),
            "token": token,
            "expires": time.time() + 120,
            "issued": time.time(),
            "failures": previous.get("failures", 0),
        }
        await interaction.response.send_modal(
            VerificationModal(self, member.id, token, left, right)
        )

    async def complete_verification(self, interaction, token, answer):
        guild = interaction.guild
        key = (guild.id, interaction.user.id)
        challenge = self._challenges.get(key)
        if (
            not challenge
            or challenge.get("token") != token
            or challenge.get("expires", 0) < time.time()
        ):
            await self.respond(
                interaction, "This challenge expired. Request a new one with /verify."
            )
            return
        challenge["token"] = None
        if not secrets.compare_digest(
            answer.strip().encode(), challenge["answer"].encode()
        ):
            challenge["failures"] += 1
            if challenge["failures"] >= 5:
                challenge["blocked_until"] = time.time() + 300
            await self.respond(
                interaction, "Incorrect answer. Request a new challenge with /verify."
            )
            return
        config = self.settings(guild.id)
        raid = self.store.get_state(guild.id, "raid", "active") or {}
        if (
            not config["enabled"]
            or not config["verification"]
            or raid.get("until", 0) > time.time()
        ):
            await self.respond(
                interaction, "Verification is temporarily unavailable. Try again later."
            )
            return
        await interaction.response.defer(ephemeral=True)
        member = await self.resolve_member(guild, interaction.user.id)
        if member is None or self.store.get_state(guild.id, "quarantine", member.id):
            await self.respond(
                interaction, "Quarantined members require review by the server owner."
            )
            return
        if await self.release_pending(member):
            self._challenges.pop(key, None)
            await self.respond(
                interaction, "Verification complete. You can now access the server."
            )
        else:
            await self.respond(
                interaction,
                "Verification could not restore access. Please contact the server owner.",
            )

    @tasks.loop(seconds=30)
    async def maintenance(self):
        try:
            await self._security_maintenance()
            self._nuke_cleanup()
            now = time.time()
            self._challenges = {
                key: value
                for key, value in self._challenges.items()
                if max(value.get("expires", 0), value.get("blocked_until", 0)) > now
            }
            self._log_times = {
                key: value
                for key, value in self._log_times.items()
                if time.monotonic() - value < 60
            }
        except Exception:
            logger.exception("Security maintenance failed")

    @maintenance.before_loop
    async def before_maintenance(self):
        await self.bot.wait_until_ready()

    @commands.Cog.listener("on_guild_channel_create")
    async def protect_new_channel(self, channel):
        guild = channel.guild
        if not self.settings(guild.id)["enabled"]:
            return
        ids = {
            int(key)
            for kind in (
                ("pending", "quarantine")
                if self.settings(guild.id)["verification"]
                else ("quarantine",)
            )
            for key, _ in self.store.states(guild.id, kind)
        }
        for member_id in ids:
            member = await self.resolve_member(guild, member_id)
            if member:
                async with self.member_lock(guild.id, member_id):
                    if self.store.get_state(guild.id, "quarantine", member_id):
                        mode = "quarantine"
                    elif self.settings(guild.id)[
                        "verification"
                    ] and self.store.get_state(guild.id, "pending", member_id):
                        mode = "pending"
                    else:
                        continue
                    await self._apply_gate(member, mode, channels=[channel])

    @commands.Cog.listener("on_guild_channel_update")
    async def protect_channel_permissions(self, before, after):
        if before.overwrites != after.overwrites:
            if isinstance(after, discord.CategoryChannel):
                for channel in after.channels:
                    await self.protect_new_channel(channel)
            else:
                await self.protect_new_channel(after)

    @commands.Cog.listener("on_member_update")
    async def protect_restricted_member(self, before, after):
        if before.roles == after.roles or not self.settings(after.guild.id)["enabled"]:
            return
        if self.store.get_state(after.guild.id, "quarantine", after.id):
            role_id = self.settings(after.guild.id)["quarantine_role"]
            if role_id not in [role.id for role in after.roles] or any(
                not role.is_default() and not role.managed and role.id != role_id
                for role in after.roles
            ):
                await self.quarantine_member(
                    after, "Quarantine role tampering", existing_only=True
                )
        elif self.settings(after.guild.id)["verification"] and self.store.get_state(
            after.guild.id, "pending", after.id
        ):
            await self.mark_pending(after, existing_only=True)

    def validate_setup_permissions(self, guild):
        missing = [
            name.replace("_", " ")
            for name in REQUIRED_PERMISSIONS
            if not getattr(guild.me.guild_permissions, name)
        ]
        if missing:
            raise ValueError(f"Missing bot permissions: {', '.join(missing)}.")
        if any(
            getattr(guild.default_role.permissions, name)
            for name in DANGEROUS_PERMISSIONS
        ):
            raise ValueError(
                "Remove dangerous management permissions from @everyone before enabling protection."
            )

    async def apply_role_restrictions(
        self, guild, config, *, roles=None, channels=None
    ):
        role_fields = ("quarantine_role",) + (
            ("unverified_role",) if config["verification"] else ()
        )
        roles = roles or {}
        target_channels = {channel.id: channel for channel in guild.channels}
        target_channels.update({channel.id: channel for channel in channels or ()})
        for channel in sorted(
            target_channels.values(),
            key=lambda item: not isinstance(item, discord.CategoryChannel),
        ):
            for key in role_fields:
                role = guild.get_role(config[key] or 0) or roles.get(config[key])
                if not self.safe_role(role):
                    raise ValueError(
                        f"Choose a safe {key.replace('_', ' ')} below the bot's role."
                    )
                overwrite = channel.overwrites_for(role)
                for name in GATE_PERMISSIONS:
                    setattr(overwrite, name, False)
                if (
                    key == "unverified_role"
                    and channel.id == config["verification_channel"]
                ):
                    overwrite.view_channel = True
                    overwrite.send_messages = True
                    overwrite.use_application_commands = True
                await channel.set_permissions(
                    role, overwrite=overwrite, reason="Security access restrictions"
                )

    async def setup_protection(
        self,
        guild,
        log_channel=None,
        verification_channel=None,
        *,
        enable_verification=False,
    ):
        self.validate_setup_permissions(guild)
        config = self.settings(guild.id)
        expected = copy.deepcopy(config)
        verification_requested = (
            enable_verification
            or config["verification"]
            or verification_channel is not None
        )
        log_channel = log_channel or guild.get_channel(config["log_channel"] or 0)
        if verification_requested:
            verification_channel = verification_channel or guild.get_channel(
                config["verification_channel"] or 0
            )
        if (
            verification_channel
            and log_channel
            and verification_channel.id == log_channel.id
        ):
            raise ValueError("Choose separate logging and verification channels.")
        for channel in (log_channel, verification_channel):
            if channel is not None:
                self.validate_message_channel(guild, channel)
        role_definitions = [("quarantine_role", "Quarantined")]
        if verification_requested:
            role_definitions.extend(
                (("unverified_role", "Unverified"), ("verified_role", "Verified"))
            )
            role_ids = [
                config[key] for key, _ in role_definitions if config[key] is not None
            ]
            if len(role_ids) != len(set(role_ids)):
                raise ValueError(
                    "Quarantine, unverified, and verified roles must be different roles."
                )
        resolved_roles = {}
        for key, name in role_definitions:
            role = guild.get_role(config[key] or 0)
            if role and not self.safe_role(role):
                raise ValueError(
                    f"Repair the {name} role permissions or move my role above it, then retry."
                )
            if role:
                resolved_roles[role.id] = role
        for key, name in role_definitions:
            if config[key] not in resolved_roles:
                role = await guild.create_role(
                    name=name,
                    permissions=discord.Permissions.none(),
                    reason="Security setup",
                )
                self.check_configuration(guild.id, expected)
                config = self.settings(guild.id)
                config[key] = role.id
                self.save_settings(guild.id)
                expected = copy.deepcopy(config)
                resolved_roles[role.id] = role
                if not self.safe_role(role):
                    raise ValueError(
                        f"Repair the {name} role permissions or move my role above it, then retry."
                    )
        if log_channel is None:
            log_channel = await guild.create_text_channel(
                "security-logs",
                overwrites={
                    guild.default_role: discord.PermissionOverwrite(view_channel=False),
                    guild.me: discord.PermissionOverwrite(
                        view_channel=True, send_messages=True, embed_links=True
                    ),
                },
                reason="Security setup",
            )
        if verification_channel is None and verification_requested:
            self.check_configuration(guild.id, expected)
            verification_channel = await guild.create_text_channel(
                "verification",
                overwrites={
                    guild.default_role: discord.PermissionOverwrite(view_channel=False),
                    guild.me: discord.PermissionOverwrite(
                        view_channel=True, send_messages=True, embed_links=True
                    ),
                },
                reason="Security verification repair",
            )
        self.check_configuration(guild.id, expected)
        candidate = copy.deepcopy(expected)
        candidate["log_channel"] = log_channel.id
        if verification_channel:
            candidate["verification_channel"] = verification_channel.id
            candidate["verification"] = True
        await self.apply_role_restrictions(
            guild,
            candidate,
            roles=resolved_roles,
            channels=[
                channel for channel in (log_channel, verification_channel) if channel
            ],
        )
        self.check_configuration(guild.id, expected)
        config = self.settings(guild.id)
        config.update(
            log_channel=candidate["log_channel"],
            verification_channel=candidate["verification_channel"],
            verification=candidate["verification"],
            enabled=True,
        )
        self.save_settings(guild.id)
        warnings = await self.refresh_pending_members(guild)
        warnings.extend(await self.refresh_quarantined_members(guild, limit=25))
        if verification_channel:
            try:
                await self._send_verification_panel(verification_channel)
            except discord.HTTPException:
                warnings.append(
                    "Security is enabled, but the verification panel could not be posted. Retry Post verification panel."
                )
        return warnings

    def check_configuration(self, guild_id, expected):
        if self.settings(guild_id) != expected:
            raise ValueError(
                "Security settings changed during this operation. Reload before retrying; some Discord permissions may already have changed."
            )

    async def repair_protection(self, guild):
        self.validate_setup_permissions(guild)
        expected = copy.deepcopy(self.settings(guild.id))
        if not all(
            self.safe_role(guild.get_role(expected[key] or 0))
            for key in protection_role_fields(expected)
        ):
            raise ValueError(
                "Choose valid protection roles, or run security setup to create missing roles."
            )
        if expected["verification"]:
            self.validate_message_channel(
                guild, guild.get_channel(expected["verification_channel"] or 0)
            )
        await self.apply_role_restrictions(guild, expected)
        self.check_configuration(guild.id, expected)
        warnings = await self.refresh_pending_members(guild)
        warnings.extend(await self.refresh_quarantined_members(guild, limit=25))
        return warnings

    async def refresh_quarantined_members(self, guild, limit=25, retry_only=False):
        records = dict(self.store.states(guild.id, "quarantine"))
        queued = self.store.get_state(guild.id, "config", "quarantine_refresh") or []
        member_ids = list(
            dict.fromkeys(queued if retry_only and queued else [*queued, *records])
        )
        attempted = member_ids[:limit]
        failures = []
        for member_id in attempted:
            if member_id not in records:
                continue
            try:
                member = await self.resolve_member(guild, int(member_id))
                if member is None:
                    continue
                result = await self.quarantine_member(
                    member, "Security restrictions repaired", existing_only=True
                )
                if result not in ("Quarantined.", "Quarantine was already released."):
                    failures.append(member_id)
            except discord.HTTPException:
                failures.append(member_id)
                logger.exception(
                    "Could not refresh quarantine access for member %s in guild %s",
                    member_id,
                    guild.id,
                )
        remaining = [
            member_id for member_id in member_ids if member_id not in attempted
        ]
        retry = [*remaining, *failures]
        if retry:
            self.store.set_state(guild.id, "config", "quarantine_refresh", retry)
            return [
                f"Quarantine repair is still pending for {len(retry)} member(s). Check permissions; repairs will retry automatically."
            ]
        self.store.delete_state(guild.id, "config", "quarantine_refresh")
        return []

    def validate_message_channel(self, guild, channel):
        if not isinstance(channel, discord.TextChannel) or channel.guild.id != guild.id:
            raise ValueError("Choose a text channel in this server.")
        permissions = channel.permissions_for(guild.me)
        if not (
            permissions.view_channel
            and permissions.send_messages
            and permissions.embed_links
        ):
            raise ValueError(
                f"The bot needs View Channel, Send Messages, and Embed Links in #{channel.name}."
            )

    async def configure_verification(self, guild, channel=None):
        config = self.settings(guild.id)
        if not config["enabled"] or not self.safe_role(
            guild.get_role(config["quarantine_role"] or 0)
        ):
            raise ValueError(
                "Run core security setup first to create the quarantine role."
            )
        if channel is not None:
            self.validate_message_channel(guild, channel)
            if channel.id == config["log_channel"]:
                raise ValueError("Choose a channel separate from security logs.")
            return await self.setup_protection(guild, verification_channel=channel)
        return await self.setup_protection(guild, enable_verification=True)

    async def refresh_pending_members(self, guild, limit=None, retry_only=False):
        locks = getattr(self, "_pending_refresh_locks", None)
        if locks is None:
            self._pending_refresh_locks = locks = {}
        async with locks.setdefault(guild.id, asyncio.Lock()):
            pending = dict(self.store.states(guild.id, "pending"))
            queued = self.store.get_state(guild.id, "config", "pending_refresh") or []
            member_ids = list(
                dict.fromkeys(queued if retry_only and queued else [*queued, *pending])
            )
            attempted = member_ids if limit is None else member_ids[:limit]
            failures = []
            for member_id in attempted:
                if member_id not in pending:
                    continue
                try:
                    member = await self.resolve_member(guild, int(member_id))
                    if member is None:
                        failures.append(member_id)
                        continue
                    if self.store.get_state(guild.id, "quarantine", member.id):
                        continue
                    config = self.settings(guild.id)
                    if config["verification"]:
                        success = await self.mark_pending(member, existing_only=True)
                    else:
                        success = await self.release_pending(member)
                    if not success:
                        failures.append(member_id)
                except discord.HTTPException:
                    failures.append(member_id)
                    logger.exception(
                        "Could not refresh verification access for member %s in guild %s",
                        member_id,
                        guild.id,
                    )
            remaining = [
                member_id for member_id in member_ids if member_id not in attempted
            ]
            retry = [*remaining, *failures]
            if retry:
                self.store.set_state(guild.id, "config", "pending_refresh", retry)
            else:
                self.store.delete_state(guild.id, "config", "pending_refresh")
            if failures:
                return [
                    f"Settings saved, but {len(failures)} pending member access change(s) could not be applied. Check bot permissions; access changes will retry automatically."
                ]
            return []

    def set_raid_hold(self, guild_id, active):
        if active:
            config = self.settings(guild_id)
            if not config["enabled"] or not config["antiraid"]:
                raise ValueError(
                    "Enable security and anti-raid protection before starting a raid hold."
                )
            self.store.set_state(
                guild_id,
                "raid",
                "active",
                {"until": time.time() + config["raid_cooldown"]},
            )
        else:
            self.store.delete_state(guild_id, "raid", "active")
            self._recent_joins.pop(guild_id, None)

    @security.command(
        name="setup",
        description="Create protection roles, logging, and an optional verification panel.",
    )
    async def security_setup(
        self,
        interaction: discord.Interaction,
        log_channel: discord.TextChannel = None,
        verification_channel: discord.TextChannel = None,
    ):
        await interaction.response.defer(ephemeral=True)
        try:
            warnings = await self.setup_protection(
                interaction.guild, log_channel, verification_channel
            )
            config = self.settings(interaction.guild.id)
        except ValueError as error:
            await self.respond(interaction, str(error))
            return
        await self.log(
            interaction.guild,
            "Security enabled",
            f"Configured by server owner {interaction.user.id}.",
            discord.Color.green(),
        )
        await self.respond(
            interaction,
            "Core security setup is complete. Enabled modules use your saved settings. "
            + (
                "New members must complete verification. "
                if config["verification"]
                else "Add verification with /security panel. "
            )
            + "Use /security status and /security configure to review limits. Only explicitly trusted users and roles bypass protection. "
            "Keep my role above the members I protect against. Existing members are not automatically gated."
            + (" " + " ".join(warnings) if warnings else ""),
        )

    async def _send_verification_panel(self, channel):
        embed = discord.Embed(
            title="Verify to access the server",
            description="Press Verify and answer the challenge to unlock access. If you are quarantined, contact the server owner.",
            color=discord.Color.blurple(),
        )
        await channel.send(
            embed=embed,
            view=self._verification_view,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @security.command(
        name="status",
        description="Show active protections, limits, and permission problems.",
    )
    async def security_status(self, interaction: discord.Interaction):
        guild = interaction.guild
        config = self.settings(guild.id)
        embed = discord.Embed(
            title="Server security",
            color=discord.Color.green()
            if config["enabled"]
            else discord.Color.orange(),
        )
        embed.add_field(
            name="Protection",
            inline=False,
            value="\n".join(
                f"{key.title()}: {'on' if config[key] else 'off'}"
                for key in (
                    "enabled",
                    "antinuke",
                    "antiraid",
                    "automod",
                    "verification",
                )
            ),
        )
        embed.add_field(
            name="Limits",
            inline=False,
            value=(
                f"Anti-nuke: {config['nuke_limit']} actions / {config['nuke_window']}s; {config['nuke_action']}\n"
                f"Raid: {config['raid_joins']} joins / {config['raid_window']}s; {config['raid_cooldown']}s cooldown\n"
                f"Spam: {config['spam_messages']} messages / {config['spam_window']}s; {config['timeout_minutes']}m timeout\n"
                f"Minimum account age: {config['min_account_age_hours']}h\n"
                f"Quarantined: {len(self.store.states(guild.id, 'quarantine'))}; awaiting verification: {len(self.store.states(guild.id, 'pending'))}"
            ),
        )
        problems = []
        for key in protection_role_fields(config):
            if not self.safe_role(guild.get_role(config[key] or 0)):
                problems.append(
                    f"Repair {key.replace('_', ' ')} using /security setup."
                )
        for name in (
            "view_audit_log",
            "manage_roles",
            "manage_channels",
            "manage_messages",
            "manage_webhooks",
            "moderate_members",
            "kick_members",
            "ban_members",
        ):
            if not getattr(guild.me.guild_permissions, name):
                problems.append(f"Missing {name.replace('_', ' ')} permission.")
        if (
            config["antiraid"] or config["verification"]
        ) and not self.bot.intents.members:
            problems.append(
                "Enable the Members intent in code and the Developer Portal."
            )
        if config["automod"] and not self.bot.intents.message_content:
            problems.append("Enable the Message Content intent for auto-moderation.")
        if config["antinuke"] and not self.bot.intents.moderation:
            problems.append("Enable the moderation event intent.")
        if config["verification"] and not guild.get_channel(
            config["verification_channel"] or 0
        ):
            problems.append("Verification channel is missing; run /security panel.")
        if any(
            getattr(guild.default_role.permissions, name)
            for name in DANGEROUS_PERMISSIONS
        ):
            problems.append(
                "@everyone has dangerous permissions; quarantine may be ineffective."
            )
        embed.add_field(
            name="Checks",
            value="\n".join(problems)[:1024]
            or "Required roles, intents, and server permissions are available.",
            inline=False,
        )
        await self.respond(interaction, embed=embed)

    @security.command(
        name="settings", description="Show the server's saved security configuration."
    )
    async def security_settings(self, interaction: discord.Interaction):
        config = json.dumps(self.settings(interaction.guild.id), indent=2)
        await self.respond(
            interaction,
            embed=discord.Embed(
                title="Security settings", description=f"```json\n{config[:3900]}\n```"
            ),
        )

    @security.command(
        name="configure",
        description="Change a protection toggle, threshold, or anti-nuke action.",
    )
    async def security_configure(
        self, interaction: discord.Interaction, setting: str, value: str
    ):
        config = self.settings(interaction.guild.id)
        booleans = {
            key for key, default in DEFAULTS.items() if isinstance(default, bool)
        }
        if setting in booleans:
            if value.casefold() not in ("on", "off", "true", "false"):
                await self.respond(interaction, "Use on or off for this setting.")
                return
            parsed = value.casefold() in ("on", "true")
            if (
                parsed
                and setting == "enabled"
                and not all(
                    self.safe_role(interaction.guild.get_role(config[key] or 0))
                    for key in protection_role_fields(config)
                )
            ):
                await self.respond(
                    interaction,
                    "Run /security setup first to create valid protection roles.",
                )
                return
        elif setting in LIMITS:
            minimum, maximum = LIMITS[setting]
            try:
                parsed = int(value)
            except ValueError:
                parsed = minimum - 1
            if not minimum <= parsed <= maximum:
                await self.respond(
                    interaction, f"Use a whole number from {minimum} to {maximum}."
                )
                return
        elif setting == "nuke_action" and value in ("quarantine", "kick", "ban"):
            parsed = value
        else:
            await self.respond(
                interaction,
                "Choose a suggested setting. Anti-nuke actions are quarantine, kick, or ban.",
            )
            return
        await interaction.response.defer(ephemeral=True)
        warnings = []
        if setting == "verification" and parsed:
            try:
                warnings = await self.configure_verification(interaction.guild)
            except (ValueError, discord.HTTPException) as error:
                await self.respond(interaction, str(error))
                return
        else:
            config[setting] = parsed
            self.save_settings(interaction.guild.id)
        result = f"{setting} set to {parsed}."
        if setting == "verification":
            if not parsed:
                warnings = await self.refresh_pending_members(interaction.guild)
            result += (
                " " + " ".join(warnings)
                if warnings
                else " New arrivals must complete verification."
                if parsed
                else " Pending verification gates were released."
            )
        if setting == "enabled" and not parsed:
            result += " Existing quarantine and verification restrictions remain until released."
        await self.log(
            interaction.guild,
            "Configuration changed",
            f"Owner {interaction.user.id}: {result}",
        )
        await self.respond(interaction, result)

    @security_configure.autocomplete("setting")
    async def configure_options(self, interaction, current):
        names = (
            [key for key, value in DEFAULTS.items() if isinstance(value, bool)]
            + list(LIMITS)
            + ["nuke_action"]
        )
        return [
            app_commands.Choice(name=name, value=name)
            for name in names
            if current.casefold() in name
        ][:25]

    @security.command(
        name="trust",
        description="Add or remove an explicit security bypass for a user or role.",
    )
    async def security_trust(
        self,
        interaction: discord.Interaction,
        action: Literal["add", "remove"],
        member: discord.Member = None,
        role: discord.Role = None,
    ):
        if (member is None) == (role is None):
            await self.respond(interaction, "Choose exactly one member or role.")
            return
        config = self.settings(interaction.guild.id)
        target = member or role
        if role and (
            role.is_default()
            or role.id
            in (
                config["quarantine_role"],
                config["unverified_role"],
                config["verified_role"],
            )
        ):
            await self.respond(
                interaction, "Everyone and protection roles cannot be trusted."
            )
            return
        if (
            member
            and action == "add"
            and self.store.get_state(interaction.guild.id, "quarantine", member.id)
        ):
            await self.respond(
                interaction, "Release this member from quarantine before trusting them."
            )
            return
        key = "trusted_users" if member else "trusted_roles"
        if action == "add" and target.id not in config[key]:
            if len(config[key]) >= 100:
                await self.respond(
                    interaction,
                    "This trust list is full. Remove an existing entry first.",
                )
                return
            config[key].append(target.id)
        elif action == "remove" and target.id in config[key]:
            config[key].remove(target.id)
        self.save_settings(interaction.guild.id)
        await self.log(
            interaction.guild,
            "Trust list changed",
            f"Owner {interaction.user.id}: {action} {key} ID {target.id}.",
        )
        await self.respond(
            interaction,
            f"{action.title()} applied for {target.id}. Trusted members bypass automatic protection.",
        )

    @security.command(
        name="exempt", description="Add or remove an auto-moderation exemption."
    )
    async def security_exempt(
        self,
        interaction: discord.Interaction,
        action: Literal["add", "remove"],
        channel: discord.TextChannel = None,
        role: discord.Role = None,
    ):
        if (channel is None) == (role is None) or role and role.is_default():
            await self.respond(
                interaction,
                "Choose exactly one text channel or a role other than @everyone.",
            )
            return
        config = self.settings(interaction.guild.id)
        key = "exempt_channels" if channel else "exempt_roles"
        target = channel or role
        if action == "add" and target.id not in config[key]:
            if len(config[key]) >= 100:
                await self.respond(interaction, "This exemption list is full.")
                return
            config[key].append(target.id)
        elif action == "remove" and target.id in config[key]:
            config[key].remove(target.id)
        self.save_settings(interaction.guild.id)
        await self.respond(
            interaction, f"Auto-moderation exemption {action} applied for {target.id}."
        )

    @security.command(
        name="filter", description="Manage blocked words or attachment extensions."
    )
    async def security_filter(
        self,
        interaction: discord.Interaction,
        action: Literal["add", "remove", "clear"],
        kind: Literal["word", "extension"],
        value: app_commands.Range[str, 1, 100] = None,
    ):
        config = self.settings(interaction.guild.id)
        key = "blocked_words" if kind == "word" else "blocked_extensions"
        if action == "clear":
            config[key].clear()
        elif value is None:
            await self.respond(
                interaction, "Provide the word, phrase, or extension to change."
            )
            return
        else:
            value = unicodedata.normalize("NFKC", value).strip().casefold()
            if not value:
                await self.respond(interaction, "The filter value cannot be empty.")
                return
            if kind == "extension":
                value = "." + value.lstrip(".")
                if not re.fullmatch(r"\.[a-z0-9]{1,16}", value):
                    await self.respond(interaction, "Use an extension such as .exe.")
                    return
            if action == "add" and value not in config[key]:
                if len(config[key]) >= 100:
                    await self.respond(interaction, "This filter list is full.")
                    return
                config[key].append(value)
            elif action == "remove" and value in config[key]:
                config[key].remove(value)
        self.save_settings(interaction.guild.id)
        await self.respond(
            interaction, f"Updated {kind} filter ({len(config[key])} entries)."
        )

    @security.command(
        name="quarantine",
        description="Remove a member's roles and isolate them for review.",
    )
    async def security_quarantine(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: app_commands.Range[str, 1, 400] = "Quarantined by the server owner",
    ):
        await interaction.response.defer(ephemeral=True)
        await self.respond(interaction, await self.quarantine_member(member, reason))

    @security.command(
        name="release",
        description="Release a quarantined member and restore manageable roles.",
    )
    async def security_release(
        self, interaction: discord.Interaction, member: discord.Member
    ):
        await interaction.response.defer(ephemeral=True)
        await self.respond(interaction, await self.release_member(member))

    @security.command(
        name="quarantines",
        description="List saved quarantine cases, including members who left.",
    )
    async def security_quarantines(
        self,
        interaction: discord.Interaction,
        page: app_commands.Range[int, 1, 10000] = 1,
    ):
        states = self.store.states(interaction.guild.id, "quarantine")
        cases = states[(page - 1) * 10 : page * 10]
        description = "\n".join(
            f"`{key}`: {discord.utils.escape_markdown(value.get('reason', 'No reason'))[:180]}"
            for key, value in cases
        )
        await self.respond(
            interaction,
            embed=discord.Embed(
                title=f"Quarantines: page {page} ({len(states)} cases)",
                description=description or "No cases on this page.",
            ),
        )

    @security.command(
        name="panel",
        description="Enable verification and send its persistent button panel.",
    )
    async def security_panel(
        self, interaction: discord.Interaction, channel: discord.TextChannel = None
    ):
        await interaction.response.defer(ephemeral=True)
        try:
            warnings = await self.configure_verification(interaction.guild, channel)
        except ValueError as error:
            await self.respond(interaction, str(error))
            return
        await self.respond(
            interaction,
            "Verification is enabled. New arrivals must verify in the configured verification channel."
            + (" " + " ".join(warnings) if warnings else ""),
        )

    @security.command(
        name="verify-member",
        description="Manually verify a pending member after an owner review.",
    )
    async def security_verify_member(
        self, interaction: discord.Interaction, member: discord.Member
    ):
        await interaction.response.defer(ephemeral=True)
        success = await self.release_pending(member)
        await self.respond(
            interaction,
            "Member verified."
            if success
            else "Verification failed. Release quarantine first and check role permissions.",
        )

    @security.command(
        name="raid", description="Manually start or end the raid verification hold."
    )
    async def security_raid(self, interaction: discord.Interaction, active: bool):
        try:
            self.set_raid_hold(interaction.guild.id, active)
        except ValueError as error:
            await self.respond(interaction, str(error))
            return
        await self.log(
            interaction.guild,
            "Raid hold changed",
            f"Owner {interaction.user.id}: {'enabled' if active else 'disabled'}.",
        )
        await self.respond(
            interaction,
            "Raid hold enabled."
            if active
            else "Raid hold ended. Existing quarantines require owner review.",
        )

    @app_commands.command(
        name="verify", description="Complete server verification to unlock access."
    )
    @app_commands.guild_only()
    async def verify(self, interaction: discord.Interaction):
        await self.begin_verification(interaction)


async def setup(bot):
    await bot.add_cog(Security(bot))
