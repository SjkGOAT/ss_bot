import copy
import time
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord

from cogs.security import DEFAULTS, MessageRaidMixin, SecurityStore


class SecurityRaidTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.guild = SimpleNamespace(id=1, owner_id=999)
        self.config = copy.deepcopy(DEFAULTS)
        self.config.update(
            enabled=True,
            antiraid=True,
            automod=True,
            verification=False,
            raid_joins=3,
            raid_window=10,
            raid_cooldown=300,
            min_account_age_hours=0,
            spam_messages=3,
            spam_window=5,
        )
        self.cog = MessageRaidMixin.__new__(MessageRaidMixin)
        self.cog.store = SecurityStore(":memory:")
        self.cog.bot = SimpleNamespace(
            user=SimpleNamespace(id=900),
            guilds=[self.guild],
            get_guild=Mock(return_value=self.guild),
        )
        self.cog.settings = Mock(return_value=self.config)
        self.cog.is_trusted = Mock(return_value=False)
        self.cog.log = AsyncMock()
        self.cog.quarantine_member = AsyncMock(return_value="Quarantined.")
        self.cog.mark_pending = AsyncMock(return_value=True)
        self.cog.resolve_member = AsyncMock()
        self.cog._init_automod()

    async def asyncTearDown(self):
        self.cog.store.close()

    def member(self, member_id):
        return SimpleNamespace(
            id=member_id,
            bot=False,
            guild=self.guild,
            created_at=discord.utils.utcnow() - timedelta(days=30),
        )

    def message(self, message_id, content, channel_id=20, webhook_id=None):
        channel = SimpleNamespace(
            id=channel_id,
            parent_id=None,
            mention=f"<#${channel_id}>",
            send=AsyncMock(),
        )
        return SimpleNamespace(
            id=message_id,
            content=content,
            guild=self.guild,
            author=SimpleNamespace(id=77),
            channel=channel,
            webhook_id=webhook_id,
            mention_everyone=False,
            attachments=[],
        )

    async def test_join_burst_quarantines_entire_detected_cohort(self):
        members = {member_id: self.member(member_id) for member_id in (10, 11, 12)}
        self.cog.resolve_member.side_effect = lambda guild, member_id: members.get(
            member_id
        )
        for member_id in members:
            await self.cog.on_member_join(members[member_id])
        self.assertEqual(
            {call.args[0].id for call in self.cog.quarantine_member.await_args_list},
            {10, 11, 12},
        )
        active = self.cog.store.get_state(1, "raid", "active")
        self.assertGreater(active["until"], time.time())

    async def test_persisted_raid_cooldown_survives_memory_cache_reset(self):
        self.cog.store.set_state(1, "raid", "active", {"until": time.time() + 300})
        first = self.member(20)
        await self.cog.on_member_join(first)
        self.assertEqual(self.cog.quarantine_member.await_count, 1)
        self.cog._init_automod()
        second = self.member(21)
        await self.cog.on_member_join(second)
        self.assertEqual(self.cog.quarantine_member.await_count, 2)
        self.assertEqual(
            [call.args[1] for call in self.cog.quarantine_member.await_args_list],
            ["Joined during an active raid", "Joined during an active raid"],
        )

    async def test_verification_expiry_quarantines_expired_pending_member(self):
        self.config.update(verification=True, verification_timeout_minutes=1)
        member = self.member(30)
        self.cog.resolve_member.return_value = member

        async def quarantine(member, reason):
            self.cog.store.delete_state(1, "pending", member.id)
            self.cog.store.set_state(1, "quarantine", member.id, {"reason": reason})
            return "Quarantined."

        self.cog._raid_quarantine = AsyncMock(side_effect=quarantine)
        self.cog.store.set_state(1, "pending", 30, {"joined": time.time() - 120})
        await self.cog._security_maintenance()
        self.cog._raid_quarantine.assert_awaited_once_with(
            member, "Verification deadline expired"
        )
        self.assertIsNone(self.cog.store.get_state(1, "pending", 30))
        self.assertIsNotNone(self.cog.store.get_state(1, "quarantine", 30))

    async def test_fresh_pending_member_is_not_quarantined_by_maintenance(self):
        self.config.update(verification=True, verification_timeout_minutes=30)
        member = self.member(31)
        self.cog.resolve_member.return_value = member
        self.cog._raid_quarantine = AsyncMock()
        self.cog.store.set_state(1, "pending", 31, {"joined": time.time() - 5})
        await self.cog._security_maintenance()
        self.cog._raid_quarantine.assert_not_awaited()
        self.assertIsNotNone(self.cog.store.get_state(1, "pending", 31))

    async def test_webhook_spam_is_counted_across_channels(self):
        self.cog._automod_violation = AsyncMock()
        for message_id, channel_id in enumerate((20, 21, 22)):
            await self.cog._check_security_message(
                self.message(
                    message_id, f"payload-{message_id}", channel_id, webhook_id=555
                )
            )
        self.cog._automod_violation.assert_awaited_once()
        self.assertEqual(self.cog._automod_violation.await_args.args[1], "message spam")
        self.assertIn((1, 555), self.cog._message_events)

    async def test_uncached_raw_edit_fetches_and_filters_invite(self):
        self.cog._automod_violation = AsyncMock()
        message = self.message(100, "https://discord.gg/uncached")
        channel = message.channel
        channel.fetch_message = AsyncMock(return_value=message)
        self.guild.get_channel_or_thread = Mock(return_value=channel)
        payload = SimpleNamespace(
            cached_message=None,
            guild_id=1,
            channel_id=channel.id,
            message_id=message.id,
            data={"content": message.content},
        )
        await self.cog.on_raw_message_edit(payload)
        channel.fetch_message.assert_awaited_once_with(message.id)
        self.cog._automod_violation.assert_awaited_once()
        self.assertEqual(
            self.cog._automod_violation.await_args.args[1], "Discord invite links"
        )


if __name__ == "__main__":
    unittest.main()
