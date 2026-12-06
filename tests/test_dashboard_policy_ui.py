import os
import tempfile
import threading
import unittest

from werkzeug.serving import make_server

from cogs.welcome_settings import WelcomeSettingsStore
from dashboard.app import create_app


@unittest.skipUnless(os.getenv("SS_RUN_BROWSER_TESTS") == "1", "Optional browser tests")
class DashboardPolicyBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright

        cls.directory = tempfile.TemporaryDirectory()
        app = create_app(store=WelcomeSettingsStore(cls.directory.name))
        cls.server = make_server("127.0.0.1", 0, app, threaded=True)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)
        cls.directory.cleanup()

    def test_policy_pages_are_readable_responsive_and_theme_aware(self):
        for width in (1440, 390):
            with self.subTest(width=width):
                context = self.browser.new_context(
                    viewport={"width": width, "height": 900}
                )
                page = context.new_page()
                page.set_default_timeout(5000)
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                for route, heading in (
                    ("/terms", "Terms of Service"),
                    ("/privacy", "Privacy Policy"),
                ):
                    page.goto(self.base_url + route)
                    self.assertEqual(page.locator("h1").inner_text(), heading)
                    self.assertEqual(
                        page.locator(".brand-logo").first.evaluate(
                            "image => image.naturalWidth > 0"
                        ),
                        True,
                    )
                    page.select_option("[data-theme-select]", "dark")
                    self.assertEqual(
                        page.locator("html").get_attribute("data-theme"), "dark"
                    )
                    self.assertFalse(
                        page.evaluate(
                            "document.documentElement.scrollWidth > window.innerWidth"
                        )
                    )
                    for link in page.locator(".policy-rail a").all():
                        target = link.get_attribute("href")
                        self.assertEqual(page.locator(target).count(), 1)
                    page.locator(".policy-end a").click()
                    self.assertNotEqual(page.locator("h1").inner_text(), heading)
                    page.select_option("[data-theme-select]", "light")
                self.assertEqual(errors, [])
                context.close()

    def test_policy_text_remains_readable_without_javascript(self):
        context = self.browser.new_context(
            java_script_enabled=False, viewport={"width": 390, "height": 844}
        )
        page = context.new_page()
        page.set_default_timeout(5000)
        page.goto(self.base_url + "/privacy")
        self.assertTrue(page.locator("#requests").is_visible())
        self.assertEqual(page.locator("article section").count(), 8)
        page.locator(".policy-end a").click()
        self.assertEqual(page.locator("h1").inner_text(), "Terms of Service")
        context.close()


if __name__ == "__main__":
    unittest.main()
