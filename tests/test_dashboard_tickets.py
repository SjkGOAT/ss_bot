import asyncio
import copy
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord

from cogs.tickets import DEFAULT_PANEL, Ticket
from tests import test_dashboard as fixtures
from tests.test_ticket_transcripts import history_of, message


class TicketDashboardTests(unittest.TestCase):
    def setUp(self):
        fixtures.DashboardTests.setUp(self)
        with patch.dict(
            "os.environ",
            {
                "TICKETS_JSON_DATABASE": ":memory:",
                "TICKET_TRANSCRIPTS_DIR": str(
                    Path(self.directory.name) / "transcripts"
                ),
            },
        ):
            self.tickets = Ticket(self.bot)
        self.addCleanup(self.tickets.ticket_store.close)
        self.addCleanup(self.tickets.transcripts.close)
        previous = self.bot.get_cog
        self.bot.get_cog = lambda name: (
            self.tickets if name == "Ticket" else previous(name)
        )
        self.category = Mock(spec=discord.CategoryChannel)
        self.category.id = 20
        self.channels = {10: self.channel, 11: self.blocked_channel, 20: self.category}
        self.guild.get_channel = self.channels.get
        fixtures.DashboardTests.login(self)

    def payload(self):
        return self.client.get("/api/guilds/1/tickets").json

    def save(self, payload):
        return self.client.put("/api/guilds/1/tickets", json=payload, headers=self.csrf)

    def new_panel(self):
        panel = copy.deepcopy(DEFAULT_PANEL)
        panel.update(serial=None, staff_role_ids=["2"], category_id="20")
        return panel

    def prepare_access_ticket(self, staff_ids=(2,), *, snapshot=True):
        self.roles = {role.id: role for role in self.guild.roles}
        for role_id in (5, 6, 7):
            self.roles[role_id] = fixtures.FakeRole(role_id, f"Support {role_id}", 1)
            self.roles[role_id].mention = f"<@&{role_id}>"
        self.roles[6].permissions.manage_channels = True
        self.guild.roles = list(self.roles.values())
        self.guild.get_role = self.roles.get
        payload = self.payload()
        panel = self.new_panel()
        panel["staff_role_ids"] = [str(role_id) for role_id in staff_ids]
        payload["panels"].append(panel)
        self.assertEqual(self.save(payload).status_code, 200)
        self.access_overwrites = {
            role_id: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True
            )
            for role_id in staff_ids
        }
        self.access_overwrites[2].attach_files = False
        self.access_overwrites[2].add_reactions = True
        self.access_overwrites[5] = discord.PermissionOverwrite(attach_files=True)
        self.access_overwrites[7] = discord.PermissionOverwrite(
            view_channel=True, manage_messages=True
        )
        self.access_overwrites[42] = discord.PermissionOverwrite(
            view_channel=True, manage_channels=True
        )
        self.ticket_channel = Mock(spec=discord.TextChannel)
        self.ticket_channel.id = 100
        self.ticket_channel.overwrites_for.side_effect = lambda role: copy.deepcopy(
            self.access_overwrites.get(role.id, discord.PermissionOverwrite())
        )

        async def apply_permissions(role, *, overwrite, reason):
            self.access_overwrites[role.id] = copy.deepcopy(
                overwrite or discord.PermissionOverwrite()
            )

        self.apply_permissions = apply_permissions
        self.ticket_channel.set_permissions = AsyncMock(side_effect=apply_permissions)
        self.channels[100] = self.ticket_channel
        with self.tickets.ticket_store.document(write=True) as document:
            state = self.tickets._guild_state(document, 1)
            ticket = {
                "panel_serial": 1,
                "status": "open",
                "channel_id": 100,
                "user_id": 50,
            }
            if snapshot:
                ticket["panel_snapshot"] = copy.deepcopy(state["panels"]["1"])
            state["tickets"]["100"] = ticket

    def access_ticket(self):
        with self.tickets.ticket_store.document() as document:
            return copy.deepcopy(
                self.tickets._guild_state(document, 1)["tickets"]["100"]
            )

    def prepare_transcript_ticket(self):
        self.prepare_access_ticket()
        self.ticket_channel.guild = self.guild
        self.ticket_channel.name = "ticket-100"
        self.ticket_channel.permissions_for.return_value = discord.Permissions(
            view_channel=True, read_message_history=True
        )
        self.ticket_channel.history.side_effect = history_of(
            [message(12, "<script>private issue</script>"), message(11)]
        )

    def test_manual_export_list_download_and_delete_are_real_and_authenticated(self):
        self.prepare_transcript_ticket()
        route = "/api/guilds/1/tickets/100/transcript"
        self.assertEqual(self.client.post(route, json={}).status_code, 403)
        response = self.client.post(route, json={}, headers=self.csrf)
        self.assertEqual(response.status_code, 200, response.json)
        archive = response.json["transcript"]
        self.assertEqual(archive["message_count"], 2)
        self.assertEqual(archive["owner_id"], "50")
        self.assertEqual(archive["reason"], "manual")
        self.assertEqual(self.access_ticket()["status"], "open")
        listing = self.client.get("/api/guilds/1/transcripts")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json["transcripts"][0]["id"], archive["id"])
        downloaded = self.client.get(archive["download_url"])
        self.assertEqual(downloaded.status_code, 200)
        self.assertIn("attachment", downloaded.headers["Content-Disposition"])
        self.assertIn(b"&lt;script&gt;private issue&lt;/script&gt;", downloaded.data)
        self.assertNotIn(b"<script>", downloaded.data)
        self.assertEqual(
            self.app.test_client().get(archive["download_url"]).status_code, 401
        )
        delete_path = f"/api/guilds/1/transcripts/{archive['id']}"
        self.assertEqual(self.client.delete(delete_path, json={}).status_code, 403)
        self.assertEqual(
            self.client.delete(delete_path, json={}, headers=self.csrf).status_code, 200
        )
        self.assertEqual(self.client.get(archive["download_url"]).status_code, 404)
        self.assertEqual(
            self.client.get("/api/guilds/1/transcripts").json["transcripts"], []
        )

    def test_transcript_ids_do_not_grant_access_through_another_guild(self):
        self.prepare_transcript_ticket()
        response = self.client.post(
            "/api/guilds/1/tickets/100/transcript", json={}, headers=self.csrf
        )
        archive_id = response.json["transcript"]["id"]
        self.bot.guilds.append(SimpleNamespace(id=2))
        self.assertEqual(
            self.client.get(
                f"/api/guilds/2/transcripts/{archive_id}/download"
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.delete(
                f"/api/guilds/2/transcripts/{archive_id}", json={}, headers=self.csrf
            ).status_code,
            404,
        )
        self.assertEqual(
            len(self.client.get("/api/guilds/1/transcripts").json["transcripts"]), 1
        )
        self.assertEqual(
            self.client.get(
                "/api/guilds/1/transcripts/not-a-valid-id/download"
            ).status_code,
            404,
        )

    def test_transcript_settings_are_validated_and_manual_export_requires_active_ticket(
        self,
    ):
        self.prepare_transcript_ticket()
        for field, value in (
            ("transcript_enabled", "true"),
            ("transcript_retention_days", True),
            ("transcript_retention_days", 0),
            ("transcript_retention_days", 366),
        ):
            payload = self.payload()
            payload["panels"][0][field] = value
            self.assertEqual(self.save(payload).status_code, 400)
        payload = self.payload()
        payload["panels"][0].update(
            transcript_enabled=False, transcript_retention_days=7
        )
        self.assertEqual(self.save(payload).status_code, 200)
        response = self.client.post(
            "/api/guilds/1/tickets/100/transcript", json={}, headers=self.csrf
        )
        self.assertEqual(response.status_code, 200, response.json)
        with self.tickets.ticket_store.document(write=True) as document:
            self.tickets._guild_state(document, 1)["tickets"]["100"]["status"] = (
                "closed"
            )
        self.assertEqual(
            self.client.post(
                "/api/guilds/1/tickets/100/transcript", json={}, headers=self.csrf
            ).status_code,
            400,
        )

    def test_staff_changes_update_open_ticket_permissions_without_touching_manual_flags(
        self,
    ):
        self.prepare_access_ticket()
        preserved = {key: copy.deepcopy(self.access_overwrites[key]) for key in (7, 42)}
        payload = self.payload()
        payload["panels"][0]["staff_role_ids"] = ["5"]
        response = self.save(payload)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["warnings"], [])
        for permission in ("view_channel", "send_messages", "read_message_history"):
            self.assertIsNone(getattr(self.access_overwrites[2], permission))
            self.assertTrue(getattr(self.access_overwrites[5], permission))
        self.assertFalse(self.access_overwrites[2].attach_files)
        self.assertTrue(self.access_overwrites[2].add_reactions)
        self.assertTrue(self.access_overwrites[5].attach_files)
        for role_id, overwrite in preserved.items():
            self.assertEqual(self.access_overwrites[role_id], overwrite)
        ticket = self.access_ticket()
        self.assertEqual(ticket["panel_snapshot"]["staff_role_ids"], [5])
        self.assertFalse(ticket["staff_access_pending"])

    def test_manager_roles_keep_channel_access_after_staff_removal(self):
        self.prepare_access_ticket(staff_ids=(2, 6))
        with self.tickets.ticket_store.document(write=True) as document:
            self.tickets._guild_state(document, 1)["tickets"]["100"]["status"] = (
                "close_requested"
            )
        manager_overwrite = copy.deepcopy(self.access_overwrites[6])
        payload = self.payload()
        payload["panels"][0]["staff_role_ids"] = ["5"]
        self.assertEqual(self.save(payload).status_code, 200)
        self.assertEqual(self.access_overwrites[6], manager_overwrite)
        self.assertNotIn(
            6,
            [
                call.args[0].id
                for call in self.ticket_channel.set_permissions.call_args_list
            ],
        )

    def test_staff_removal_restores_grants_that_existed_before_the_role_became_staff(
        self,
    ):
        self.prepare_access_ticket()
        original = discord.PermissionOverwrite(
            view_channel=True, send_messages=False, attach_files=True
        )
        self.access_overwrites[5] = copy.deepcopy(original)
        payload = self.payload()
        payload["panels"][0]["staff_role_ids"] = ["5"]
        self.assertEqual(self.save(payload).status_code, 200)
        payload = self.payload()
        payload["panels"][0]["staff_role_ids"] = []
        self.assertEqual(self.save(payload).status_code, 200)
        self.assertEqual(self.access_overwrites[5], original)

    def test_failed_permissions_keep_snapshot_and_retry_on_unchanged_save(self):
        self.prepare_access_ticket(snapshot=False)

        async def fail_new_staff(role, **kwargs):
            if role.id == 5:
                raise discord.Forbidden(
                    SimpleNamespace(status=403, reason="Forbidden"),
                    "Missing permissions",
                )
            await self.apply_permissions(role, **kwargs)

        self.ticket_channel.set_permissions.side_effect = fail_new_staff
        payload = self.payload()
        payload["panels"][0]["staff_role_ids"] = ["5"]
        response = self.save(payload)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertTrue(response.json["warnings"])
        ticket = self.access_ticket()
        self.assertEqual(ticket["panel_snapshot"]["staff_role_ids"], [2])
        self.assertTrue(ticket["staff_access_pending"])
        self.assertIn("Missing permissions", ticket["staff_access_error"])
        self.assertTrue(self.payload()["warnings"])
        self.ticket_channel.set_permissions.side_effect = self.apply_permissions
        response = self.save(self.payload())
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["warnings"], [])
        ticket = self.access_ticket()
        self.assertEqual(ticket["panel_snapshot"]["staff_role_ids"], [5])
        self.assertFalse(ticket["staff_access_pending"])
        self.assertNotIn("staff_access_error", ticket)
        removed_calls = [
            call
            for call in self.ticket_channel.set_permissions.call_args_list
            if call.args[0].id == 2
        ]
        self.assertEqual(len(removed_calls), 1)

    def test_post_panel_retries_pending_access_updates(self):
        self.prepare_access_ticket()
        self.ticket_channel.set_permissions.side_effect = discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden"), "Missing permissions"
        )
        payload = self.payload()
        payload["panels"][0]["staff_role_ids"] = ["5"]
        self.assertTrue(self.save(payload).json["warnings"])
        self.ticket_channel.set_permissions.side_effect = self.apply_permissions
        self.channel.send = AsyncMock(
            return_value=SimpleNamespace(
                id=200, jump_url="https://discord.com/channels/1/10/200"
            )
        )
        response = self.client.post(
            "/api/guilds/1/tickets/1/post", json={"channel_id": "10"}, headers=self.csrf
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["warnings"], [])
        self.assertFalse(self.access_ticket()["staff_access_pending"])

    def test_slash_panel_edit_persists_changes_and_syncs_current_ticket_access(self):
        self.prepare_access_ticket()
        interaction = SimpleNamespace(
            guild_id=1,
            guild=self.guild,
            response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )
        asyncio.run_coroutine_threadsafe(
            Ticket.panel_edit.callback(
                self.tickets, interaction, 1, title="Billing", staff_role=self.roles[5]
            ),
            self.bot.loop,
        ).result(timeout=3)
        self.assertEqual(self.tickets._panel(1, 1)["title"], "Billing")
        self.assertEqual(self.tickets._panel(1, 1)["staff_role_ids"], [5])
        self.assertTrue(self.access_overwrites[5].view_channel)
        self.assertIsNone(self.access_overwrites[2].view_channel)

    def test_slash_staff_role_add_and_remove_share_live_access_sync(self):
        self.prepare_access_ticket()
        interaction = SimpleNamespace(
            guild_id=1,
            guild=self.guild,
            response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )
        role_type = SimpleNamespace(value="staff")
        for command in (Ticket.panel_role_add, Ticket.panel_role_remove):
            asyncio.run_coroutine_threadsafe(
                command.callback(
                    self.tickets, interaction, 1, self.roles[5], role_type
                ),
                self.bot.loop,
            ).result(timeout=3)
            if command is Ticket.panel_role_add:
                self.assertTrue(self.access_overwrites[5].view_channel)
                self.assertIn(5, self.tickets._panel(1, 1)["staff_role_ids"])
            else:
                self.assertIsNone(self.access_overwrites[5].view_channel)
                self.assertNotIn(5, self.tickets._panel(1, 1)["staff_role_ids"])

    def test_closed_ticket_access_is_not_rewritten(self):
        self.prepare_access_ticket()
        with self.tickets.ticket_store.document(write=True) as document:
            self.tickets._guild_state(document, 1)["tickets"]["100"]["status"] = (
                "closed"
            )
        payload = self.payload()
        payload["panels"][0]["staff_role_ids"] = ["5"]
        self.assertEqual(self.save(payload).status_code, 200)
        self.ticket_channel.set_permissions.assert_not_awaited()
        self.assertEqual(self.access_ticket()["panel_snapshot"]["staff_role_ids"], [2])

    def test_create_edit_and_remove_panels_preserves_active_ticket_snapshot(self):
        payload = self.payload()
        payload["panels"].append(self.new_panel())
        response = self.save(payload)
        self.assertEqual(response.status_code, 200, response.json)
        panel = response.json["panels"][0]
        self.assertEqual(panel["serial"], "1")
        self.assertEqual(panel["category_id"], "20")
        self.assertEqual(panel["staff_role_ids"], ["2"])
        payload = response.json
        payload["panels"][0]["title"] = "Billing support"
        response = self.save(payload)
        self.assertEqual(response.status_code, 200, response.json)
        with self.tickets.ticket_store.document(write=True) as document:
            state = self.tickets._guild_state(document, 1)
            state["tickets"]["100"] = {"panel_serial": 1, "status": "open"}
        payload = self.payload()
        payload["panels"] = []
        self.assertEqual(self.save(payload).status_code, 200)
        with self.tickets.ticket_store.document() as document:
            ticket = document["tickets"]["guilds"]["1"]["tickets"]["100"]
            self.assertEqual(ticket["status"], "open")
            self.assertEqual(ticket["panel_snapshot"]["title"], "Billing support")

    def test_stale_revisions_cannot_overwrite_and_invalid_batch_is_atomic(self):
        old = self.payload()
        payload = copy.deepcopy(old)
        payload["panels"].append(self.new_panel())
        self.assertEqual(self.save(payload).status_code, 200)
        self.assertEqual(self.save(old).status_code, 409)
        before = self.payload()
        candidate = copy.deepcopy(before)
        candidate["panels"].append(self.new_panel())
        candidate["panels"][0]["color"] = True
        self.assertEqual(self.save(candidate).status_code, 400)
        self.assertEqual(self.payload(), before)

    def test_validation_rejects_foreign_ids_and_invalid_templates(self):
        for field, value in (
            ("category_id", "999"),
            ("staff_role_ids", ["999"]),
            ("staff_role_ids", 123),
            ("open_ping_role_ids", "2"),
            ("channel_name", "ticket-{invalid}"),
            ("max_open_per_user", 0),
            ("allow_close_requests", "yes"),
            ("button_style", "unknown"),
        ):
            with self.subTest(field=field):
                payload = self.payload()
                panel = self.new_panel()
                panel[field] = value
                payload["panels"] = [panel]
                self.assertEqual(self.save(payload).status_code, 400)
                self.assertEqual(self.payload()["panels"], [])

    def test_post_requires_authentication_and_channel_permission(self):
        payload = self.payload()
        payload["panels"].append(self.new_panel())
        self.assertEqual(self.save(payload).status_code, 200)
        path = "/api/guilds/1/tickets/1/post"
        self.assertEqual(
            self.client.post(path, json={"channel_id": "10"}).status_code, 403
        )
        response = self.client.post(path, json={"channel_id": "11"}, headers=self.csrf)
        self.assertEqual(response.status_code, 400)
        self.blocked_channel.send.assert_not_called()
        self.channel.send = AsyncMock(
            return_value=SimpleNamespace(
                id=100, jump_url="https://discord.com/channels/1/10/100"
            )
        )
        response = self.client.post(path, json={"channel_id": "10"}, headers=self.csrf)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["panels"][0]["panel_message_id"], "100")
        self.channel.send.assert_awaited_once()

    def test_parallel_publish_only_creates_one_message(self):
        payload = self.payload()
        payload["panels"].append(self.new_panel())
        self.assertEqual(self.save(payload).status_code, 200)
        message = SimpleNamespace(
            id=100, jump_url="https://discord.com/channels/1/10/100", edit=AsyncMock()
        )

        async def send(**kwargs):
            await asyncio.sleep(0.01)
            return message

        self.channel.send = AsyncMock(side_effect=send)
        self.channel.fetch_message = AsyncMock(return_value=message)

        async def publish():
            return await asyncio.gather(
                *(
                    self.tickets.publish_panel(self.guild, 1, self.channel)
                    for _ in range(2)
                )
            )

        asyncio.run_coroutine_threadsafe(publish(), self.bot.loop).result(timeout=3)
        self.channel.send.assert_awaited_once()
        message.edit.assert_awaited_once()

    def test_deleted_panel_cannot_report_publish_success(self):
        payload = self.payload()
        payload["panels"].append(self.new_panel())
        self.assertEqual(self.save(payload).status_code, 200)
        message = SimpleNamespace(id=100, edit=AsyncMock())

        async def send(**kwargs):
            with self.tickets.ticket_store.document(write=True) as document:
                self.tickets._guild_state(document, 1)["panels"].pop("1")
            return message

        self.channel.send = AsyncMock(side_effect=send)
        response = self.client.post(
            "/api/guilds/1/tickets/1/post", json={"channel_id": "10"}, headers=self.csrf
        )
        self.assertEqual(response.status_code, 400)
        message.edit.assert_awaited_once_with(view=None)

    def test_moving_panel_retires_previous_message(self):
        payload = self.payload()
        panel = self.new_panel()
        payload["panels"].append(panel)
        self.assertEqual(self.save(payload).status_code, 200)
        with self.tickets.ticket_store.document(write=True) as document:
            panel = self.tickets._guild_state(document, 1)["panels"]["1"]
            panel.update(panel_channel_id=11, panel_message_id=90)
        old_message = SimpleNamespace(edit=AsyncMock())
        self.blocked_channel.fetch_message = AsyncMock(return_value=old_message)
        self.channel.send = AsyncMock(
            return_value=SimpleNamespace(
                id=100, jump_url="https://discord.com/channels/1/10/100"
            )
        )
        response = self.client.post(
            "/api/guilds/1/tickets/1/post", json={"channel_id": "10"}, headers=self.csrf
        )
        self.assertEqual(response.status_code, 200, response.json)
        old_message.edit.assert_awaited_once_with(view=None)
        self.assertEqual(response.json["panels"][0]["panel_channel_id"], "10")

    def test_unavailable_module_offline_and_unknown_guild(self):
        self.assertEqual(self.client.get("/api/guilds/2/tickets").status_code, 404)
        self.bot.online = False
        self.assertEqual(self.client.get("/api/guilds/1/tickets").status_code, 503)
        self.bot.online = True
        self.bot.get_cog = lambda name: None
        self.assertEqual(self.client.get("/api/guilds/1/tickets").status_code, 503)


if __name__ == "__main__":
    unittest.main()
