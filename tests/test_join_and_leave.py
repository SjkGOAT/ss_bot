import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import discord

from cogs.join_and_leave import JoinLeave
from cogs.welcome_settings import WelcomeSettingsStore


class JoinLeaveTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.store = WelcomeSettingsStore(self.directory.name)
        self.channel = Mock(spec=discord.TextChannel)
        self.channel.id = 100
        self.channel.name = "welcome"
        self.channel.permissions_for.return_value = SimpleNamespace(
            view_channel=True,
            send_messages=True,
            embed_links=True,
        )
        self.channel.send = AsyncMock(
            return_value=SimpleNamespace(
                jump_url="https://discord.com/channels/1/100/200"
            )
        )
        self.guild = SimpleNamespace(
            id=1,
            name="Workshop",
            member_count=42,
            icon=None,
            get_channel=lambda channel_id: self.channel if channel_id == 100 else None,
            get_role=lambda role_id: self.role if role_id == 300 else None,
        )
        self.member = SimpleNamespace(
            id=20,
            name="alex",
            display_name="Alex",
            bot=False,
            guild=self.guild,
            display_avatar=SimpleNamespace(url="https://cdn.example.com/avatar.png"),
            send=AsyncMock(),
            add_roles=AsyncMock(),
        )
        self.role = MagicMock(spec=discord.Role)
        self.role.id = 300
        self.role.managed = False
        self.role.is_default.return_value = False
        self.role.permissions = SimpleNamespace(administrator=False)
        self.role.__ge__.return_value = False
        self.guild.me = SimpleNamespace(
            id=30,
            name="SSupport",
            display_name="SSupport",
            guild=self.guild,
            bot=True,
            display_avatar=SimpleNamespace(url="https://cdn.example.com/bot.png"),
            guild_permissions=SimpleNamespace(manage_roles=True),
            top_role=object(),
        )
        self.cog = JoinLeave(SimpleNamespace(welcome_store=self.store))

    def tearDown(self):
        self.directory.cleanup()

    def configure(self, event="welcome", **changes):
        settings = self.store.get(1)
        settings[event].update({"enabled": True, "channel_id": "100", **changes})
        return self.store.save(1, settings, settings["revision"])

    async def test_join_and_leave_render_separate_saved_messages(self):
        self.configure(content="Hello {user_name} in {server}")
        self.configure("leave", content="Bye {display_name}")
        await self.cog.on_member_join(self.member)
        await self.cog.on_member_remove(self.member)
        sent = self.channel.send.call_args_list
        self.assertEqual(sent[0].kwargs["content"], "Hello alex in Workshop")
        self.assertEqual(sent[1].kwargs["content"], "Bye Alex")

    async def test_next_event_observes_settings_written_by_another_store(self):
        self.configure(content="Old message")
        await self.cog.on_member_join(self.member)
        other = WelcomeSettingsStore(self.directory.name)
        settings = other.get(1)
        settings["welcome"]["content"] = "Changed by dashboard"
        other.save(1, settings, settings["revision"])
        await self.cog.on_member_join(self.member)
        self.assertEqual(
            self.channel.send.call_args.kwargs["content"], "Changed by dashboard"
        )

    async def test_disabled_and_bot_events_do_not_send_or_assign_roles(self):
        await self.cog.on_member_join(self.member)
        self.configure(role_ids=["300"], dm_enabled=True)
        self.member.bot = True
        await self.cog.on_member_join(self.member)
        self.channel.send.assert_not_awaited()
        self.member.send.assert_not_awaited()
        self.member.add_roles.assert_not_awaited()

    async def test_dm_and_role_assignment_are_welcome_only(self):
        self.configure(role_ids=["300"], dm_enabled=True)
        self.configure("leave")
        await self.cog.on_member_join(self.member)
        self.member.add_roles.assert_awaited_once()
        self.assertEqual(self.member.add_roles.call_args.args, (self.role,))
        self.member.send.assert_awaited_once()
        await self.cog.on_member_remove(self.member)
        self.member.send.assert_awaited_once()
        self.member.add_roles.assert_awaited_once()

    async def test_invalid_role_does_not_block_channel_or_dm_delivery(self):
        self.configure(role_ids=["999"], dm_enabled=True)
        with self.assertLogs("cogs.join_and_leave", level="ERROR"):
            await self.cog.on_member_join(self.member)
        self.channel.send.assert_awaited_once()
        self.member.send.assert_awaited_once()
        self.member.add_roles.assert_not_awaited()

    async def test_missing_channel_does_not_block_valid_role_assignment_or_dm(self):
        self.configure(channel_id="999", role_ids=["300"], dm_enabled=True)
        with self.assertLogs("cogs.join_and_leave", level="ERROR"):
            await self.cog.on_member_join(self.member)
        self.member.add_roles.assert_awaited_once()
        self.member.send.assert_awaited_once()
        self.channel.send.assert_not_awaited()

    async def test_permission_denial_and_corrupt_settings_are_contained(self):
        self.configure(dm_enabled=True)
        self.channel.permissions_for.return_value.send_messages = False
        with self.assertLogs("cogs.join_and_leave", level="ERROR"):
            await self.cog.on_member_join(self.member)
        self.channel.send.assert_not_awaited()
        self.member.send.assert_awaited_once()
        (self.store.root / "1.json").write_text("not json", encoding="utf-8")
        with self.assertLogs("cogs.join_and_leave", level="ERROR"):
            await self.cog.on_member_remove(self.member)

    async def test_test_send_works_when_disabled_without_assigning_roles_or_dm(self):
        self.configure(enabled=False, dm_enabled=True, role_ids=["999"])
        await self.cog.send_test(self.guild, "welcome")
        self.channel.send.assert_awaited_once()
        self.member.send.assert_not_awaited()
        self.member.add_roles.assert_not_awaited()

    async def test_slash_toggle_can_disable_messages_after_channel_is_deleted(self):
        self.configure(channel_id="999")
        interaction = SimpleNamespace(
            guild=self.guild,
            guild_id=self.guild.id,
            response=SimpleNamespace(defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )
        await JoinLeave.welcome_toggle.callback(self.cog, interaction, False)
        saved = self.store.get(self.guild.id)
        self.assertFalse(saved["welcome"]["enabled"])
        self.assertEqual(saved["welcome"]["channel_id"], "999")
        interaction.followup.send.assert_awaited_once()

    async def test_closed_dms_do_not_interrupt_channel_messages_or_roles(self):
        self.configure(dm_enabled=True, role_ids=["300"])
        self.member.send.side_effect = discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden"),
            "Cannot send messages to this user",
        )
        with self.assertLogs("cogs.join_and_leave", level="INFO") as logs:
            await self.cog.on_member_join(self.member)
        self.channel.send.assert_awaited_once()
        self.member.add_roles.assert_awaited_once()
        self.member.send.assert_awaited_once()
        self.assertIn("Welcome DM unavailable", "\n".join(logs.output))

    async def test_command_permissions_are_enforced_at_runtime(self):
        interaction = SimpleNamespace(
            guild=self.guild,
            user=SimpleNamespace(
                guild_permissions=SimpleNamespace(manage_guild=False),
            ),
        )
        with self.assertRaises(discord.app_commands.CheckFailure):
            await self.cog.interaction_check(interaction)


if __name__ == "__main__":
    unittest.main()
