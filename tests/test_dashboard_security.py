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

    def test_core_settings_need_no_verification_resources_or_optional_readiness(self):
        payload = self.valid_protection()
        payload["settings"].update(
            unverified_role=None, verified_role=None, verification_channel=None
        )
        response = self.save(payload)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertTrue(response.json["status"]["setup_ready"])
        self.assertFalse(response.json["status"]["verification_ready"])
        optional = [
            item
            for item in response.json["status"]["role_checks"]
            if item["setting"] != "quarantine_role"
        ]
        self.assertTrue(all(not item["required"] for item in optional))
        self.assertFalse(
            any(
                "unverified" in problem
                or "verified role" in problem
                or "verification channel" in problem
                for problem in response.json["status"]["problems"]
            )
        )

    def test_disabled_stale_verification_config_never_blocks_core_save_or_safe_disable(
        self,
    ):
        self.cog.settings(1).update(
            enabled=True,
            quarantine_role=2,
            log_channel=10,
            verification=False,
            unverified_role=998,
            verified_role=999,
            verification_channel=999,
        )
        payload = self.snapshot()
        payload["settings"]["nuke_limit"] = 5
        response = self.save(payload)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertTrue(response.json["status"]["setup_ready"])
        payload = response.json
        payload["settings"]["enabled"] = False
        self.assertEqual(self.save(payload).status_code, 200)

    def test_enabling_verification_checks_its_roles_and_separate_channel(self):
        for values in (
            {"unverified_role": None},
            {"verified_role": None},
            {"unverified_role": "2"},
            {"verification_channel": "10"},
        ):
            with self.subTest(values=values):
                payload = self.valid_protection()
                payload["settings"].update(
                    {"verification": True, "verification_channel": "11", **values}
                )
                self.assertEqual(self.save(payload).status_code, 400)

    def test_slash_and_dashboard_default_setup_share_the_same_service_arguments(self):
        response = self.client.post(
            "/api/guilds/1/security/setup", json={}, headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        interaction = SimpleNamespace(
            guild=self.guild,
            user=SimpleNamespace(id=90),
            response=SimpleNamespace(defer=AsyncMock()),
        )
        self.cog.log = AsyncMock()
        self.cog.respond = AsyncMock()
        asyncio.run(Security.security_setup.callback(self.cog, interaction))
        self.assertEqual(self.cog.setup_protection.await_count, 2)
        self.assertTrue(
            all(
                call.args == (self.guild, None, None) and not call.kwargs
                for call in self.cog.setup_protection.call_args_list
            )
        )

    def test_enabling_verification_applies_existing_optional_role_restrictions(self):
        payload = self.valid_protection()
        payload["settings"]["verification_channel"] = "11"
        response = self.save(payload)
        self.assertEqual(response.status_code, 200)
        self.cog.apply_role_restrictions.reset_mock()
        payload = response.json
        payload["settings"]["verification"] = True
        response = self.save(payload)
        self.assertEqual(response.status_code, 200, response.json)
        self.cog.apply_role_restrictions.assert_awaited_once()
        self.assertTrue(
            self.cog.apply_role_restrictions.call_args.args[1]["verification"]
        )

    def test_slash_verification_toggle_uses_shared_optional_setup_service(self):
        interaction = SimpleNamespace(
            guild=self.guild,
            user=SimpleNamespace(id=90),
            response=SimpleNamespace(defer=AsyncMock()),
        )
        self.cog.log = AsyncMock()
        self.cog.respond = AsyncMock()
        asyncio.run(
            Security.security_configure.callback(
                self.cog, interaction, "verification", "on"
            )
        )
        self.cog.configure_verification.assert_awaited_once_with(self.guild)

    def test_failed_slash_verification_opt_in_keeps_verification_off(self):
        interaction = SimpleNamespace(
            guild=self.guild,
            user=SimpleNamespace(id=90),
            response=SimpleNamespace(defer=AsyncMock()),
        )
        self.cog.log = AsyncMock()
        self.cog.respond = AsyncMock()
        self.cog.configure_verification.side_effect = ValueError("Repair permissions.")
        asyncio.run(
            Security.security_configure.callback(
                self.cog, interaction, "verification", "on"
            )
        )
        self.assertFalse(self.cog.settings(1)["verification"])
        self.assertEqual(self.cog.respond.call_args.args[1], "Repair permissions.")
        self.cog.log.assert_not_awaited()

    def test_pending_quarantine_keeps_its_unverified_role_until_recovery(self):
        self.assertEqual(self.save(self.valid_protection()).status_code, 200)
        self.cog.store.set_state(
            1, "quarantine", 500, {"roles": [3], "pending": {"joined": 1}}
        )
        payload = self.snapshot()
        payload["settings"]["unverified_role"] = None
        response = self.save(payload)
        self.assertEqual(response.status_code, 400)
        self.assertIn("Release or verify", response.json["error"])

    def test_inactive_verification_overlap_does_not_block_core_readiness(self):
        payload = self.valid_protection()
        payload["settings"].update(
            unverified_role="2", verified_role="2", verification_channel="10"
        )
        response = self.save(payload)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertTrue(response.json["status"]["setup_ready"])
        self.assertFalse(response.json["status"]["verification_ready"])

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
            self.client.post(route, json={}, headers=self.headers).status_code, 200
        )
        self.cog.configure_verification.assert_awaited_with(self.guild, None)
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
        async def concurrent_update(guild, candidate, **kwargs):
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

        async def concurrent_update(guild, candidate, **kwargs):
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

    async def test_first_setup_creates_only_quarantine_and_logs_with_verification_off(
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
        self.assertEqual(self.guild.create_role.await_count, 1)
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
            [5, None, None],
        )
        self.assertFalse(saved["verification"])
        self.assertIsNone(saved["verification_channel"])
        self.cog._send_verification_panel.assert_not_awaited()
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

    async def test_core_setup_applies_created_role_before_gateway_cache_update(self):
        del self.cog.apply_role_restrictions
        self.cog._settings[1] = {**copy.deepcopy(DEFAULTS), "log_channel": 10}
        self.roles.clear()
        created_role = Role(self.guild, 20, 1)
        self.guild.create_role = AsyncMock(return_value=created_role)
        self.guild.create_text_channel = AsyncMock()
        for channel in self.guild.channels:
            channel.overwrites_for.return_value = discord.PermissionOverwrite()
            channel.set_permissions = AsyncMock()
        self.assertEqual(await self.cog.setup_protection(self.guild), [])
        self.assertIsNone(self.guild.get_role(20))
        self.assertTrue(self.cog.settings(1)["enabled"])
        self.assertEqual(self.cog.settings(1)["quarantine_role"], 20)
        self.guild.create_text_channel.assert_not_awaited()
        for channel in self.guild.channels:
            channel.set_permissions.assert_awaited_once()
            self.assertIs(channel.set_permissions.call_args.args[0], created_role)
            self.assertFalse(
                channel.set_permissions.call_args.kwargs["overwrite"].view_channel
            )

    async def test_optional_setup_uses_new_roles_and_channel_with_cold_gateway_caches(
        self,
    ):
        del self.cog.apply_role_restrictions
        self.cog.settings(1).update(
            verification=False,
            unverified_role=None,
            verified_role=None,
            verification_channel=None,
        )
        created_roles = [Role(self.guild, role_id, 1) for role_id in (20, 21)]
        self.guild.create_role = AsyncMock(side_effect=created_roles)
        verification = Mock(spec=discord.TextChannel)
        verification.id = 30
        verification.guild = self.guild
        self.guild.create_text_channel = AsyncMock(return_value=verification)
        for channel in [*self.guild.channels, verification]:
            channel.overwrites_for.return_value = discord.PermissionOverwrite()
            channel.set_permissions = AsyncMock()
        self.assertEqual(await self.cog.configure_verification(self.guild), [])
        self.assertIsNone(self.guild.get_role(20))
        self.assertIsNone(self.guild.get_role(21))
        self.assertIsNone(self.guild.get_channel(30))
        self.assertTrue(self.cog.settings(1)["verification"])
        self.assertEqual(self.cog.settings(1)["verification_channel"], 30)
        for channel in [*self.guild.channels, verification]:
            self.assertEqual(channel.set_permissions.await_count, 2)
            self.assertIs(channel.set_permissions.call_args.args[0], created_roles[0])
            self.assertEqual(
                channel.set_permissions.call_args.kwargs["overwrite"].view_channel,
                channel is verification,
            )
        self.cog._send_verification_panel.assert_awaited_once_with(verification)

    async def test_core_setup_and_repair_ignore_stale_disabled_verification_and_preserve_module_choices(
        self,
    ):
        self.cog.settings(1).update(
            verification=False,
            unverified_role=998,
            verified_role=999,
            verification_channel=999,
            antinuke=False,
            antiraid=False,
        )
        self.guild.create_role = AsyncMock()
        self.guild.create_text_channel = AsyncMock()
        self.assertEqual(await self.cog.setup_protection(self.guild), [])
        self.assertFalse(self.cog.settings(1)["verification"])
        self.assertFalse(self.cog.settings(1)["antinuke"])
        self.assertFalse(self.cog.settings(1)["antiraid"])
        self.guild.create_role.assert_not_awaited()
        self.guild.create_text_channel.assert_not_awaited()
        self.cog._send_verification_panel.assert_not_awaited()
        self.assertEqual(await self.cog.repair_protection(self.guild), [])

    async def test_inactive_verification_never_changes_unverified_role_channel_permissions(
        self,
    ):
        del self.cog.apply_role_restrictions
        self.cog.settings(1)["verification"] = False
        for channel in self.guild.channels:
            channel.overwrites_for.return_value = discord.PermissionOverwrite()
            channel.set_permissions = AsyncMock()
        await self.cog.apply_role_restrictions(self.guild, self.cog.settings(1))
        for channel in self.guild.channels:
            self.assertEqual(channel.set_permissions.await_count, 1)
            self.assertEqual(channel.set_permissions.call_args.args[0].id, 2)
            self.assertFalse(
                channel.set_permissions.call_args.kwargs["overwrite"].view_channel
            )

    async def test_pending_records_do_not_regate_or_delete_messages_when_verification_is_off(
        self,
    ):
        self.pending(500)
        self.cog.settings(1).update(verification=False, automod=False)
        self.cog._apply_gate = AsyncMock()
        await self.cog.protect_new_channel(SimpleNamespace(guild=self.guild))
        await self.cog.protect_restricted_member(
            SimpleNamespace(roles=[]),
            SimpleNamespace(id=500, guild=self.guild, roles=[self.roles[2]]),
        )
        self.cog._apply_gate.assert_not_awaited()
        self.cog.mark_pending.assert_not_awaited()
        self.cog.bot.user = SimpleNamespace(id=90)
        self.cog._automod_delete = AsyncMock()
        await self.cog._check_security_message(
            SimpleNamespace(
                guild=self.guild,
                author=SimpleNamespace(id=500),
                webhook_id=None,
                channel=SimpleNamespace(id=10),
            )
        )
        self.cog._automod_delete.assert_not_awaited()

    async def test_opt_in_verification_setup_creates_its_resources_only_when_requested(
        self,
    ):
        self.cog.settings(1).update(
            verification=False,
            unverified_role=None,
            verified_role=None,
            verification_channel=None,
        )

        async def create_role(**kwargs):
            role_id = 20 + self.guild.create_role.await_count
            self.roles[role_id] = Role(self.guild, role_id, 1)
            return self.roles[role_id]

        self.guild.create_role = AsyncMock(side_effect=create_role)
        verification = Mock(spec=discord.TextChannel)
        verification.id = 30
        verification.guild = self.guild
        self.guild.create_text_channel = AsyncMock(return_value=verification)
        self.assertEqual(await self.cog.configure_verification(self.guild), [])
        self.assertEqual(self.guild.create_role.await_count, 2)
        self.assertEqual(
            self.guild.create_text_channel.call_args.args[0], "verification"
        )
        self.assertTrue(self.cog.settings(1)["verification"])
        self.assertEqual(self.cog.settings(1)["verification_channel"], 30)
        self.cog._send_verification_panel.assert_awaited_once_with(verification)

    async def test_selected_verification_channel_creates_only_missing_optional_roles(
        self,
    ):
        self.cog.settings(1).update(
            verification=False,
            unverified_role=None,
            verified_role=None,
            verification_channel=None,
        )

        async def create_role(**kwargs):
            role_id = 20 + self.guild.create_role.await_count
            self.roles[role_id] = Role(self.guild, role_id, 1)
            return self.roles[role_id]

        self.guild.create_role = AsyncMock(side_effect=create_role)
        self.guild.create_text_channel = AsyncMock()
        self.assertEqual(
            await self.cog.configure_verification(self.guild, self.channels[12]), []
        )
        self.assertEqual(self.guild.create_role.await_count, 2)
        self.guild.create_text_channel.assert_not_awaited()
        self.assertTrue(self.cog.settings(1)["verification"])
        self.assertEqual(self.cog.settings(1)["verification_channel"], 12)
        self.cog._send_verification_panel.assert_awaited_once_with(self.channels[12])

    async def test_default_setup_preserves_enabled_verification_and_existing_resources(
        self,
    ):
        self.guild.create_role = AsyncMock()
        self.guild.create_text_channel = AsyncMock()
        self.assertEqual(await self.cog.setup_protection(self.guild), [])
        self.guild.create_role.assert_not_awaited()
        self.guild.create_text_channel.assert_not_awaited()
        self.assertTrue(self.cog.settings(1)["verification"])
        self.assertEqual(self.cog.settings(1)["verification_channel"], 11)
        self.cog._send_verification_panel.assert_awaited_once_with(self.channels[11])

    async def test_verification_opt_in_rejects_overlapping_protection_roles(self):
        self.guild.create_role = AsyncMock()
        self.guild.create_text_channel = AsyncMock()
        for unverified, verified in ((2, 4), (3, 2), (3, 3)):
            with self.subTest(unverified=unverified, verified=verified):
                self.cog.settings(1).update(
                    verification=False,
                    unverified_role=unverified,
                    verified_role=verified,
                )
                with self.assertRaisesRegex(ValueError, "different roles"):
                    await self.cog.configure_verification(self.guild, self.channels[12])
        self.guild.create_role.assert_not_awaited()
        self.guild.create_text_channel.assert_not_awaited()
        self.cog.apply_role_restrictions.assert_not_awaited()
        self.cog._send_verification_panel.assert_not_awaited()

    async def test_waiting_verification_event_cannot_restrict_after_disable(self):
        del self.cog.mark_pending
        self.cog._member_locks = {}
        self.cog._apply_gate = AsyncMock()
        member = SimpleNamespace(id=500, guild=self.guild, add_roles=AsyncMock())
        lock = self.cog.member_lock(1, 500)
        await lock.acquire()
        task = asyncio.create_task(self.cog.mark_pending(member))
        try:
            await asyncio.sleep(0)
            self.cog.settings(1)["verification"] = False
        finally:
            lock.release()
        self.assertFalse(await task)
        member.add_roles.assert_not_awaited()
        self.cog._apply_gate.assert_not_awaited()
        self.assertIsNone(self.cog.store.get_state(1, "pending", 500))

    async def test_disable_during_role_assignment_keeps_cleanup_retry_without_regating(
        self,
    ):
        del self.cog.mark_pending
        del self.cog.release_pending
        self.cog._member_locks = {}
        self.cog.is_trusted = Mock(return_value=False)
        self.cog.can_manage = Mock(return_value=True)
        self.cog.log = AsyncMock()
        self.cog._apply_gate = AsyncMock()
        self.cog._restore_gate = AsyncMock(return_value=True)
        member = SimpleNamespace(
            id=500,
            guild=self.guild,
            roles=[],
            add_roles=AsyncMock(),
            remove_roles=AsyncMock(),
            bot=False,
            guild_permissions=discord.Permissions.none(),
        )

        async def disable(role, **kwargs):
            member.roles.append(role)
            self.cog.settings(1)["verification"] = False

        member.add_roles.side_effect = disable
        self.cog.resolve_member = AsyncMock(return_value=member)
        self.assertFalse(await self.cog.mark_pending(member))
        self.cog._apply_gate.assert_not_awaited()
        self.assertIsNotNone(self.cog.store.get_state(1, "pending", 500))
        self.assertEqual(await self.cog.refresh_pending_members(self.guild), [])
        member.remove_roles.assert_awaited_once_with(
            self.roles[3], reason="Security: verification completed"
        )
        self.assertEqual(member.add_roles.await_count, 1)
        self.assertIsNone(self.cog.store.get_state(1, "pending", 500))
        self.assertEqual(self.cog.log.call_args.args[1], "Verification gate released")

    async def test_disabled_verification_role_assignment_is_not_an_antinuke_bypass(
        self,
    ):
        self.cog._init_antinuke()
        self.pending(500)
        event = SimpleNamespace(
            action=SimpleNamespace(name="member_role_update"),
            guild=self.guild,
            target=SimpleNamespace(id=500),
            before=SimpleNamespace(roles=[]),
            after=SimpleNamespace(roles=[self.roles[4]]),
        )
        self.assertTrue(self.cog._nuke_immediate(event, self.cog.settings(1)))
        self.cog.settings(1)["verification"] = False
        self.assertFalse(self.cog._nuke_immediate(event, self.cog.settings(1)))

    async def test_quarantine_recovery_remembers_original_unverified_role_after_disable(
        self,
    ):
        self.cog._member_locks = {}
        self.cog.is_trusted = Mock(return_value=False)
        self.cog.can_manage = Mock(return_value=True)
        self.cog.log = AsyncMock()
        self.cog._apply_gate = AsyncMock(return_value=True)
        self.cog._restore_gate = AsyncMock(return_value=True)
        member = SimpleNamespace(
            id=500,
            guild=self.guild,
            roles=[self.guild.default_role, self.roles[3], self.roles[4]],
            voice=None,
            edit=AsyncMock(),
        )
        self.cog.resolve_member = AsyncMock(return_value=member)
        self.pending(500)
        self.assertEqual(
            await self.cog.quarantine_member(member, "Repeated destructive actions"),
            "Quarantined.",
        )
        self.assertEqual(
            self.cog.store.get_state(1, "quarantine", 500)["unverified_role"], 3
        )
        self.cog.settings(1).update(verification=False, unverified_role=None)
        member.roles = [self.guild.default_role, self.roles[2]]
        self.assertEqual(await self.cog.release_member(member), "Quarantine released.")
        self.assertEqual(member.edit.call_args.kwargs["roles"], [self.roles[4]])
        self.assertIsNone(self.cog.store.get_state(1, "quarantine", 500))
        self.assertIsNone(self.cog.store.get_state(1, "pending", 500))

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
