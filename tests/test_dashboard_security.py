import asyncio
import copy
import time
import unittest
from functools import wraps
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
from flask import Flask, jsonify, request
from werkzeug.exceptions import Forbidden, NotFound, Unauthorized

from cogs.security import DEFAULTS, Security, SecurityStore
from cogs.welcome_settings import SettingsConflict
from dashboard.security import (
    register_security_routes,
    security_json,
    validate_security_settings,
)


class Role:
    def __init__(self, guild, role_id, position):
        self.guild = guild
        self.id = role_id
        self.position = position
        self.permissions = discord.Permissions.none()
        self.managed = False

    def is_default(self):
        return self.id == self.guild.id

    def __lt__(self, other):
        return self.position < other.position


class SecurityValidationTests(unittest.TestCase):
    def payload(self):
        return security_json(DEFAULTS)

    def test_all_default_settings_round_trip(self):
        self.assertEqual(validate_security_settings(self.payload()), DEFAULTS)

    def test_rejects_unknown_missing_and_wrong_types(self):
        for key, value in (
            ("nuke_limit", True),
            ("antinuke", "true"),
            ("spam_window", 1),
            ("nuke_action", "delete"),
            ("trusted_users", [123]),
            ("log_channel", "18446744073709551616"),
            ("blocked_words", [None]),
        ):
            payload = self.payload()
            payload[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_security_settings(payload)
        for payload in ({}, {**self.payload(), "mystery": True}):
            with self.assertRaises(ValueError):
                validate_security_settings(payload)

    def test_normalizes_filters_and_preserves_large_discord_ids(self):
        payload = self.payload()
        payload["trusted_users"] = ["1234567890123456789", "1234567890123456789"]
        payload["blocked_words"] = [" EXAMPLE ", "example"]
        payload["blocked_extensions"] = ["EXE", ".exe", "ZIP"]
        result = validate_security_settings(payload)
        self.assertEqual(result["trusted_users"], [1234567890123456789])
        self.assertEqual(result["blocked_words"], ["example"])
        self.assertEqual(result["blocked_extensions"], [".exe", ".zip"])
        self.assertEqual(
            security_json(result)["trusted_users"], ["1234567890123456789"]
        )


class SecurityRouteTests(unittest.TestCase):
    def setUp(self):
        self.cog = Security.__new__(Security)
        self.cog.store = SecurityStore(":memory:")
        self.addCleanup(self.cog.store.close)
        self.cog._settings = {}
        self.cog._recent_joins = {}
        self.guild = SimpleNamespace(id=1, name="Community", channels=[])
        self.guild.me = SimpleNamespace(guild_permissions=discord.Permissions.all())
        self.guild.me.top_role = Role(self.guild, 90, 10)
        self.guild.default_role = Role(self.guild, 1, 0)
        self.roles = {1: self.guild.default_role}
        for role_id in (2, 3, 4, 1234567890123456789):
            self.roles[role_id] = Role(self.guild, role_id, 1)
        self.guild.get_role = self.roles.get
        self.channels = {}
        for channel_id in (10, 11):
            channel = Mock(spec=discord.TextChannel)
            channel.id = channel_id
            channel.name = f"channel-{channel_id}"
            channel.guild = self.guild
            channel.permissions_for.return_value = discord.Permissions.all()
            channel.set_permissions = AsyncMock()
            channel.overwrites_for.return_value = discord.PermissionOverwrite()
            self.channels[channel_id] = channel
        self.guild.get_channel = self.channels.get
        self.guild.channels = list(self.channels.values())
        self.cog.refresh_pending_members = AsyncMock(return_value=[])
        self.cog.apply_role_restrictions = AsyncMock()
        self.cog.setup_protection = AsyncMock(return_value=[])
        self.cog.configure_verification = AsyncMock(return_value=[])
        self.app = Flask(__name__)
        self.app.config["TESTING"] = True
        self.bot = SimpleNamespace(
            get_cog=lambda name: self.cog if name == "Security" else None
        )
        self.app.extensions["discord_bot"] = self.bot

        def guild_for(guild_id):
            if guild_id != "1":
                raise NotFound()
            return self.guild

        def require_auth(function):
            @wraps(function)
            def wrapped(*args, **kwargs):
                if request.headers.get("Authorization") != "operator":
                    raise Unauthorized()
                if (
                    request.method != "GET"
                    and request.headers.get("X-CSRF-Token") != "csrf"
                ):
                    raise Forbidden()
                return function(*args, **kwargs)

            return wrapped

        @self.app.errorhandler(ValueError)
        def bad_request(error):
            return jsonify(error=str(error)), 400

        @self.app.errorhandler(SettingsConflict)
        def conflict(error):
            return jsonify(error=str(error)), 409

        register_security_routes(
            self.app,
            on_bot=lambda operation, **kwargs: asyncio.run(operation()),
            guild_for=guild_for,
            require_auth=require_auth,
            json_body=lambda: request.get_json(),
        )
        self.client = self.app.test_client()
        self.headers = {"Authorization": "operator", "X-CSRF-Token": "csrf"}

    def snapshot(self):
        response = self.client.get("/api/guilds/1/security", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        return response.json

    def save(self, payload):
        return self.client.put(
            "/api/guilds/1/security", json=payload, headers=self.headers
        )

    def valid_protection(self):
        payload = self.snapshot()
        payload["settings"].update(
            {
                "enabled": True,
                "quarantine_role": "2",
                "unverified_role": "3",
                "verified_role": "4",
                "log_channel": "10",
            }
        )
        return payload

    def test_requires_authentication_and_csrf(self):
        self.assertEqual(self.client.get("/api/guilds/1/security").status_code, 401)
        self.assertEqual(
            self.client.put(
                "/api/guilds/1/security", json={}, headers={"Authorization": "operator"}
            ).status_code,
            403,
        )

    def test_saves_runtime_and_persistent_settings_and_detects_conflicts(self):
        payload = self.snapshot()
        payload["settings"]["nuke_limit"] = 5
        payload["settings"]["trusted_users"] = ["1234567890123456789"]
        response = self.save(payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json["settings"]["trusted_users"], ["1234567890123456789"]
        )
        self.assertEqual(self.cog.settings(1)["nuke_limit"], 5)
        self.cog._settings.clear()
        self.assertEqual(self.cog.settings(1)["nuke_limit"], 5)
        self.assertEqual(self.save(payload).status_code, 409)

    def test_enabling_requires_setup_and_applies_role_restrictions(self):
        payload = self.snapshot()
        payload["settings"]["enabled"] = True
        self.assertEqual(self.save(payload).status_code, 400)
        response = self.save(self.valid_protection())
        self.assertEqual(response.status_code, 200, response.json)
        self.cog.apply_role_restrictions.assert_awaited_once()

    def test_rejects_wrong_guild_roles_channels_and_unsafe_bypasses(self):
        for key, value in (
            ("log_channel", "404"),
            ("quarantine_role", "404"),
            ("trusted_roles", ["1"]),
            ("exempt_channels", ["404"]),
            ("unverified_role", "2"),
            ("verification_channel", "10"),
        ):
            with self.subTest(key=key):
                payload = self.valid_protection()
                payload["settings"][key] = value
                self.assertEqual(self.save(payload).status_code, 400)
        self.roles[2].permissions.administrator = True
        self.assertEqual(self.save(self.valid_protection()).status_code, 400)

    def test_verification_needs_channel_and_refreshes_pending_gates(self):
        payload = self.valid_protection()
        payload["settings"]["verification"] = True
        self.assertEqual(self.save(payload).status_code, 400)
        payload["settings"]["verification_channel"] = "11"
        self.assertEqual(self.save(payload).status_code, 200)
        self.cog.refresh_pending_members.assert_awaited_once()
        payload = self.snapshot()
        payload["settings"]["verification"] = False
        self.assertEqual(self.save(payload).status_code, 200)
        self.assertEqual(self.cog.refresh_pending_members.await_count, 2)

    def test_unchanged_disabled_verification_retries_pending_cleanup_and_reports_warning(
        self,
    ):
        self.assertEqual(self.save(self.valid_protection()).status_code, 200)
        self.cog.store.set_state(1, "pending", 500, {"joined": time.time()})
        warning = "Pending access restoration failed and will retry automatically."
        self.cog.refresh_pending_members.return_value = [warning]
        response = self.save(self.snapshot())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["warnings"], [warning])
        self.assertIn("need attention", response.json["message"])
        self.cog.refresh_pending_members.return_value = []
        response = self.save(response.json)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["warnings"], [])
        self.assertEqual(self.cog.refresh_pending_members.await_count, 2)

    def test_cannot_change_roles_with_existing_recovery_records(self):
        self.assertEqual(self.save(self.valid_protection()).status_code, 200)
        self.cog.store.set_state(1, "quarantine", 500, {"roles": []})
        payload = self.snapshot()
        payload["settings"]["quarantine_role"] = "1234567890123456789"
        self.assertEqual(self.save(payload).status_code, 400)
        payload = self.snapshot()
        payload["settings"]["trusted_users"] = ["500"]
        self.assertEqual(self.save(payload).status_code, 400)

    def test_can_disable_protection_after_configured_role_and_channel_are_deleted(self):
        self.assertEqual(self.save(self.valid_protection()).status_code, 200)
        self.roles.pop(2)
        self.channels.pop(10)
        payload = self.snapshot()
        payload["settings"]["enabled"] = False
        self.assertEqual(self.save(payload).status_code, 200)
        self.assertFalse(self.cog.settings(1)["enabled"])

    def test_raid_hold_state_and_disabling_antiraid_clear_hold(self):
        route = "/api/guilds/1/security/raid"
        self.assertEqual(
            self.client.post(
                route, json={"active": True}, headers=self.headers
            ).status_code,
            400,
        )
        self.assertEqual(self.save(self.valid_protection()).status_code, 200)
        response = self.client.post(route, json={"active": True}, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json["status"]["raid_active"])
        payload = self.snapshot()
        payload["settings"]["antiraid"] = False
        self.assertEqual(self.save(payload).status_code, 200)
        self.assertFalse(self.snapshot()["status"]["raid_active"])

    def test_setup_panel_validation_and_missing_module(self):
        response = self.client.post(
            "/api/guilds/1/security/setup",
            json={"log_channel_id": "10"},
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 200)
        self.cog.setup_protection.assert_awaited_once_with(
            self.guild, self.channels[10], None
        )
        route = "/api/guilds/1/security/panel"
        self.assertEqual(
            self.client.post(
                route, json={"channel_id": "11"}, headers=self.headers
            ).status_code,
            200,
        )
        self.cog.configure_verification.assert_awaited_once_with(
            self.guild, self.channels[11]
        )
        self.assertEqual(
            self.client.post(route, json={}, headers=self.headers).status_code, 400
        )
        self.bot.get_cog = lambda name: None
        self.assertEqual(
            self.client.get("/api/guilds/1/security", headers=self.headers).status_code,
            503,
        )

    def test_status_reports_readiness_roles_permissions_channels_and_retries(self):
        status = self.snapshot()["status"]
        self.assertFalse(status["setup_ready"])
        self.assertEqual(len(status["role_checks"]), 3)
        self.assertTrue(all(item["granted"] for item in status["permission_checks"]))
        self.assertEqual(self.save(self.valid_protection()).status_code, 200)
        self.cog.store.set_state(1, "config", "pending_refresh", ["500"])
        self.cog.store.set_state(1, "config", "quarantine_refresh", ["501"])
        self.cog.store.set_state(1, "quarantine", 501, {"at": 100, "roles": []})
        status = self.snapshot()["status"]
        self.assertTrue(status["setup_ready"])
        self.assertFalse(status["verification_ready"])
        self.assertEqual(status["retry_count"], 2)
        self.assertEqual(status["members"], {"quarantine": 1, "pending": 0})
        self.member_permissions = self.guild.me.guild_permissions
        self.member_permissions.manage_roles = False
        status = self.snapshot()["status"]
        self.assertFalse(status["setup_ready"])
        self.assertIn("Missing manage roles permission.", status["problems"])

    def test_recovery_members_are_paginated_and_do_not_expose_permission_snapshots(
        self,
    ):
        for member_id in range(500, 527):
            self.cog.store.set_state(
                1,
                "quarantine",
                member_id,
                {
                    "reason": "Incident review",
                    "at": member_id,
                    "roles": [2, 3],
                    "pending": {"joined": 1},
                },
            )
        self.guild.get_member = lambda member_id: (
            SimpleNamespace(display_name="Member name") if member_id == 526 else None
        )
        path = "/api/guilds/1/security/members"
        response = self.client.get(path, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["total"], 27)
        self.assertTrue(response.json["has_more"])
        self.assertEqual(len(response.json["members"]), 25)
        first = response.json["members"][0]
        self.assertEqual(first["id"], "526")
        self.assertEqual(first["display_name"], "Member name")
        self.assertTrue(first["present"])
        self.assertNotIn("roles", first)
        self.assertNotIn("pending", first)
        response = self.client.get(
            path + "?kind=quarantine&page=2", headers=self.headers
        )
        self.assertEqual(len(response.json["members"]), 2)
        self.assertFalse(response.json["has_more"])
        for suffix in ("?kind=other", "?page=0", "?page=1.5"):
            self.assertEqual(
                self.client.get(path + suffix, headers=self.headers).status_code, 400
            )
        self.assertEqual(self.client.get(path).status_code, 401)

    def test_quarantine_release_reports_partial_recovery_and_retains_failed_cases(self):
        self.cog.store.set_state(1, "quarantine", 500, {"roles": [], "at": 1})
        member = SimpleNamespace(id=500, guild=self.guild)
        self.cog.resolve_member = AsyncMock(return_value=member)
        self.cog.release_member = AsyncMock(
            return_value="Release incomplete. Recovery records were retained."
        )
        path = "/api/guilds/1/security/members/500/release"
        response = self.client.post(path, json={}, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json["warnings"])
        self.assertIsNotNone(self.cog.store.get_state(1, "quarantine", 500))

        async def release(member):
            self.cog.store.delete_state(1, "quarantine", member.id)
            return "Quarantine released."

        self.cog.release_member.side_effect = release
        response = self.client.post(path, json={}, headers=self.headers)
        self.assertEqual(response.json["warnings"], [])
        self.assertEqual(response.json["status"]["quarantined"], 0)
        self.assertEqual(
            self.client.post(path, json={}, headers=self.headers).status_code, 404
        )

    def test_manual_verification_requires_pending_record_and_quarantine_review(self):
        path = "/api/guilds/1/security/members/500/verify"
        self.cog.resolve_member = AsyncMock(
            return_value=SimpleNamespace(id=500, guild=self.guild)
        )
        self.cog.release_pending = AsyncMock(return_value=False)
        self.assertEqual(
            self.client.post(path, json={}, headers=self.headers).status_code, 404
        )
        self.cog.store.set_state(1, "pending", 500, {"joined": 1})
        self.cog.store.set_state(1, "quarantine", 500, {"roles": []})
        self.assertEqual(
            self.client.post(path, json={}, headers=self.headers).status_code, 400
        )
        self.cog.release_pending.assert_not_awaited()
        self.cog.store.delete_state(1, "quarantine", 500)
        response = self.client.post(path, json={}, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json["warnings"])
        self.assertEqual(self.client.post(path, json={}).status_code, 401)
        self.assertEqual(
            self.client.post(
                path, json={}, headers={"Authorization": "operator"}
            ).status_code,
            403,
        )

    def test_repair_requires_csrf_and_uses_existing_configuration(self):
        self.cog.repair_protection = AsyncMock(return_value=[])
        before = self.snapshot()["settings"]
        path = "/api/guilds/1/security/repair"
        self.assertEqual(self.client.post(path, json={}).status_code, 401)
        response = self.client.post(path, json={}, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["settings"], before)
        self.assertEqual(response.json["warnings"], [])
        self.cog.repair_protection.assert_awaited_once_with(self.guild)


class SecurityServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.cog = Security.__new__(Security)
        self.cog.store = SecurityStore(":memory:")
        self.addCleanup(self.cog.store.close)
        self.cog._settings = {}
        self.cog._init_automod()
        self.guild = SimpleNamespace(id=1, name="Community")
        self.cog.bot = SimpleNamespace(guilds=[self.guild])
        self.guild.me = Mock(spec=discord.Member)
        self.guild.me.guild_permissions = discord.Permissions.all()
        self.guild.me.top_role = Role(self.guild, 90, 10)
        self.guild.default_role = Role(self.guild, 1, 0)
        roles = {role_id: Role(self.guild, role_id, 1) for role_id in (2, 3, 4)}
        self.roles = roles
        self.guild.get_role = roles.get
        self.channels = {}
        for channel_id in (10, 11, 12):
            channel = Mock(spec=discord.TextChannel)
            channel.id = channel_id
            channel.name = f"channel-{channel_id}"
            channel.guild = self.guild
            channel.permissions_for.return_value = discord.Permissions.all()
            self.channels[channel_id] = channel
        self.guild.get_channel = self.channels.get
        self.guild.channels = list(self.channels.values())
        self.cog.settings(1).update(
            enabled=True,
            quarantine_role=2,
            unverified_role=3,
            verified_role=4,
            verification=True,
            verification_channel=11,
            log_channel=10,
        )
        self.cog.save_settings(1)
        self.cog.apply_role_restrictions = AsyncMock()
        self.cog._send_verification_panel = AsyncMock()
        self.cog.resolve_member = AsyncMock(
            side_effect=lambda guild, member_id: SimpleNamespace(id=member_id)
        )
        self.cog.mark_pending = AsyncMock(return_value=True)
        self.cog.release_pending = AsyncMock(return_value=True)

    def pending(self, *member_ids):
        for member_id in member_ids:
            self.cog.store.set_state(1, "pending", member_id, {"joined": time.time()})

    async def test_setup_channel_move_refreshes_existing_pending_members(self):
        self.pending(500)
        warnings = await self.cog.setup_protection(
            self.guild, self.channels[10], self.channels[12]
        )
        self.assertEqual(warnings, [])
        self.assertEqual(self.cog.settings(1)["verification_channel"], 12)
        self.cog.mark_pending.assert_awaited_once()
        self.assertTrue(self.cog.mark_pending.call_args.kwargs["existing_only"])
        self.cog._send_verification_panel.assert_awaited_once_with(self.channels[12])

    async def test_verification_change_does_not_overwrite_concurrent_slash_update(self):
        async def concurrent_update(guild, candidate):
            self.cog.settings(1)["nuke_limit"] = 7
            self.cog.save_settings(1)

        self.cog.apply_role_restrictions.side_effect = concurrent_update
        with self.assertRaisesRegex(ValueError, "settings changed"):
            await self.cog.configure_verification(self.guild, self.channels[12])
        self.assertEqual(self.cog.settings(1)["nuke_limit"], 7)
        self.assertEqual(self.cog.settings(1)["verification_channel"], 11)
        self.cog._send_verification_panel.assert_not_awaited()

    async def test_setup_does_not_reenable_after_concurrent_configuration_change(self):
        self.cog.settings(1)["enabled"] = False

        async def concurrent_update(guild, candidate):
            self.cog._settings[1] = {
                **copy.deepcopy(self.cog.settings(1)),
                "nuke_limit": 8,
            }

        self.cog.apply_role_restrictions.side_effect = concurrent_update
        with self.assertRaisesRegex(ValueError, "settings changed"):
            await self.cog.setup_protection(
                self.guild, self.channels[10], self.channels[12]
            )
        self.assertEqual(self.cog.settings(1)["nuke_limit"], 8)
        self.assertFalse(self.cog.settings(1)["enabled"])
        self.assertEqual(self.cog.settings(1)["verification_channel"], 11)

    async def test_pending_refresh_continues_after_http_failure_and_false_result(self):
        self.pending(500, 501, 502)
        self.cog.settings(1)["verification"] = False
        denied = discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden"), "Missing permissions"
        )
        self.cog.release_pending.side_effect = [denied, False, True]
        with self.assertLogs("cogs.security", level="ERROR"):
            warnings = await self.cog.refresh_pending_members(self.guild)
        self.assertEqual(self.cog.release_pending.await_count, 3)
        self.assertIn("2 pending member", warnings[0])
        self.assertEqual(
            self.cog.store.get_state(1, "config", "pending_refresh"), ["500", "501"]
        )
        self.cog.release_pending.side_effect = None
        self.cog.release_pending.return_value = True
        self.assertEqual(await self.cog.refresh_pending_members(self.guild), [])
        self.assertIsNone(self.cog.store.get_state(1, "config", "pending_refresh"))

    async def test_maintenance_retries_verification_release_without_another_setting_change(
        self,
    ):
        self.pending(500)
        self.cog.settings(1)["verification"] = False
        self.cog.release_pending.return_value = False
        self.assertTrue(await self.cog.refresh_pending_members(self.guild))
        self.cog.release_pending.return_value = True
        await self.cog._security_maintenance()
        self.assertEqual(self.cog.release_pending.await_count, 2)
        self.assertIsNone(self.cog.store.get_state(1, "config", "pending_refresh"))

    async def test_panel_delivery_failure_is_reported_after_settings_are_saved(self):
        self.cog._send_verification_panel.side_effect = discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden"), "Missing permissions"
        )
        warnings = await self.cog.configure_verification(self.guild, self.channels[12])
        self.assertTrue(self.cog.settings(1)["verification"])
        self.assertEqual(self.cog.settings(1)["verification_channel"], 12)
        self.assertIn("could not be posted", warnings[0])
        self.assertEqual(
            self.cog.store.get_state(1, "config", "settings")["verification_channel"],
            12,
        )

    async def test_setup_recreates_deleted_verification_channel_without_a_discord_command(
        self,
    ):
        self.cog.settings(1)["verification_channel"] = 999
        replacement = Mock(spec=discord.TextChannel)
        replacement.id = 13
        replacement.guild = self.guild
        replacement.name = "verification"
        replacement.permissions_for.return_value = discord.Permissions.all()
        self.guild.create_text_channel = AsyncMock(return_value=replacement)
        warnings = await self.cog.setup_protection(self.guild)
        self.assertEqual(warnings, [])
        self.assertEqual(self.cog.settings(1)["verification_channel"], 13)
        self.assertEqual(
            self.guild.create_text_channel.call_args.args[0], "verification"
        )
        self.cog._send_verification_panel.assert_awaited_once_with(replacement)

    async def test_first_setup_creates_all_roles_and_log_channel_and_enables_protection(
        self,
    ):
        self.cog._settings[1] = copy.deepcopy(DEFAULTS)
        self.roles.clear()

        async def create_role(**kwargs):
            role_id = 5 + len(self.roles)
            role = Role(self.guild, role_id, 1)
            self.roles[role_id] = role
            return role

        self.guild.create_role = AsyncMock(side_effect=create_role)
        log = Mock(spec=discord.TextChannel)
        log.id = 14
        log.guild = self.guild
        self.guild.create_text_channel = AsyncMock(return_value=log)
        self.assertEqual(await self.cog.setup_protection(self.guild), [])
        self.assertEqual(self.guild.create_role.await_count, 3)
        self.assertEqual(
            self.guild.create_text_channel.call_args.args[0], "security-logs"
        )
        saved = self.cog.store.get_state(1, "config", "settings")
        self.assertTrue(saved["enabled"])
        self.assertEqual(
            [
                saved[key]
                for key in ("quarantine_role", "unverified_role", "verified_role")
            ],
            [5, 6, 7],
        )
        self.assertEqual(saved["log_channel"], 14)
        self.cog.apply_role_restrictions.assert_awaited_once()

    async def test_repair_preserves_enabled_flags_and_retries_quarantined_members(self):
        self.cog.settings(1).update(enabled=False, verification=False)
        self.cog.store.set_state(1, "quarantine", 500, {"roles": [], "at": 1})
        self.cog.quarantine_member = AsyncMock(return_value="Quarantined.")
        warnings = await self.cog.repair_protection(self.guild)
        self.assertEqual(warnings, [])
        self.assertFalse(self.cog.settings(1)["enabled"])
        self.assertFalse(self.cog.settings(1)["verification"])
        self.cog.quarantine_member.assert_awaited_once()
        self.assertTrue(self.cog.quarantine_member.call_args.kwargs["existing_only"])

    async def test_quarantine_repair_queue_finishes_instead_of_readding_successful_members(
        self,
    ):
        for member_id in range(500, 530):
            self.cog.store.set_state(1, "quarantine", member_id, {"roles": []})
        self.cog.quarantine_member = AsyncMock(return_value="Quarantined.")
        self.assertTrue(
            await self.cog.refresh_quarantined_members(self.guild, limit=25)
        )
        self.assertEqual(
            len(self.cog.store.get_state(1, "config", "quarantine_refresh")), 5
        )
        self.assertEqual(
            await self.cog.refresh_quarantined_members(
                self.guild, limit=25, retry_only=True
            ),
            [],
        )
        self.assertIsNone(self.cog.store.get_state(1, "config", "quarantine_refresh"))
        self.assertEqual(self.cog.quarantine_member.await_count, 30)

    async def test_pending_refresh_queue_finishes_after_all_members_are_repaired(self):
        self.pending(*range(500, 530))
        await self.cog.refresh_pending_members(self.guild, limit=25)
        self.assertEqual(
            len(self.cog.store.get_state(1, "config", "pending_refresh")), 5
        )
        self.assertEqual(
            await self.cog.refresh_pending_members(
                self.guild, limit=25, retry_only=True
            ),
            [],
        )
        self.assertIsNone(self.cog.store.get_state(1, "config", "pending_refresh"))
        self.assertEqual(self.cog.mark_pending.await_count, 30)


if __name__ == "__main__":
    unittest.main()
