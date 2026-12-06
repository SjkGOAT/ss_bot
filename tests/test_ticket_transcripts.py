import asyncio
import copy
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord

from cogs.ticket_transcripts import TranscriptStore, collect_history, render_message
from cogs.tickets import DEFAULT_PANEL, Ticket


def message(message_id=10, content="Please help with my account"):
    return SimpleNamespace(
        id=message_id,
        content=content,
        author=SimpleNamespace(id=42, display_name="Alex", bot=False),
        created_at=datetime(2026, 1, 2, 12, 30, tzinfo=timezone.utc),
        edited_at=None,
        embeds=[],
        attachments=[],
        stickers=[],
        reference=None,
    )


def history_of(messages):
    def history(*, limit, oldest_first=False):
        async def entries():
            for item in messages[:limit]:
                yield item

        return entries()

    return history


class TranscriptRenderingTests(unittest.IsolatedAsyncioTestCase):
    async def test_message_markup_is_escaped_and_unsafe_attachment_urls_are_inert(self):
        item = message(content='<script>alert("private")</script>')
        item.author.display_name = '<img src=x onerror="alert(1)">'
        item.attachments = [
            SimpleNamespace(
                filename='<svg onload="alert(1)">', url="javascript:alert(1)", size=10
            ),
            SimpleNamespace(
                filename="receipt.txt",
                url="https://cdn.discordapp.com/file?name=a&key=b",
                size=20,
            ),
        ]
        embed = discord.Embed(
            title="<script>embed</script>", description="<iframe src=x>"
        )
        embed.add_field(name="<b>Field</b>", value="<script>value</script>")
        item.embeds = [embed]
        rendered = render_message(item)
        self.assertNotIn("<script", rendered)
        self.assertNotIn("<img", rendered)
        self.assertNotIn('href="javascript:', rendered)
        self.assertIn("&lt;script&gt;", rendered)
        self.assertIn("receipt.txt", rendered)
        self.assertIn("&amp;key=b", rendered)
        self.assertIn("2026-01-02T12:30:00+00:00", rendered)

    async def test_history_is_chronological_and_explicitly_marks_bounded_exports(self):
        channel = SimpleNamespace(
            history=Mock(side_effect=history_of([message(3), message(2), message(1)]))
        )
        with patch("cogs.ticket_transcripts.MESSAGE_LIMIT", 2):
            result = await collect_history(channel)
        self.assertEqual(result["message_count"], 2)
        self.assertTrue(result["truncated"])
        self.assertLess(
            result["html"].index("Message 2"), result["html"].index("Message 3")
        )
        self.assertIn("earlier messages", result["notes"][0])
        channel.history.assert_called_once_with(limit=3, oldest_first=False)

    async def test_size_limit_prevents_unbounded_transcript_content(self):
        channel = SimpleNamespace(history=history_of([message(content="a" * 1000)]))
        with patch("cogs.ticket_transcripts.MAX_CONTENT_BYTES", 50):
            result = await collect_history(channel)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["message_count"], 0)
        self.assertIn("content limit", result["notes"][0])


class TranscriptStoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = TranscriptStore(self.directory.name)
        self.addCleanup(self.store.close)

    def metadata(self):
        now = datetime.now(timezone.utc)
        return {
            "guild_id": "1",
            "guild_name": "Community",
            "channel_id": "100",
            "channel_name": "support",
            "ticket_number": 1,
            "panel_serial": "1",
            "owner_id": "42",
            "exported_by": "90",
            "created_at": now.isoformat(),
            "expires_at": (now + timedelta(days=30)).isoformat(),
            "message_count": 1,
            "truncated": False,
            "reason": "manual",
        }

    def test_persisted_archive_is_private_to_its_guild_and_can_be_deleted(self):
        archive = self.store.save(self.metadata(), "<article>Support</article>", [])
        restarted = TranscriptStore(self.directory.name)
        try:
            metadata, content = restarted.read(1, archive["id"])
            self.assertEqual(metadata["owner_id"], "42")
            self.assertIn(b"Private support conversation archive", content)
            self.assertIn(b"Discord links may expire", content)
            self.assertEqual(restarted.list(2), [])
            with self.assertRaises(FileNotFoundError):
                restarted.read(2, archive["id"])
            self.assertFalse(restarted.delete(2, archive["id"]))
            self.assertTrue(restarted.delete(1, archive["id"]))
            self.assertEqual(restarted.list(1), [])
        finally:
            restarted.close()

    def test_expired_archives_are_deleted_from_disk_and_metadata(self):
        archive = self.store.save(self.metadata(), "Private", [])
        path = self.store._path(1, archive["id"])
        self.assertTrue(path.exists())
        with self.store.index.document(write=True) as document:
            document["guilds"]["1"][archive["id"]]["expires_at"] = (
                "2000-01-01T00:00:00+00:00"
            )
        self.assertEqual(self.store.list(1), [])
        self.assertFalse(path.exists())

    def test_paths_cannot_escape_the_archive_directory(self):
        for guild_id, archive_id in (
            ("../outside", "a" * 32),
            ("1", "../secret"),
            ("1/2", "a" * 32),
        ):
            with (
                self.subTest(guild_id=guild_id, archive_id=archive_id),
                self.assertRaises(ValueError),
            ):
                self.store._path(guild_id, archive_id)

    def test_failed_index_write_removes_the_unregistered_html_archive(self):
        self.store.purge_expired = Mock()
        with patch.object(self.store.index, "_write", side_effect=OSError("Disk full")):
            with self.assertRaises(OSError):
                self.store.save(self.metadata(), "Private", [])
        self.assertEqual(list(Path(self.directory.name).rglob("*.html")), [])


class TicketCloseTranscriptTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        with patch.dict(
            "os.environ",
            {
                "TICKETS_JSON_DATABASE": str(Path(self.directory.name) / "bot.json"),
                "TICKET_TRANSCRIPTS_DIR": str(
                    Path(self.directory.name) / "transcripts"
                ),
            },
        ):
            self.cog = Ticket(SimpleNamespace())
        self.addAsyncCleanup(self.cog.cog_unload)
        self.guild = SimpleNamespace(id=1, name="Community", me=SimpleNamespace(id=90))
        self.channel = Mock(spec=discord.TextChannel)
        self.channel.id, self.channel.name, self.channel.guild = (
            100,
            "ticket-7",
            self.guild,
        )
        self.channel.permissions_for.return_value = discord.Permissions(
            view_channel=True, read_message_history=True
        )
        self.messages = [message(12, "Issue resolved"), message(11, "Please help")]
        self.channel.history.side_effect = history_of(self.messages)
        self.channel.delete = AsyncMock()
        self.guild.get_channel = lambda channel_id: (
            self.channel if channel_id == 100 else None
        )
        self.interaction = SimpleNamespace(
            guild=self.guild,
            channel=self.channel,
            user=SimpleNamespace(
                id=90, guild_permissions=discord.Permissions(administrator=True)
            ),
            response=SimpleNamespace(
                is_done=Mock(return_value=False),
                defer=AsyncMock(),
                send_message=AsyncMock(),
            ),
            followup=SimpleNamespace(send=AsyncMock()),
        )
        with self.cog.ticket_store.document(write=True) as document:
            state = self.cog._guild_state(document, 1)
            state["panels"]["1"] = copy.deepcopy(DEFAULT_PANEL)
            state["tickets"]["100"] = {
                "channel_id": 100,
                "panel_serial": 1,
                "ticket_number": 7,
                "user_id": 42,
                "status": "open",
                "panel_snapshot": copy.deepcopy(DEFAULT_PANEL),
            }

    def ticket(self):
        return self.cog.get_ticket_info(self.channel)

    async def test_close_saves_readable_archive_before_deleting_the_channel(self):
        async def delete(**kwargs):
            archives = self.cog.transcripts.list(1)
            self.assertEqual(len(archives), 1)
            metadata, content = self.cog.transcripts.read(1, archives[0]["id"])
            self.assertEqual(metadata["reason"], "close")
            self.assertEqual(metadata["message_count"], 2)
            self.assertIn(b"Issue resolved", content)
            self.assertIn(b"Please help", content)

        self.channel.delete.side_effect = delete
        await self.cog.close_from_interaction(self.interaction, 100)
        self.channel.delete.assert_awaited_once()
        self.assertEqual(self.ticket()["status"], "closed")
        self.assertIsNotNone(self.ticket()["last_transcript_id"])

    async def test_missing_history_permission_cancels_close_without_deleting_messages(
        self,
    ):
        self.channel.permissions_for.return_value.read_message_history = False
        await self.cog.close_from_interaction(self.interaction, 100)
        self.channel.delete.assert_not_awaited()
        self.assertEqual(self.ticket()["status"], "open")
        self.assertIn(
            "Read Message History", self.interaction.followup.send.call_args.args[0]
        )

    async def test_partial_transcript_is_retained_and_close_is_cancelled(self):
        with patch("cogs.ticket_transcripts.MESSAGE_LIMIT", 1):
            await self.cog.close_from_interaction(self.interaction, 100)
        self.channel.delete.assert_not_awaited()
        self.assertEqual(self.ticket()["status"], "open")
        archives = self.cog.transcripts.list(1)
        self.assertEqual(len(archives), 1)
        self.assertTrue(archives[0]["truncated"])

    async def test_archive_survives_failed_channel_deletion(self):
        self.channel.delete.side_effect = discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden"), "Missing permissions"
        )
        await self.cog.close_from_interaction(self.interaction, 100)
        self.assertEqual(self.ticket()["status"], "open")
        self.assertEqual(len(self.cog.transcripts.list(1)), 1)

    async def test_storage_failure_restores_close_request_and_never_deletes_channel(
        self,
    ):
        with self.cog.ticket_store.document(write=True) as document:
            self.cog._guild_state(document, 1)["tickets"]["100"]["status"] = (
                "close_requested"
            )
        with patch.object(
            self.cog.transcripts, "save", side_effect=OSError("Disk full")
        ):
            await self.cog.close_from_interaction(self.interaction, 100)
        self.assertEqual(self.ticket()["status"], "close_requested")
        self.channel.delete.assert_not_awaited()

    async def test_cancellation_restores_open_state_and_keeps_already_saved_archive(
        self,
    ):
        original = self.cog.export_ticket

        async def cancelled(*args, **kwargs):
            await original(*args, **kwargs)
            raise asyncio.CancelledError()

        with patch.object(self.cog, "export_ticket", side_effect=cancelled):
            with self.assertRaises(asyncio.CancelledError):
                await self.cog.close_from_interaction(self.interaction, 100)
        self.assertEqual(self.ticket()["status"], "open")
        self.channel.delete.assert_not_awaited()
        self.assertEqual(len(self.cog.transcripts.list(1)), 1)

    async def test_export_timeout_cancels_close_and_can_be_retried(self):
        with patch.object(
            self.cog, "export_ticket", side_effect=asyncio.TimeoutError()
        ):
            await self.cog.close_from_interaction(self.interaction, 100)
        self.channel.delete.assert_not_awaited()
        self.assertEqual(self.ticket()["status"], "open")
        self.assertIn("timed out", self.interaction.followup.send.call_args.args[0])
        await self.cog.close_from_interaction(self.interaction, 100)
        self.channel.delete.assert_awaited_once()
        self.assertEqual(self.ticket()["status"], "closed")

    async def test_disabling_automatic_transcripts_allows_an_explicit_unarchived_close(
        self,
    ):
        with self.cog.ticket_store.document(write=True) as document:
            self.cog._guild_state(document, 1)["panels"]["1"]["transcript_enabled"] = (
                False
            )
        await self.cog.close_from_interaction(self.interaction, 100)
        self.channel.history.assert_not_called()
        self.channel.delete.assert_awaited_once()
        self.assertEqual(self.cog.transcripts.list(1), [])

    async def test_new_messages_during_export_cancel_close_and_keep_snapshot(self):
        calls = 0

        def history(**kwargs):
            nonlocal calls
            calls += 1
            return history_of([message(13)] if calls > 1 else self.messages)(**kwargs)

        self.channel.history.side_effect = history
        await self.cog.close_from_interaction(self.interaction, 100)
        self.channel.delete.assert_not_awaited()
        self.assertEqual(self.ticket()["status"], "open")
        self.assertEqual(len(self.cog.transcripts.list(1)), 1)

    async def test_removed_panel_retains_its_latest_transcript_policy(self):
        with self.cog.ticket_store.document(write=True) as document:
            state = self.cog._guild_state(document, 1)
            panel = state["panels"].pop("1")
            panel["transcript_enabled"] = False
            self.cog.retire_panel_snapshots(state, 1, panel)
        await self.cog.close_from_interaction(self.interaction, 100)
        self.channel.history.assert_not_called()
        self.channel.delete.assert_awaited_once()
        self.assertEqual(self.cog.transcripts.list(1), [])

    async def test_new_tickets_include_an_automatic_transcript_notice_and_retention(
        self,
    ):
        self.channel.send = AsyncMock(return_value=SimpleNamespace(id=200))
        self.channel.mention = "<#100>"
        self.cog.create_ticket_channel = AsyncMock(return_value=self.channel)
        await self.cog.open_ticket(self.interaction, 1, 1)
        embed = self.channel.send.call_args.kwargs["embed"]
        notice = next(
            field for field in embed.fields if field.name == "Transcript notice"
        )
        self.assertIn("30 days", notice.value)
        self.assertIn("Server administrators", notice.value)
        self.assertIn("Attachments are saved as links", notice.value)
