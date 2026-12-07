import copy
import json
import os
import unittest
from urllib.parse import urlsplit

from tests import test_dashboard_ui as fixtures


@unittest.skipUnless(
    os.getenv("SS_RUN_BROWSER_TESTS") == "1",
    "Set SS_RUN_BROWSER_TESTS=1 to run Playwright checks.",
)
class WebhookBrowserTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.DashboardBrowserTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.DashboardBrowserTests.tearDownClass.__func__)
    go = fixtures.DashboardBrowserTests.go

    def setUp(self):
        self.webhooks = [
            {
                "id": "101",
                "name": "Announcements",
                "channel_id": "10",
                "avatar_url": None,
            }
        ]
        self.webhook_requests = []
        fixtures.DashboardBrowserTests.setUp(self)
        self.go("webhooks")
        self.page.locator("#webhook-select option[value='101']").wait_for(
            state="attached"
        )

    def route(self, route):
        request = route.request
        path = urlsplit(request.url).path
        if "/webhooks" not in path:
            return fixtures.DashboardBrowserTests.route(self, route)
        body = request.post_data_json if request.post_data else {}
        if request.method == "GET":
            response = {
                "channels": [
                    {"id": "10", "name": "welcome", "can_manage_webhooks": True},
                    {"id": "11", "name": "security-log", "can_manage_webhooks": False},
                ],
                "webhooks": copy.deepcopy(self.webhooks),
            }
        else:
            self.webhook_requests.append((path, copy.deepcopy(body)))
            if path.endswith("/send"):
                response = {
                    "message": "Webhook message sent.",
                    "message_url": "https://discord.com/channels/1/10/1001",
                }
            else:
                webhook = {
                    "id": "102",
                    "name": body["name"],
                    "channel_id": body["channel_id"],
                    "avatar_url": None,
                }
                self.webhooks.append(webhook)
                response = {"webhook": webhook, "message": "Webhook created."}
        route.fulfill(content_type="application/json", body=json.dumps(response))

    def send(self):
        self.page.locator('[data-webhook-action="send"]').click()
        self.page.get_by_text("Webhook message sent.", exact=False).first.wait_for()

    def test_custom_webhook_identity_embed_and_preview_are_sent_without_html_execution(
        self,
    ):
        webhook_url = "https://discord.com/api/webhooks/123456789012345678/" + "x" * 68
        self.page.locator("#webhook-url").fill(webhook_url)
        self.assertEqual(
            self.page.locator("#webhook-url").get_attribute("type"), "password"
        )
        content = "<script>window.webhookXss = true</script> **Community update**"
        self.page.locator("#webhook-content").fill(content)
        self.page.locator("#webhook-username").fill("Community news")
        self.page.locator("#webhook-avatar-url").fill("https://example.com/avatar.png")
        self.page.locator('[data-webhook-action="add-embed"]').click()
        self.page.locator('[data-webhook-embed="0"][data-webhook-key="title"]').fill(
            "Release notes"
        )
        self.page.locator(
            '[data-webhook-embed="0"][data-webhook-key="description"]'
        ).fill("A useful new feature.")
        self.assertIn(
            "Release notes", self.page.locator("#webhook-preview").inner_text()
        )
        self.assertIn("<script>", self.page.locator("#webhook-preview").inner_text())
        self.assertEqual(self.page.locator("#webhook-preview script").count(), 0)
        self.assertIsNone(self.page.evaluate("window.webhookXss"))
        self.go("welcome")
        self.go("webhooks")
        self.assertEqual(self.page.locator("#webhook-content").input_value(), content)
        self.send()
        path, body = self.webhook_requests[-1]
        self.assertTrue(path.endswith("/webhooks/send"))
        self.assertEqual(body["webhook_url"], webhook_url)
        self.assertNotIn("webhook_id", body)
        self.assertEqual(body["username"], "Community news")
        self.assertEqual(body["avatar_url"], "https://example.com/avatar.png")
        self.assertEqual(body["content"], content)
        self.assertEqual(body["embeds"][0]["title"], "Release notes")
        self.assertEqual(body["embeds"][0]["description"], "A useful new feature.")
        self.assertEqual(self.errors, [])

    def test_create_select_and_send_existing_webhook(self):
        self.page.locator("summary").filter(has_text="Create a webhook").click()
        self.page.locator("#webhook-create-channel").select_option("10")
        self.page.locator("#webhook-create-name").fill("Custom announcements")
        self.page.locator('[data-webhook-action="create"]').click()
        self.page.locator("#webhook-select option[value='102']").wait_for(
            state="attached"
        )
        self.assertEqual(
            self.webhook_requests[0],
            (
                "/api/guilds/1/webhooks",
                {"channel_id": "10", "name": "Custom announcements"},
            ),
        )
        self.page.locator("#webhook-select").select_option("102")
        self.page.locator("#webhook-content").fill("Created from the dashboard.")
        self.send()
        body = self.webhook_requests[-1][1]
        self.assertEqual(body["webhook_id"], "102")
        self.assertNotIn("webhook_url", body)
        self.assertEqual(self.errors, [])

    def test_import_export_message_json_excludes_destination_credentials(self):
        webhook_url = "https://discord.com/api/webhooks/123456789012345678/" + "x" * 68
        self.page.locator("#webhook-url").fill(webhook_url)
        payload = {
            "content": "An imported announcement",
            "username": "Imported name",
            "embeds": [
                {
                    "title": "Imported title",
                    "color": 16711935,
                    "fields": [{"name": "Status", "value": "Ready", "inline": True}],
                    "footer": {"text": "Our community"},
                }
            ],
        }
        self.page.locator("#webhook-json").fill(json.dumps(payload))
        self.page.locator('[data-webhook-action="import"]').click()
        self.assertEqual(
            self.page.locator("#webhook-content").input_value(), payload["content"]
        )
        self.assertIn(
            "Imported title", self.page.locator("#webhook-preview").inner_text()
        )
        self.assertIn("Ready", self.page.locator("#webhook-preview").inner_text())
        self.page.locator('[data-webhook-action="export"]').click()
        exported = json.loads(self.page.locator("#webhook-json").input_value())
        self.assertEqual(exported["embeds"], payload["embeds"])
        self.assertEqual(exported["username"], payload["username"])
        self.assertNotIn("webhook_url", exported)
        self.assertNotIn("webhook_id", exported)
        self.assertNotIn(webhook_url, self.page.locator("#webhook-json").input_value())
        self.assertEqual(self.webhook_requests, [])
        self.assertEqual(self.errors, [])

    def test_invalid_json_keeps_message_draft_and_sends_nothing(self):
        self.page.locator("#webhook-content").fill("Keep this draft")
        self.page.locator("#webhook-json").fill('{"content":')
        self.page.locator('[data-webhook-action="import"]').click()
        self.assertTrue(self.page.locator("#notice").is_visible())
        self.assertEqual(
            self.page.locator("#webhook-content").input_value(), "Keep this draft"
        )
        self.assertEqual(self.webhook_requests, [])
        self.assertEqual(self.errors, [])

    def test_composer_and_preview_fit_mobile_width(self):
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.locator("#webhook-content").fill("A" * 300)
        self.page.locator('[data-webhook-action="add-embed"]').click()
        self.page.locator('[data-webhook-embed="0"][data-webhook-key="title"]').fill(
            "A" * 256
        )
        self.assertFalse(
            self.page.evaluate("document.documentElement.scrollWidth > innerWidth")
        )
        self.assertEqual(self.errors, [])

    def test_unsupported_nested_json_keeps_the_editable_draft(self):
        self.page.locator("#webhook-content").fill("Keep this draft")
        for embed in (
            {"title": "News", "author": {"name": "A", "extra": "hidden"}},
            {"title": "News", "image": {"url": "https://example.com", "hidden": "x"}},
            {"fields": [{"name": "Status", "value": "Ready", "hidden": "x"}]},
            {"title": "News", "type": "video"},
        ):
            with self.subTest(embed=embed):
                self.page.locator("#webhook-json").fill(json.dumps({"embeds": [embed]}))
                self.page.locator('[data-webhook-action="import"]').click()
                self.assertTrue(self.page.locator("#notice").is_visible())
                self.assertEqual(
                    self.page.locator("#webhook-content").input_value(),
                    "Keep this draft",
                )
                self.assertEqual(self.page.locator(".webhook-embed-editor").count(), 0)
        self.assertEqual(self.webhook_requests, [])
        self.assertEqual(self.errors, [])
