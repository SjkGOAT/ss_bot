import tempfile
import unittest
from unittest.mock import patch

from cogs.welcome_settings import WelcomeSettingsStore
from dashboard.app import create_app


class DashboardPolicyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        with patch.dict("os.environ", {"DISCORD_CLIENT_SECRET": ""}):
            self.app = create_app(store=WelcomeSettingsStore(directory.name))
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def test_terms_and_privacy_are_public_accessible_html_without_oauth(self):
        for route, heading in (
            ("/terms", "Terms of Service"),
            ("/privacy", "Privacy Policy"),
        ):
            with self.subTest(route=route):
                response = self.client.get(route)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.content_type.startswith("text/html"))
                self.assertIn(heading, response.get_data(as_text=True))
                self.assertIn(b'aria-current="page"', response.data)
                self.assertIn(b"data-theme-select", response.data)
                self.assertIn(b"/ssupport.png", response.data)
                self.assertIn(b"2026-12-06", response.data)
                self.assertEqual(response.headers["X-Frame-Options"], "DENY")

    def test_privacy_describes_actual_data_and_retention_limits(self):
        content = " ".join(self.client.get("/privacy").get_data(as_text=True).split())
        for text in (
            "identify",
            "guilds",
            "ss_dashboard",
            "12 hours",
            "30 days",
            "OAuth",
            "server memory",
            "Attachment files are not downloaded",
            "do not have a general automatic deletion period",
            "operator-assisted",
            "removing the bot",
            "message-counting",
            "data/transcripts/",
        ):
            with self.subTest(text=text):
                self.assertIn(text, content)
        for unsupported in (
            "GDPR compliant",
            "never store messages",
            "deleted within 24 hours",
            "your@email.com",
        ):
            self.assertNotIn(unsupported, content)

    def test_stricter_endpoint_csp_is_preserved(self):
        @self.app.get("/_policy-csp-test")
        def specific_policy():
            from flask import make_response

            response = make_response("Transcript")
            response.headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
            return response

        self.assertEqual(
            self.client.get("/_policy-csp-test").headers["Content-Security-Policy"],
            "sandbox; default-src 'none'",
        )


if __name__ == "__main__":
    unittest.main()
