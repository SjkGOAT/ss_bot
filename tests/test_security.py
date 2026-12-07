import asyncio
import copy
import tempfile
import time
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord

from cogs.security import DEFAULTS, Security, SecurityStore


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "security.json"
        self.store = SecurityStore(self.path)

    def tearDown(self):
        self.store.close()
        self.directory.cleanup()

    def test_state_survives_restart(self):
        snapshot = {"roles": [42, 43], "reason": "Repeated channel deletions"}
        self.store.set_state(1, "quarantine", 10, snapshot)
        self.store.close()
        self.store = SecurityStore(self.path)
        self.assertEqual(self.store.get_state(1, "quarantine", 10), snapshot)

    def test_guilds_and_state_types_are_isolated(self):
        self.store.set_state(1, "pending", 10, {"joined": 100})
        self.store.set_state(1, "quarantine", 10, {"roles": [42]})
        self.store.set_state(2, "pending", 10, {"joined": 200})
        self.assertEqual(self.store.get_state(1, "pending", 10), {"joined": 100})
        self.assertEqual(self.store.get_state(2, "pending", 10), {"joined": 200})
        self.store.delete_state(1, "pending", 10)
        self.assertIsNone(self.store.get_state(1, "pending", 10))
        self.assertEqual(self.store.get_state(1, "quarantine", 10), {"roles": [42]})
        self.assertEqual(self.store.get_state(2, "pending", 10), {"joined": 200})

    def test_state_listing_replaces_existing_snapshot(self):
        self.store.set_state(1, "quarantine", 10, {"roles": [42]})
        self.store.set_state(1, "quarantine", 10, {"roles": [42, 43]})
        self.store.set_state(1, "pending", 20, {"joined": 200})
        self.assertEqual(
            dict(self.store.states(1, "quarantine")), {"10": {"roles": [42, 43]}}
        )


class TrustTests(unittest.TestCase):
    def setUp(self):
        self.cog = Security.__new__(Security)
        self.cog.bot = SimpleNamespace(user=SimpleNamespace(id=90))
        self.config = {"trusted_users": [], "trusted_roles": []}
        self.cog.settings = Mock(return_value=self.config)

    def member(self, member_id=10, role_ids=(), administrator=False):
        return SimpleNamespace(
            id=member_id,
            guild=SimpleNamespace(id=1, owner_id=99),
            guild_permissions=discord.Permissions(administrator=administrator),
            roles=[SimpleNamespace(id=role_id) for role_id in role_ids],
        )

    def test_administrator_is_not_automatically_trusted(self):
        self.assertFalse(self.cog.is_trusted(self.member(administrator=True)))

    def test_owner_and_self_are_trusted(self):
        self.assertTrue(self.cog.is_trusted(self.member(member_id=99)))
        self.assertTrue(self.cog.is_trusted(self.member(member_id=90)))

    def test_only_explicit_users_and_roles_are_trusted(self):
        self.config["trusted_users"] = [10]
        self.config["trusted_roles"] = [45]
        self.assertTrue(self.cog.is_trusted(self.member(member_id=10)))
        self.assertTrue(self.cog.is_trusted(self.member(member_id=11, role_ids=(45,))))
        self.assertFalse(self.cog.is_trusted(self.member(member_id=12, role_ids=(46,))))


class AntiNukeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.cog = Security.__new__(Security)
        self.cog.bot = SimpleNamespace(user=SimpleNamespace(id=90))
        self.config = copy.deepcopy(DEFAULTS)
        self.config["enabled"] = True
        self.cog.settings = Mock(return_value=self.config)
        self.cog.store = SecurityStore(":memory:")
        self.cog.is_trusted = Mock(return_value=False)
        self.cog.resolve_member = AsyncMock(return_value=SimpleNamespace(id=10))
        self.cog.punish = AsyncMock(return_value="Quarantined.")
        self.cog.log = AsyncMock()
        self.cog._nuke_rollback = AsyncMock(return_value="Recovered.")
        self.cog._init_antinuke()
        self.guild = SimpleNamespace(id=1, owner_id=99)

    async def asyncTearDown(self):
        self.cog.store.close()

    def entry(self, entry_id, action="channel_create", user_id=10):
        return SimpleNamespace(
            id=entry_id,
            action=SimpleNamespace(name=action),
            user_id=user_id,
            created_at=discord.utils.utcnow(),
            guild=self.guild,
            target=SimpleNamespace(id=20),
            before=SimpleNamespace(),
            after=SimpleNamespace(),
        )

    async def test_duplicate_audit_events_do_not_inflate_threshold(self):
        event = self.entry(1)
        for _ in range(10):
            await self.cog._nuke_audit_entry(event)
        self.cog.punish.assert_not_awaited()

    async def test_mixed_destructive_actions_share_one_threshold(self):
        for index, action in enumerate(
            ("channel_create", "role_delete", "webhook_delete")
        ):
            await self.cog._nuke_audit_entry(self.entry(index + 1, action))
        self.cog.punish.assert_awaited_once()
        self.assertEqual(self.cog._nuke_rollback.await_count, 3)

    async def test_dangerous_role_escalation_triggers_immediately(self):
        event = self.entry(1, "role_update")
        event.before.permissions = discord.Permissions.none()
        event.after.permissions = discord.Permissions(administrator=True)
        await self.cog._nuke_audit_entry(event)
        self.cog.punish.assert_awaited_once()
        self.cog._nuke_rollback.assert_awaited_once()

    async def test_owner_and_bot_actions_are_ignored(self):
        for index, actor_id in enumerate((99, 90)):
            await self.cog._nuke_audit_entry(self.entry(index + 1, user_id=actor_id))
        self.cog.resolve_member.assert_not_awaited()
        self.cog.punish.assert_not_awaited()

    async def test_stale_audit_events_are_ignored(self):
        event = self.entry(1)
        event.created_at -= timedelta(minutes=10)
        await self.cog._nuke_audit_entry(event)
        self.cog.resolve_member.assert_not_awaited()


class AutoModerationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.cog = Security.__new__(Security)
        self.config = copy.deepcopy(DEFAULTS)
        self.config["enabled"] = True
        self.cog.settings = Mock(return_value=self.config)
        self.cog.bot = SimpleNamespace(user=SimpleNamespace(id=90))
        self.cog.store = SecurityStore(":memory:")
        self.cog._automod_violation = AsyncMock()
        self.cog._init_automod()

    async def asyncTearDown(self):
        self.cog.store.close()

    def message(self, message_id, content, channel_id=20):
        return SimpleNamespace(
            id=message_id,
            content=content,
            guild=SimpleNamespace(id=1),
            author=SimpleNamespace(id=10),
            channel=SimpleNamespace(id=channel_id, parent_id=None),
            webhook_id=None,
            mention_everyone=False,
            attachments=[],
        )

    async def test_spam_is_detected_across_multiple_channels(self):
        for index in range(self.config["spam_messages"]):
            await self.cog._check_security_message(
                self.message(index, f"Message {index}", channel_id=20 + index)
            )
        self.cog._automod_violation.assert_awaited_once()
        self.assertEqual(self.cog._automod_violation.await_args.args[1], "message spam")

    async def test_edits_do_not_inflate_message_rate(self):
        message = self.message(1, "Original message")
        await self.cog._check_security_message(message)
        for index in range(10):
            await self.cog._check_security_message(
                self.message(1, f"Edited message {index}"), edited=True
            )
        self.cog._automod_violation.assert_not_awaited()
        self.assertEqual(len(self.cog._message_events[(1, 10)]), 1)

    async def test_invite_added_by_edit_is_moderated(self):
        await self.cog._check_security_message(self.message(1, "Hello"))
        await self.cog._check_security_message(
            self.message(1, "https://discord.gg/test"), edited=True
        )
        self.cog._automod_violation.assert_awaited_once()
        self.assertEqual(
            self.cog._automod_violation.await_args.args[1], "Discord invite links"
        )

    async def test_unicode_obfuscation_does_not_bypass_word_filter(self):
        self.config["blocked_words"] = ["forbidden"]
        await self.cog._check_security_message(
            self.message(1, "ＦＯＲ\u200bＢＩＤＤＥＮ")
        )
        self.cog._automod_violation.assert_awaited_once()
        self.assertEqual(
            self.cog._automod_violation.await_args.args[1], "blocked words"
        )

    async def test_quarantine_is_enforced_in_exempt_channel(self):
        self.config["exempt_channels"] = [20]
        self.cog.store.set_state(1, "quarantine", 10, {"roles": []})
        self.cog._automod_delete = AsyncMock()
        self.cog._automod_warn = AsyncMock()
        message = self.message(1, "Hello")
        await self.cog._check_security_message(message)
        self.cog._automod_delete.assert_awaited_once_with([message])
        self.cog._automod_violation.assert_not_awaited()

    async def test_abusive_webhook_is_deleted(self):
        webhook = SimpleNamespace(id=100, delete=AsyncMock())
        message = self.message(1, "spam")
        message.webhook_id = 100
        message.channel.webhooks = AsyncMock(return_value=[webhook])
        await self.cog._automod_webhook(message)
        webhook.delete.assert_awaited_once()


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        bot = SimpleNamespace(user=SimpleNamespace(id=90), guilds=[])
        with patch.dict("os.environ", {"SECURITY_JSON_DATABASE": ":memory:"}):
            self.cog = Security(bot)
        self.config = self.cog.settings(1)
        self.config.update(enabled=True, verification=True, quarantine_role=44)
        self.cog.log = AsyncMock()
        self.cog.is_trusted = Mock(return_value=False)
        self.cog.can_manage = Mock(return_value=True)
        self.cog.safe_role = Mock(return_value=True)
        self.default_role = self.role(1, default=True)
        self.original_role = self.role(42)
        self.quarantine_role = self.role(44)
        self.guild = SimpleNamespace(
            id=1,
            default_role=self.default_role,
            get_role=Mock(return_value=self.quarantine_role),
        )
        self.member = SimpleNamespace(
            id=10,
            guild=self.guild,
            roles=[self.default_role, self.original_role],
            voice=None,
            edit=AsyncMock(),
            add_roles=AsyncMock(),
            remove_roles=AsyncMock(),
            bot=False,
            guild_permissions=discord.Permissions.none(),
        )
        self.cog.resolve_member = AsyncMock(return_value=self.member)
        self.cog._apply_gate = AsyncMock(return_value=True)

    async def asyncTearDown(self):
        self.cog._verification_view.stop()
        self.cog.store.close()

    def role(self, role_id, default=False, managed=False, administrator=False):
        return SimpleNamespace(
            id=role_id,
            managed=managed,
            is_default=Mock(return_value=default),
            permissions=discord.Permissions(administrator=administrator),
        )

    async def test_quarantine_snapshot_survives_role_edit_failure(self):
        response = SimpleNamespace(status=403, reason="Forbidden")
        self.member.edit.side_effect = discord.Forbidden(
            response, "Missing permissions"
        )
        result = await self.cog.quarantine_member(
            self.member, "Channel deletion attack"
        )
        self.assertIn("Failed", result)
        snapshot = self.cog.store.get_state(1, "quarantine", 10)
        self.assertEqual(snapshot["roles"], [42])
        self.cog._apply_gate.assert_not_awaited()

    async def test_reapplying_quarantine_preserves_original_roles(self):
        self.cog.store.set_state(
            1, "quarantine", 10, {"roles": [42], "reason": "Original incident"}
        )
        self.member.roles = [self.default_role, self.quarantine_role]
        result = await self.cog.quarantine_member(self.member, "Quarantine tampering")
        self.assertEqual(result, "Quarantined.")
        snapshot = self.cog.store.get_state(1, "quarantine", 10)
        self.assertEqual(snapshot["roles"], [42])
        self.assertEqual(snapshot["reason"], "Original incident")

    async def test_unremovable_administrator_cannot_be_claimed_as_quarantined(self):
        self.member.roles.append(self.role(45, managed=True, administrator=True))
        result = await self.cog.quarantine_member(self.member, "Malicious bot")
        self.assertIn("Failed", result)
        self.member.edit.assert_not_awaited()
        self.assertIsNone(self.cog.store.get_state(1, "quarantine", 10))

    async def test_verification_cannot_release_quarantine(self):
        self.cog.store.set_state(1, "quarantine", 10, {"roles": [42]})
        self.assertFalse(await self.cog.release_pending(self.member))
        self.member.add_roles.assert_not_awaited()
        self.assertIsNotNone(self.cog.store.get_state(1, "quarantine", 10))

    async def test_disabling_verification_restores_pending_access_without_a_verified_role(
        self,
    ):
        unverified = self.role(43)
        self.config.update(verification=False, unverified_role=43, verified_role=99)
        self.guild.get_role = Mock(side_effect={43: unverified}.get)
        self.cog.safe_role = Mock(side_effect=lambda role: role is not None)
        self.member.roles = [self.default_role, unverified]
        self.cog.store.set_state(1, "pending", 10, {"joined": time.time()})
        self.cog._restore_gate = AsyncMock(return_value=True)
        self.assertTrue(await self.cog.release_pending(self.member))
        self.member.add_roles.assert_not_awaited()
        self.member.remove_roles.assert_awaited_once_with(
            unverified, reason="Security: verification completed"
        )
        self.assertIsNone(self.cog.store.get_state(1, "pending", 10))

    async def test_failed_disabled_verification_release_retains_recovery_without_regating(
        self,
    ):
        self.config.update(verification=False, unverified_role=None, verified_role=None)
        self.guild.get_role = Mock(return_value=None)
        self.cog.safe_role = Mock(return_value=False)
        self.cog.store.set_state(1, "pending", 10, {"joined": time.time()})
        self.cog._restore_gate = AsyncMock(return_value=False)
        self.assertFalse(await self.cog.release_pending(self.member))
        self.cog._apply_gate.assert_not_awaited()
        self.assertIsNotNone(self.cog.store.get_state(1, "pending", 10))

    async def test_quarantine_release_does_not_restore_disabled_unverified_role(self):
        unverified = self.role(43)
        self.config.update(verification=False, unverified_role=43)
        self.guild.get_role = Mock(
            side_effect={
                42: self.original_role,
                43: unverified,
                44: self.quarantine_role,
            }.get
        )
        self.member.roles = [self.default_role, self.quarantine_role]
        self.cog.store.set_state(
            1, "quarantine", 10, {"roles": [42, 43], "pending": {"joined": 1}}
        )
        self.cog._restore_gate = AsyncMock(return_value=True)
        self.assertEqual(
            await self.cog.release_member(self.member), "Quarantine released."
        )
        self.assertEqual(
            self.member.edit.call_args.kwargs["roles"], [self.original_role]
        )
        self.assertIsNone(self.cog.store.get_state(1, "pending", 10))

    async def test_completed_challenge_cannot_be_replayed(self):
        self.cog._challenges[(1, 10)] = {
            "token": "token",
            "answer": "30",
            "expires": time.time() + 120,
            "failures": 0,
        }
        self.cog.respond = AsyncMock()
        self.cog.release_pending = AsyncMock(return_value=True)
        interaction = SimpleNamespace(
            guild=self.guild,
            user=self.member,
            response=SimpleNamespace(defer=AsyncMock()),
        )
        await self.cog.complete_verification(interaction, "token", "30")
        await self.cog.complete_verification(interaction, "token", "30")
        self.cog.release_pending.assert_awaited_once()
        self.assertIn("expired", self.cog.respond.await_args.args[1])

    async def test_quarantine_added_during_challenge_prevents_verification(self):
        self.cog._challenges[(1, 10)] = {
            "token": "token",
            "answer": "30",
            "expires": time.time() + 120,
            "failures": 0,
        }
        self.cog.store.set_state(1, "quarantine", 10, {"roles": [42]})
        self.cog.respond = AsyncMock()
        self.cog.release_pending = AsyncMock()
        interaction = SimpleNamespace(
            guild=self.guild,
            user=self.member,
            response=SimpleNamespace(defer=AsyncMock()),
        )
        await self.cog.complete_verification(interaction, "token", "30")
        self.cog.release_pending.assert_not_awaited()
        self.assertIsNotNone(self.cog.store.get_state(1, "quarantine", 10))

    async def test_non_ascii_challenge_answer_is_rejected_without_error(self):
        self.cog._challenges[(1, 10)] = {
            "token": "token",
            "answer": "30",
            "expires": time.time() + 120,
            "failures": 0,
        }
        self.cog.respond = AsyncMock()
        self.cog.release_pending = AsyncMock()
        interaction = SimpleNamespace(guild=self.guild, user=self.member)
        await self.cog.complete_verification(interaction, "token", "三十")
        self.cog.release_pending.assert_not_awaited()
        self.assertIn("Incorrect", self.cog.respond.await_args.args[1])

    async def test_release_event_cannot_recreate_deleted_quarantine(self):
        self.cog.store.set_state(1, "quarantine", 10, {"roles": [42]})
        before = SimpleNamespace(roles=[self.default_role, self.quarantine_role])
        self.member.roles = [self.default_role, self.original_role]
        lock = self.cog.member_lock(1, 10)
        await lock.acquire()
        task = asyncio.create_task(
            self.cog.protect_restricted_member(before, self.member)
        )
        try:
            await asyncio.sleep(0)
            self.cog.store.delete_state(1, "quarantine", 10)
        finally:
            lock.release()
        await task
        self.member.edit.assert_not_awaited()
        self.assertIsNone(self.cog.store.get_state(1, "quarantine", 10))

    async def test_verification_event_cannot_recreate_deleted_pending_state(self):
        self.cog.store.set_state(1, "pending", 10, {"joined": time.time()})
        before = SimpleNamespace(roles=[self.default_role])
        lock = self.cog.member_lock(1, 10)
        await lock.acquire()
        task = asyncio.create_task(
            self.cog.protect_restricted_member(before, self.member)
        )
        try:
            await asyncio.sleep(0)
            self.cog.store.delete_state(1, "pending", 10)
        finally:
            lock.release()
        await task
        self.member.add_roles.assert_not_awaited()
        self.assertIsNone(self.cog.store.get_state(1, "pending", 10))

    async def test_access_gate_restores_original_permissions_preserving_new_unrelated_change(
        self,
    ):
        original = discord.PermissionOverwrite(send_messages=True, attach_files=True)
        active = copy.deepcopy(original)

        async def set_permissions(member, overwrite, reason):
            nonlocal active
            active = (
                copy.deepcopy(overwrite) if overwrite else discord.PermissionOverwrite()
            )

        channel = SimpleNamespace(
            id=20,
            overwrites_for=Mock(side_effect=lambda member: copy.deepcopy(active)),
            set_permissions=AsyncMock(side_effect=set_permissions),
        )
        self.guild.channels = [channel]
        self.guild.get_channel = Mock(return_value=channel)
        self.assertTrue(await Security._apply_gate(self.cog, self.member, "quarantine"))
        self.assertFalse(active.view_channel)
        self.assertFalse(active.send_messages)
        active.attach_files = False
        self.assertTrue(await self.cog._restore_gate(self.member))
        self.assertIsNone(active.view_channel)
        self.assertTrue(active.send_messages)
        self.assertFalse(active.attach_files)
        self.assertIsNone(self.cog.store.get_state(1, "gate", 10))

    async def test_failed_access_restoration_retains_recovery_record(self):
        original = discord.PermissionOverwrite(send_messages=True)
        applied = discord.PermissionOverwrite(view_channel=False, send_messages=False)
        old_allow, old_deny = original.pair()
        applied_allow, applied_deny = applied.pair()
        self.cog.store.set_state(
            1,
            "gate",
            10,
            {
                "mode": "quarantine",
                "channels": {
                    "20": {
                        "allow": old_allow.value,
                        "deny": old_deny.value,
                        "applied_allow": applied_allow.value,
                        "applied_deny": applied_deny.value,
                    }
                },
            },
        )
        response = SimpleNamespace(status=403, reason="Forbidden")
        channel = SimpleNamespace(
            overwrites_for=Mock(return_value=applied),
            set_permissions=AsyncMock(
                side_effect=discord.Forbidden(response, "Missing permissions")
            ),
        )
        self.guild.get_channel = Mock(return_value=channel)
        self.assertFalse(await self.cog._restore_gate(self.member))
        self.assertIn("20", self.cog.store.get_state(1, "gate", 10)["channels"])


if __name__ == "__main__":
    unittest.main()
