import copy
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord

from dashboard.webhooks import normalize_webhook_url, validate_message
from tests import test_dashboard as fixtures

WEBHOOK_URL = "https://discord.com/api/webhooks/123456789012345678/" + "a" * 68


class WebhookValidationTests(unittest.TestCase):
    def payload(self):
        return {
            "webhook_id": "123",
            "content": "Hello",
            "embeds": [
                {
                    "title": "An announcement",
                    "description": "**Welcome**",
                    "color": 0x5865F2,
                    "author": {"name": "Community", "url": "https://example.com"},
                    "footer": {"text": "Thanks for reading"},
                    "fields": [{"name": "When", "value": "Today", "inline": True}],
                    "image": {"url": "https://example.com/image.png"},
                    "thumbnail": {"url": "https://example.com/avatar.png"},
                    "timestamp": "2026-12-07T10:00:00Z",
                }
            ],
        }

    def test_rich_embed_payload_preserves_customization_and_disables_mentions(self):
        payload = self.payload()
        payload.update(
            username="Announcements",
            avatar_url="https://example.com/bot.png",
            tts=True,
            silent=True,
        )
        original = copy.deepcopy(payload)
        result = validate_message(payload)
        self.assertEqual(payload, original)
        self.assertTrue(result["wait"])
        self.assertEqual(result["username"], "Announcements")
        self.assertEqual(result["avatar_url"], payload["avatar_url"])
        self.assertTrue(result["tts"])
        self.assertTrue(result["silent"])
        self.assertEqual(result["embeds"][0].title, "An announcement")
        self.assertEqual(result["embeds"][0].fields[0].name, "When")
        self.assertEqual(result["allowed_mentions"].to_dict(), {"parse": []})

    def test_discord_urls_are_canonicalized_without_arbitrary_network_destinations(
        self,
    ):
        self.assertEqual(normalize_webhook_url(WEBHOOK_URL), WEBHOOK_URL)
        self.assertEqual(
            normalize_webhook_url(
                WEBHOOK_URL.replace("discord.com/api", "ptb.discord.com/api/v10") + "/"
            ),
            WEBHOOK_URL,
        )
        for value in (
            "http://discord.com/api/webhooks/123456789012345678/" + "a" * 68,
            WEBHOOK_URL.replace("discord.com", "discord.com.evil.example"),
            WEBHOOK_URL.replace("discord.com", "localhost"),
            WEBHOOK_URL.replace("discord.com", "discord.com:444"),
            WEBHOOK_URL.replace("discord.com", "user@discord.com"),
            WEBHOOK_URL + "?wait=true",
            WEBHOOK_URL + "#fragment",
            WEBHOOK_URL + "/extra",
            WEBHOOK_URL.replace("123456789012345678", "18446744073709551616"),
            None,
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_webhook_url(value)

    def test_exactly_one_destination_and_nonempty_message_are_required(self):
        for payload in (
            {},
            {"content": "Hello"},
            {"webhook_id": "123"},
            {"webhook_id": "123", "content": "  "},
            {"webhook_id": "123", "webhook_url": WEBHOOK_URL, "content": "Hello"},
            {"webhook_id": 123, "content": "Hello"},
            {
                "webhook_id": "123",
                "content": "Hello",
                "allowed_mentions": {"parse": ["everyone"]},
            },
        ):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                validate_message(payload)
        result = validate_message(
            {"webhook_url": WEBHOOK_URL, "embeds": [{"description": "Hello"}]}
        )
        self.assertEqual(result["embeds"][0].description, "Hello")

    def test_discord_limits_and_malformed_embeds_are_rejected_before_dispatch(self):
        bad_embeds = [
            {},
            {"title": "x" * 257},
            {"description": "x" * 4097},
            {"title": "x", "color": True},
            {"title": "x", "color": -1},
            {"title": "x", "color": 0x1000000},
            {"title": "x", "timestamp": []},
            {"title": "x", "timestamp": "not-a-date"},
            {"title": "x", "url": "javascript:alert(1)"},
            {"title": "x", "author": {"name": "x" * 257}},
            {"title": "x", "author": {"icon_url": "https://example.com"}},
            {"title": "x", "footer": {"text": "x" * 2049}},
            {"title": "x", "image": {"url": "file:///etc/passwd"}},
            {
                "title": "x",
                "thumbnail": {"url": "https://example.com", "proxy_url": "x"},
            },
            {"fields": [{"name": "Name", "value": "x" * 1025}]},
            {"fields": [{"name": "", "value": "Text"}]},
            {"fields": [{"name": "Name", "value": "Text", "inline": "true"}]},
            {"fields": [{"name": "Name", "value": "Text"}] * 26},
            {"title": "x", "type": "video"},
            {"title": 12},
        ]
        for embed in bad_embeds:
            with self.subTest(embed=embed), self.assertRaises(ValueError):
                validate_message({"webhook_id": "123", "embeds": [embed]})
        for change in (
            {"content": "x" * 2001},
            {"embeds": [{"description": "x"}] * 11},
            {"embeds": [{"description": "x" * 3500}] * 2},
            {"embeds": None},
            {"tts": "true"},
            {"silent": 1},
            {"username": "x" * 81},
            {"avatar_url": None},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_message({**self.payload(), **change})


class WebhookRouteTests(unittest.TestCase):
    def setUp(self):
        fixtures.DashboardTests.setUp(self)
        fixtures.DashboardTests.login(self)
        self.permissions.manage_webhooks = True
        self.member.guild_permissions.manage_webhooks = True
        self.hook = SimpleNamespace(
            id=123,
            name="Announcements",
            channel_id=10,
            guild_id=1,
            token="sensitive-webhook-token",
            type=discord.WebhookType.incoming,
            avatar=None,
            send=AsyncMock(
                return_value=SimpleNamespace(
                    jump_url="https://discord.com/channels/1/10/100"
                )
            ),
        )
        self.guild.webhooks = AsyncMock(return_value=[self.hook])
        self.channel.webhooks = AsyncMock(return_value=[self.hook])
        self.channel.create_webhook = AsyncMock(return_value=self.hook)
        self.path = "/api/guilds/1/webhooks"

    def send(self, payload):
        return self.client.post(self.path + "/send", json=payload, headers=self.csrf)

    def test_list_excludes_tokens_and_foreign_unusable_or_nonincoming_webhooks(self):
        foreign = copy.copy(self.hook)
        foreign.id, foreign.guild_id = 124, 2
        no_token = copy.copy(self.hook)
        no_token.id, no_token.token = 125, None
        follower = copy.copy(self.hook)
        follower.id, follower.type = 126, discord.WebhookType.channel_follower
        blocked = copy.copy(self.hook)
        blocked.id, blocked.channel_id = 127, 11
        self.guild.webhooks.return_value += [foreign, no_token, follower, blocked]
        response = self.client.get(self.path)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual([hook["id"] for hook in response.json["webhooks"]], ["123"])
        self.assertNotIn(b"sensitive-webhook-token", response.data)
        self.assertNotIn(b'"token"', response.data)
        self.assertEqual(response.json["channels"][0]["can_manage_webhooks"], True)

    def test_list_uses_channel_permission_overrides_without_guild_permission(self):
        self.member.guild_permissions.manage_webhooks = False
        response = self.client.get(self.path)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(len(response.json["webhooks"]), 1)
        self.channel.webhooks.assert_awaited_once()
        self.guild.webhooks.assert_not_awaited()

    def test_create_requires_existing_channel_manage_webhooks_and_audit_reason(self):
        response = self.client.post(
            self.path, json={"channel_id": "10", "name": "Community"}, headers=self.csrf
        )
        self.assertEqual(response.status_code, 201, response.json)
        self.channel.create_webhook.assert_awaited_once_with(
            name="Community", reason="Dashboard webhook created by Discord user 999"
        )
        self.assertNotIn("token", response.json["webhook"])
        for payload, status in (
            ({"channel_id": "999", "name": "Community"}, 400),
            ({"channel_id": "11", "name": "Community"}, 403),
            ({"channel_id": "10", "name": ""}, 400),
            ({"channel_id": 10, "name": "Community"}, 400),
            ({"channel_id": "10", "name": "Community", "url": "x"}, 400),
        ):
            with self.subTest(payload=payload):
                response = self.client.post(self.path, json=payload, headers=self.csrf)
                self.assertEqual(response.status_code, status, response.json)
        self.assertEqual(self.channel.create_webhook.await_count, 1)

    def test_selected_webhook_sends_real_payload_with_disabled_mentions(self):
        response = self.send(
            {
                "webhook_id": "123",
                "content": "@everyone Announcement",
                "embeds": [{"title": "News", "description": "Read this"}],
                "username": "Community News",
                "avatar_url": "https://example.com/news.png",
            }
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(
            response.json["message_url"], "https://discord.com/channels/1/10/100"
        )
        kwargs = self.hook.send.await_args.kwargs
        self.assertEqual(kwargs["content"], "@everyone Announcement")
        self.assertEqual(kwargs["embeds"][0].title, "News")
        self.assertEqual(kwargs["allowed_mentions"].to_dict(), {"parse": []})
        self.assertTrue(kwargs["wait"])
        self.assertEqual(
            self.send({"webhook_id": "999", "content": "Hi"}).status_code, 404
        )
        self.assertEqual(self.hook.send.await_count, 1)

    def test_custom_webhook_is_fetched_and_checked_against_selected_guild(self):
        partial = SimpleNamespace(fetch=AsyncMock(return_value=self.hook))
        with patch(
            "dashboard.webhooks.discord.Webhook.from_url", return_value=partial
        ) as from_url:
            response = self.send({"webhook_url": WEBHOOK_URL, "content": "Custom"})
            self.assertEqual(response.status_code, 200, response.json)
            from_url.assert_called_once_with(WEBHOOK_URL, client=self.bot)
            partial.fetch.assert_awaited_once_with(prefer_auth=False)
            self.hook.guild_id = 2
            response = self.send({"webhook_url": WEBHOOK_URL, "content": "Other guild"})
            self.assertEqual(response.status_code, 403, response.json)
            self.assertEqual(self.hook.send.await_count, 1)
            self.hook.guild_id, self.hook.channel_id = 1, 999
            response = self.send(
                {"webhook_url": WEBHOOK_URL, "content": "Unknown channel"}
            )
            self.assertEqual(response.status_code, 400, response.json)
            self.assertEqual(self.hook.send.await_count, 1)

    def test_authentication_csrf_admin_membership_and_guild_scope_protect_every_route(
        self,
    ):
        for method, path, payload in (
            ("get", self.path, None),
            ("post", self.path, {"channel_id": "10", "name": "Test"}),
            ("post", self.path + "/send", {"webhook_id": "123", "content": "Hi"}),
        ):
            with self.subTest(path=path, method=method):
                response = getattr(self.app.test_client(), method)(path, json=payload)
                self.assertEqual(response.status_code, 401)
                if method == "post":
                    self.assertEqual(
                        getattr(self.client, method)(path, json=payload).status_code,
                        403,
                    )
                response = getattr(self.client, method)(
                    path.replace("/1/", "/2/"), json=payload, headers=self.csrf
                )
                self.assertEqual(response.status_code, 404)
        self.oauth_client.memberships[0]["permissions"] = "0"
        self.assertEqual(
            self.send({"webhook_id": "123", "content": "Hi"}).status_code, 403
        )
        self.hook.send.assert_not_awaited()
        self.channel.create_webhook.assert_not_awaited()

    def test_invalid_input_and_lost_permissions_never_send(self):
        for payload in (
            {"webhook_url": "http://localhost/private", "content": "Hi"},
            {"webhook_id": "123", "content": "x" * 2001},
            {"webhook_id": "123", "embeds": [{"fields": [{"name": "Only a name"}]}]},
        ):
            with self.subTest(payload=payload):
                self.assertEqual(self.send(payload).status_code, 400)
        self.permissions.manage_webhooks = False
        self.assertEqual(
            self.send({"webhook_id": "123", "content": "Hi"}).status_code, 404
        )
        self.hook.send.assert_not_awaited()

    def test_discord_errors_are_safe_and_offline_returns_unavailable(self):
        self.hook.send.side_effect = discord.NotFound(
            Mock(status=404, reason="Not Found"), "Unknown Webhook"
        )
        response = self.send({"webhook_id": "123", "content": "Hi"})
        self.assertEqual(response.status_code, 404, response.json)
        self.assertNotIn("sensitive-webhook-token", response.get_data(as_text=True))
        self.bot.online = False
        self.assertEqual(self.client.get(self.path).status_code, 503)
        self.assertEqual(
            self.send({"webhook_id": "123", "content": "Hi"}).status_code, 503
        )


if __name__ == "__main__":
    unittest.main()
