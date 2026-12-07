import copy
import json
import os
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from werkzeug.serving import make_server

from cogs.bot_settings import DEFAULTS as GENERAL_DEFAULTS
from cogs.security import DEFAULTS as SECURITY_DEFAULTS
from cogs.welcome_settings import DEFAULT_SETTINGS, WelcomeSettingsStore
from dashboard.app import create_app
from dashboard.security import security_json
from tests.test_dashboard import FakeDiscordOAuth


@unittest.skipUnless(
    os.getenv("SS_RUN_BROWSER_TESTS") == "1",
    "Set SS_RUN_BROWSER_TESTS=1 to run Playwright checks.",
)
class DashboardBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright

        cls.directory = tempfile.TemporaryDirectory()
        cls.environment = patch.dict(
            "os.environ",
            {
                "DISCORD_CLIENT_SECRET": "browser-secret",
                "DISCORD_REDIRECT_URI": "http://localhost:5000/callback",
            },
        )
        cls.environment.start()
        cls.app = create_app(
            store=WelcomeSettingsStore(cls.directory.name),
            oauth_client=FakeDiscordOAuth(),
        )
        cls.server = make_server("127.0.0.1", 0, cls.app, threaded=True)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        cls.app.extensions["discord_oauth"].redirect_uri = cls.url + "/callback"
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
        cls.environment.stop()

    def setUp(self):
        self.context = self.browser.new_context(
            viewport={"width": 1440, "height": 1000}
        )
        self.addCleanup(self.context.close)
        login = self.context.request.get(self.url + "/login", max_redirects=0)
        state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
        self.context.request.get(
            self.url
            + "/callback?"
            + urlencode({"state": state, "code": "browser-code"}),
            max_redirects=0,
        )
        self.page = self.context.new_page()
        self.page.set_default_timeout(5000)
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.authenticated = True
        self.conflict = False
        self.writes = []
        self.actions = []
        self.archives = []
        self.members = {
            "quarantine": [
                {
                    "id": "1234567890123456789",
                    "display_name": "A member",
                    "reason": "Joined during a raid",
                    "created_at": 1700000000,
                    "present": True,
                }
            ],
            "pending": [],
        }
        self.values = {
            "settings": {**copy.deepcopy(DEFAULT_SETTINGS), "revision": "welcome-1"},
            "security": {
                "settings": security_json(SECURITY_DEFAULTS),
                "revision": "security-1",
                "status": {
                    "raid_active": False,
                    "raid_until": None,
                    "quarantined": 0,
                    "pending": 0,
                    "problems": [],
                },
            },
            "general": {
                "settings": copy.deepcopy(GENERAL_DEFAULTS),
                "revision": "general-1",
            },
            "tickets": {"panels": [], "revision": "tickets-1"},
        }
        self.page.route("**/api/**", self.route)
        self.page.goto(self.url + "/dashboard?guild_id=1")
        self.page.locator('#navigation [data-page="antinuke"]').wait_for()

    def route(self, route):
        request = route.request
        path = urlsplit(request.url).path
        method = request.method
        body = request.post_data_json if request.post_data else {}
        status = 200
        bot = {"online": True, "name": "SSupport", "avatar_url": None}
        guild = {
            "id": "1",
            "name": "The Workshop",
            "icon_url": None,
            "member_count": 1284,
        }
        if path == "/api/session":
            response = {
                "authenticated": self.authenticated,
                "csrf_token": "csrf",
                "bot": bot,
                "user": {
                    "id": "999",
                    "username": "administrator",
                    "display_name": "Server admin",
                    "avatar_url": None,
                },
                "can_manage_bot": True,
                "login_url": "/login",
            }
        elif path == "/api/logout":
            self.authenticated = False
            response = {"authenticated": False}
        elif path == "/api/servers":
            response = {
                "guilds": [
                    {**guild, "bot_installed": True, "can_manage": True},
                    {
                        **guild,
                        "id": "3",
                        "name": "New community",
                        "member_count": None,
                        "bot_installed": False,
                        "can_manage": True,
                    },
                    {
                        **guild,
                        "id": "4",
                        "name": "Community member",
                        "bot_installed": True,
                        "can_manage": False,
                    },
                    {
                        **guild,
                        "id": "5",
                        "name": "Another membership",
                        "bot_installed": False,
                        "can_manage": False,
                    },
                ],
                "user": {
                    "id": "999",
                    "username": "administrator",
                    "display_name": "Server admin",
                    "avatar_url": None,
                },
                "csrf_token": "csrf",
                "bot": bot,
            }
        elif path.endswith("/security/setup") and method == "POST":
            self.actions.append((path, copy.deepcopy(body)))
            self.values["security"]["settings"].update(
                enabled=True, quarantine_role="22", log_channel="11"
            )
            self.values["security"]["revision"] = "security-setup"
            self.values["security"]["status"].update(
                setup_ready=True,
                verification_ready=False,
                role_checks=[
                    {
                        "setting": "quarantine_role",
                        "label": "Quarantine role",
                        "name": "Quarantine",
                        "ready": True,
                        "required": True,
                    },
                    {
                        "setting": "unverified_role",
                        "label": "Unverified role",
                        "name": None,
                        "ready": False,
                        "required": False,
                    },
                    {
                        "setting": "verified_role",
                        "label": "Verified role",
                        "name": None,
                        "ready": False,
                        "required": False,
                    },
                ],
                channel_checks=[
                    {
                        "setting": "log_channel",
                        "label": "Log channel",
                        "name": "security-log",
                        "ready": True,
                        "required": True,
                    },
                    {
                        "setting": "verification_channel",
                        "label": "Verification channel",
                        "name": None,
                        "ready": False,
                        "required": False,
                    },
                ],
            )
            response = {
                **self.values["security"],
                "message": "Base protection set up.",
                "warnings": [],
            }
        elif path.endswith("/security/panel") and method == "POST":
            self.actions.append((path, copy.deepcopy(body)))
            self.values["security"]["settings"].update(
                verification=True,
                verification_channel=body.get("channel_id") or "12",
                unverified_role="22",
                verified_role="1234567890123456789",
            )
            self.values["security"]["revision"] = "security-verification"
            self.values["security"]["status"].update(verification_ready=True)
            response = {
                **self.values["security"],
                "message": "Verification enabled.",
                "warnings": [],
            }
        elif path.endswith("/security/members"):
            kind = parse_qs(urlsplit(request.url).query).get("kind", ["quarantine"])[0]
            response = {
                "members": self.members[kind],
                "page": 1,
                "total": len(self.members[kind]),
                "has_more": False,
            }
        elif "/security/members/" in path and method == "POST":
            self.actions.append((path, copy.deepcopy(body)))
            self.members["quarantine"] = []
            response = {
                **self.values["security"],
                "message": "Member released.",
                "warnings": [],
            }
        elif path.endswith("/transcripts") and method == "GET":
            response = {"transcripts": self.archives, "limits": {"message_limit": 5000}}
        elif "/transcripts/" in path and method == "DELETE":
            self.actions.append((path, copy.deepcopy(body)))
            self.archives = []
            response = {"message": "Transcript deleted."}
        elif path.endswith("/transcript") and method == "POST":
            self.actions.append((path, copy.deepcopy(body)))
            archive = {
                "id": "archive-1",
                "channel_id": "10",
                "ticket_number": 12,
                "panel_serial": "1",
                "owner_id": "1234567890123456789",
                "created_at": "2026-12-06T09:00:00+00:00",
                "expires_at": "2027-01-05T09:00:00+00:00",
                "message_count": 7,
                "truncated": False,
                "reason": "manual",
                "download_url": "/api/guilds/1/transcripts/archive-1/download",
            }
            self.archives = [archive]
            response = {"transcript": archive, "message": "Transcript archived."}
        elif path == "/api/guilds":
            response = {
                "guilds": [guild, {**guild, "id": "2", "name": "Another server"}]
            }
        else:
            module = path.split("/")[4]
            if method == "GET":
                response = copy.deepcopy(self.values[module])
                if module == "settings":
                    response = {
                        "guild": guild,
                        "channels": [
                            {
                                "id": "10",
                                "name": "welcome",
                                "category": "Community",
                                "can_send": True,
                            },
                            {
                                "id": "11",
                                "name": "security-log",
                                "category": "Staff",
                                "can_send": True,
                            },
                        ],
                        "roles": [
                            {
                                "id": "1234567890123456789",
                                "name": "Member",
                                "color": "#007766",
                                "assignable": True,
                            },
                            {
                                "id": "22",
                                "name": "Support",
                                "color": "#555555",
                                "assignable": True,
                            },
                        ],
                        "categories": [{"id": "30", "name": "Support"}],
                        "settings": response,
                        "placeholders": {
                            "user": "Member mention",
                            "server": "Server name",
                        },
                    }
                    if (
                        self.values["security"]["settings"]["verification_channel"]
                        == "12"
                    ):
                        response["channels"].append(
                            {
                                "id": "12",
                                "name": "verification",
                                "category": "Community",
                                "can_send": True,
                            }
                        )
            elif method == "PUT":
                self.writes.append((module, copy.deepcopy(body)))
                if self.conflict:
                    response, status = (
                        {"error": "Settings changed elsewhere. Reload before saving."},
                        409,
                    )
                elif module == "settings":
                    self.values[module] = {**body["settings"], "revision": "welcome-2"}
                    response = {"settings": self.values[module], "message": "Saved."}
                elif module == "tickets":
                    panels = copy.deepcopy(body["panels"])
                    for index, panel in enumerate(panels):
                        panel["serial"] = panel.get("serial") or str(index + 1)
                    self.values[module] = {"panels": panels, "revision": "tickets-2"}
                    response = self.values[module]
                else:
                    self.values[module].update(
                        settings=copy.deepcopy(body["settings"]), revision=f"{module}-2"
                    )
                    response = self.values[module]
            else:
                response = {
                    **self.values.get(module, {}),
                    "message": "Action completed.",
                }
        route.fulfill(
            status=status, content_type="application/json", body=json.dumps(response)
        )

    def go(self, page):
        self.page.locator(f'#navigation [data-page="{page}"]').click()
        self.page.locator("#loading-state").wait_for(state="hidden")

    def test_every_security_and_general_setting_has_a_control(self):
        security_fields = set()
        for page in (
            "setup",
            "antinuke",
            "antiraid",
            "automod",
            "verification",
            "trust",
        ):
            self.go(page)
            security_fields.update(
                self.page.locator('[data-module="security"][data-path]').evaluate_all(
                    "elements => elements.map(element => element.dataset.path)"
                )
            )
        self.assertEqual(security_fields, set(SECURITY_DEFAULTS))
        general_fields = set()
        for page in ("economy", "general"):
            self.go(page)
            general_fields.update(
                self.page.locator('[data-module="general"][data-path]').evaluate_all(
                    "elements => elements.map(element => element.dataset.path)"
                )
            )
        expected = {
            f"{section}.{key}"
            for section, values in GENERAL_DEFAULTS.items()
            for key in values
        }
        self.assertEqual(general_fields, expected)
        self.assertEqual(self.errors, [])

    def test_module_save_discard_and_draft_survives_navigation(self):
        self.go("antinuke")
        control = self.page.locator('[data-module="security"][data-path="nuke_limit"]')
        control.fill("8")
        self.assertTrue(self.page.locator("#save-bar").is_visible())
        self.go("antiraid")
        self.go("antinuke")
        self.assertEqual(control.input_value(), "8")
        self.page.locator("#discard-button").click()
        self.assertEqual(control.input_value(), "3")
        control.fill("7")
        self.page.locator("#save-button").click()
        self.page.locator("#save-bar").wait_for(state="hidden")
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.writes[0][0], "security")
        self.assertEqual(self.writes[0][1]["settings"]["nuke_limit"], 7)
        self.assertEqual(self.errors, [])

    def test_conflict_keeps_draft_and_reports_reload(self):
        self.go("antinuke")
        self.conflict = True
        control = self.page.locator('[data-module="security"][data-path="nuke_limit"]')
        control.fill("9")
        self.page.locator("#save-button").click()
        self.page.locator("#notice-reload").wait_for(state="visible")
        self.assertEqual(control.input_value(), "9")
        self.assertIn("changed", self.page.locator("#notice-text").inner_text().lower())

    def test_switches_are_visible_and_large_ids_keep_their_precision(self):
        self.go("antinuke")
        track = self.page.locator(".switch-track").first.bounding_box()
        self.assertGreaterEqual(track["width"], 30)
        self.assertGreaterEqual(track["height"], 18)
        self.go("trust")
        users = self.page.locator('[data-module="security"][data-path="trusted_users"]')
        users.fill("1234567890123456789")
        roles = self.page.locator("#field-security-trusted_roles")
        roles.locator("summary").click()
        roles.locator('[data-option="1234567890123456789"]').check()
        self.page.locator("#save-button").click()
        self.page.locator("#save-bar").wait_for(state="hidden")
        settings = self.writes[0][1]["settings"]
        self.assertEqual(settings["trusted_users"], ["1234567890123456789"])
        self.assertEqual(settings["trusted_roles"], ["1234567890123456789"])

    def test_theme_persists_and_mobile_has_no_horizontal_overflow(self):
        theme = self.page.locator("#workspace [data-theme-select]")
        theme.select_option("dark")
        self.assertEqual(self.page.locator("html").get_attribute("data-theme"), "dark")
        self.page.reload()
        self.page.locator('#navigation [data-page="antinuke"]').wait_for()
        self.assertEqual(self.page.locator("html").get_attribute("data-theme"), "dark")
        theme.select_option("light")
        self.assertEqual(self.page.locator("html").get_attribute("data-theme"), "light")
        self.page.set_viewport_size({"width": 390, "height": 844})
        for page in (
            "overview",
            "setup",
            "antinuke",
            "welcome",
            "tickets",
            "economy",
            "general",
        ):
            self.page.locator("#mobile-menu").click()
            self.go(page)
            overflow = self.page.evaluate(
                "document.documentElement.scrollWidth > window.innerWidth"
            )
            self.assertFalse(overflow, page)
        self.assertEqual(self.errors, [])

    def test_mobile_navigation_keeps_keyboard_focus_and_restores_it_on_close(self):
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.locator("#sidebar[inert]").wait_for(state="attached")
        menu = self.page.locator("#mobile-menu")
        first_link = self.page.locator("#sidebar .sidebar-brand")
        last_button = self.page.locator("#logout")

        menu.click()
        self.assertEqual(menu.get_attribute("aria-expanded"), "true")
        self.assertTrue(
            first_link.evaluate("element => element === document.activeElement")
        )
        self.assertTrue(
            self.page.locator(".main-shell").evaluate("element => element.inert")
        )
        self.assertEqual(
            self.page.evaluate("getComputedStyle(document.body).overflow"), "hidden"
        )

        self.page.keyboard.press("Shift+Tab")
        self.assertTrue(
            last_button.evaluate("element => element === document.activeElement")
        )
        self.page.keyboard.press("Tab")
        self.assertTrue(
            first_link.evaluate("element => element === document.activeElement")
        )
        self.page.keyboard.press("Escape")
        self.assertEqual(menu.get_attribute("aria-expanded"), "false")
        self.assertTrue(menu.evaluate("element => element === document.activeElement"))
        self.assertFalse(
            self.page.locator(".main-shell").evaluate("element => element.inert")
        )
        self.assertTrue(
            self.page.locator("#sidebar").evaluate("element => element.inert")
        )
        self.assertNotEqual(
            self.page.evaluate("getComputedStyle(document.body).overflow"), "hidden"
        )

        menu.click()
        self.page.locator("#sidebar-backdrop").click(position={"x": 380, "y": 400})
        self.assertTrue(menu.evaluate("element => element === document.activeElement"))
        self.assertEqual(menu.get_attribute("aria-expanded"), "false")

        menu.click()
        self.go("antinuke")
        self.assertEqual(menu.get_attribute("aria-expanded"), "false")
        self.assertTrue(
            self.page.locator("#main").evaluate(
                "element => element === document.activeElement"
            )
        )
        self.assertEqual(self.errors, [])

    def test_settings_search_supports_keyboard_selection_and_escape(self):
        search = self.page.locator("#settings-search")
        results = self.page.locator("#search-results")
        self.page.keyboard.press("/")
        self.assertTrue(
            search.evaluate("element => element === document.activeElement")
        )

        search.fill("nuke_limit")
        results.wait_for(state="visible")
        self.page.keyboard.press("ArrowDown")
        self.assertTrue(
            results.locator("button").first.evaluate(
                "element => element === document.activeElement"
            )
        )
        self.page.keyboard.press("Escape")
        self.assertTrue(
            search.evaluate("element => element === document.activeElement")
        )
        self.assertTrue(results.is_hidden())

        search.fill("nuke_window")
        self.page.keyboard.press("Enter")
        nuke_window = self.page.locator(
            '[data-module="security"][data-path="nuke_window"]'
        )
        nuke_window.wait_for(state="visible")
        self.assertEqual(self.page.locator("#page-title").inner_text(), "Anti-Nuke")
        self.assertTrue(
            nuke_window.evaluate("element => element === document.activeElement")
        )
        self.assertTrue(results.is_hidden())

        search.fill("raid_window")
        self.page.keyboard.press("ArrowDown")
        self.page.keyboard.press("Enter")
        raid_window = self.page.locator(
            '[data-module="security"][data-path="raid_window"]'
        )
        raid_window.wait_for(state="visible")
        self.assertEqual(self.page.locator("#page-title").inner_text(), "Anti-Raid")
        self.assertTrue(
            raid_window.evaluate("element => element === document.activeElement")
        )
        self.assertTrue(results.is_hidden())
        search.fill("leave.embed.footer")
        self.page.keyboard.press("Enter")
        goodbye_footer = self.page.locator(
            '[data-module="welcome"][data-path="leave.embed.footer"]'
        )
        goodbye_footer.wait_for(state="visible")
        self.assertEqual(
            self.page.locator("#tab-leave").get_attribute("aria-selected"), "true"
        )
        self.assertTrue(
            goodbye_footer.evaluate("element => element === document.activeElement")
        )
        self.assertTrue(results.is_hidden())
        self.assertEqual(self.errors, [])

    def test_login_and_new_ticket_can_be_saved(self):
        self.go("tickets")
        self.page.locator('[data-action="add-ticket"]').first.click()
        title = self.page.locator('[data-module="tickets"][data-path="0.title"]')
        title.fill("Billing support")
        self.page.locator("#save-button").click()
        self.page.locator("#save-bar").wait_for(state="hidden")
        self.assertEqual(self.writes[0][0], "tickets")
        self.assertEqual(self.writes[0][1]["panels"][0]["title"], "Billing support")
        self.page.locator("#logout").click()
        self.page.wait_for_url(self.url + "/")
        self.assertEqual(self.page.locator("body.home-page").count(), 1)
        self.assertEqual(self.page.locator('input[type="password"]').count(), 0)
        self.assertEqual(self.errors, [])

    def test_public_homepage_uses_discord_login_and_supplied_logo(self):
        context = self.browser.new_context(viewport={"width": 1280, "height": 900})
        self.addCleanup(context.close)
        page = context.new_page()
        page.goto(self.url)
        self.assertGreater(page.locator('a[href="/login"]').count(), 0)
        self.assertEqual(page.locator('input[type="password"]').count(), 0)
        self.assertIn("SSupport", page.title())
        logo = page.locator('img[src="/ssupport.png"]').first
        self.assertTrue(logo.is_visible())
        self.assertTrue(
            logo.evaluate("image => image.complete && image.naturalWidth > 0")
        )
        self.assertGreater(
            page.locator(
                'a[href="https://discord.com/oauth2/authorize?client_id=1485587541129429052"]'
            ).count(),
            0,
        )
        self.assertGreater(page.locator('a[href="/terms"]').count(), 0)
        self.assertGreater(page.locator('a[href="/privacy"]').count(), 0)
        page.locator("[data-theme-select]").select_option("dark")
        self.assertEqual(page.locator("html").get_attribute("data-theme"), "dark")
        page.set_viewport_size({"width": 390, "height": 844})
        self.assertFalse(
            page.evaluate("document.documentElement.scrollWidth > window.innerWidth")
        )
        page.route(
            self.url + "/login",
            lambda route: route.fulfill(
                body="Discord sign-in started", content_type="text/plain"
            ),
        )
        with page.expect_request(lambda request: "/login" in request.url):
            page.locator('a[href="/login"]').first.click(no_wait_after=True)

    def test_welcome_preview_and_all_fields(self):
        self.go("welcome")
        content = self.page.locator(
            '[data-module="welcome"][data-path="welcome.content"]'
        )
        content.fill("Hello {user}, welcome to {server}!")
        self.assertIn("The Workshop", self.page.locator("#page-content").inner_text())
        paths = set(
            self.page.locator('[data-module="welcome"][data-path]').evaluate_all(
                "elements => elements.map(element => element.dataset.path)"
            )
        )
        expected = {
            f"welcome.{key}" for key in DEFAULT_SETTINGS["welcome"] if key != "embed"
        }
        expected.update(
            f"welcome.embed.{key}" for key in DEFAULT_SETTINGS["welcome"]["embed"]
        )
        self.assertTrue(expected.issubset(paths), expected - paths)
        self.assertEqual(self.errors, [])

    def test_server_picker_lists_memberships_and_separates_manage_from_invite(self):
        self.page.goto(self.url + "/servers")
        self.page.locator(".server-card").first.wait_for()
        self.assertEqual(self.page.locator(".server-card").count(), 4)
        manage = self.page.locator('[data-manage-guild="1"]')
        self.assertEqual(manage.get_attribute("href"), "/dashboard?guild_id=1")
        invite = self.page.locator('[data-invite-guild="3"]')
        invite_url = urlsplit(invite.get_attribute("href"))
        self.assertEqual(
            invite_url.scheme + "://" + invite_url.netloc + invite_url.path,
            "https://discord.com/oauth2/authorize",
        )
        self.assertEqual(
            parse_qs(invite_url.query)["client_id"], ["1485587541129429052"]
        )
        self.assertEqual(parse_qs(invite_url.query)["guild_id"], ["3"])
        self.assertEqual(self.page.locator(".server-card [disabled]").count(), 2)
        self.assertEqual(self.page.locator('[data-manage-guild="4"]').count(), 0)
        self.assertEqual(self.page.locator('[data-invite-guild="5"]').count(), 0)
        self.page.locator("#servers-search").fill("New community")
        self.assertEqual(self.page.locator(".server-card").count(), 1)
        self.page.locator("#servers-search").fill("")
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.assertFalse(
            self.page.evaluate("document.documentElement.scrollWidth > innerWidth")
        )
        self.page.locator('[data-server-filter="manage"]').click()
        self.assertEqual(self.page.locator(".server-card").count(), 1)
        self.page.locator('[data-manage-guild="1"]').click()
        self.page.wait_for_url(self.url + "/dashboard?guild_id=1")
        self.page.locator("#switch-servers").wait_for()
        self.assertEqual(self.errors, [])

    def test_server_selection_is_explicit_and_community_precedes_security(self):
        nav = self.page.locator("#navigation").inner_text()
        self.assertLess(nav.index("COMMUNITY"), nav.index("SECURITY"))
        self.assertEqual(
            self.page.locator("#switch-servers").get_attribute("href"), "/servers"
        )
        self.page.locator("#guild-select").select_option("2")
        self.page.wait_for_url(self.url + "/dashboard?guild_id=2")
        self.page.goto(self.url + "/dashboard")
        self.page.wait_for_url(self.url + "/servers")
        self.page.locator(".server-card").first.wait_for()
        self.assertEqual(self.errors, [])

    def test_security_setup_contains_recovery_actions(self):
        self.go("setup")
        self.page.locator('[data-action="recover-member"]').wait_for()
        self.assertEqual(
            self.page.locator('[data-module="security"][data-path="enabled"]').count(),
            1,
        )
        self.assertEqual(self.page.locator('[data-action="setup-security"]').count(), 1)
        self.assertEqual(
            self.page.locator('[data-action="repair-security"]').count(), 1
        )
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator('[data-action="recover-member"]').click()
        self.page.locator("#security-recovery").get_by_text(
            "No members need attention in this list."
        ).wait_for()
        self.assertTrue(
            self.actions[0][0].endswith("/members/1234567890123456789/release")
        )
        self.assertEqual(self.errors, [])

    def test_ticket_transcript_settings_export_and_delete(self):
        self.go("tickets")
        self.page.locator('[data-action="add-ticket"]').first.click()
        self.page.locator(
            '[data-module="tickets"][data-path="0.transcript_retention_days"]'
        ).fill("14")
        self.assertTrue(
            self.page.locator(
                '[data-module="tickets"][data-path="0.transcript_enabled"]'
            ).is_checked()
        )
        self.page.locator("#save-button").click()
        self.page.locator("#save-bar").wait_for(state="hidden")
        self.assertEqual(
            self.writes[0][1]["panels"][0]["transcript_retention_days"], 14
        )
        self.page.locator("#transcript-channel").select_option("10")
        self.page.locator('[data-action="export-transcript"]').click()
        self.page.locator("[data-transcript-download]").wait_for()
        self.assertTrue(
            self.page.locator("[data-transcript-download]")
            .get_attribute("href")
            .endswith("/transcripts/archive-1/download")
        )
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator('[data-action="delete-transcript"]').click()
        self.page.locator("[data-transcript-download]").wait_for(state="detached")
        self.assertEqual(len(self.actions), 2)
        self.assertEqual(self.errors, [])

    def test_fresh_base_setup_is_one_click_and_does_not_require_verification(self):
        self.go("setup")
        self.assertEqual(
            self.page.locator(
                '[data-module="security"][data-path="unverified_role"]'
            ).count(),
            0,
        )
        self.assertEqual(
            self.page.locator(
                '[data-module="security"][data-path="verified_role"]'
            ).count(),
            0,
        )
        self.assertEqual(
            self.page.locator(
                '[data-module="security"][data-path="verification_channel"]'
            ).count(),
            0,
        )
        setup = self.page.locator('[data-action="setup-security"]')
        self.assertTrue(setup.is_enabled())
        setup.click()
        self.page.locator("#base-protection-setup .badge").get_by_text(
            "Base ready"
        ).wait_for()
        self.assertTrue(self.actions[0][0].endswith("/security/setup"))
        self.assertEqual(self.actions[0][1], {})
        self.assertEqual(self.writes, [])
        settings = self.values["security"]["settings"]
        self.assertFalse(settings["verification"])
        self.assertIsNone(settings["unverified_role"])
        self.assertIsNone(settings["verified_role"])
        self.assertIsNone(settings["verification_channel"])
        checks = self.page.locator("#base-protection-readiness")
        self.assertNotIn("Unverified role", checks.inner_text())
        self.assertNotIn("Verified role", checks.inner_text())
        self.assertNotIn("Verification channel", checks.inner_text())
        self.assertIn("Ready", checks.inner_text())
        self.go("overview")
        self.assertEqual(
            self.page.locator(".setup-item").first.locator(".step-number.done").count(),
            1,
        )
        self.assertEqual(self.errors, [])

    def test_base_setup_keeps_other_security_and_welcome_drafts(self):
        self.go("antinuke")
        self.page.locator('[data-module="security"][data-path="nuke_limit"]').fill("8")
        self.go("welcome")
        content = self.page.locator(
            '[data-module="welcome"][data-path="welcome.content"]'
        )
        content.fill("A draft welcome that should survive setup.")
        self.go("setup")
        self.assertTrue(
            self.page.locator('[data-action="setup-security"]').is_enabled()
        )
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator('[data-action="setup-security"]').click()
        self.page.locator("#base-protection-setup .badge").get_by_text(
            "Base ready"
        ).wait_for()
        self.go("antinuke")
        self.assertEqual(
            self.page.locator(
                '[data-module="security"][data-path="nuke_limit"]'
            ).input_value(),
            "8",
        )
        self.assertTrue(self.page.locator("#save-bar").is_visible())
        self.go("welcome")
        self.assertEqual(
            content.input_value(), "A draft welcome that should survive setup."
        )
        self.assertTrue(self.page.locator("#save-bar").is_visible())
        self.assertEqual(self.writes, [])
        self.assertEqual(self.errors, [])

    def test_verification_setup_creates_channel_when_selection_is_blank(self):
        self.go("setup")
        self.page.locator('[data-action="setup-security"]').click()
        self.page.locator("#base-protection-setup .badge").get_by_text(
            "Base ready"
        ).wait_for()
        self.go("verification")
        channel = self.page.locator(
            '[data-module="security"][data-path="verification_channel"]'
        )
        self.assertEqual(channel.input_value(), "")
        self.assertEqual(
            channel.locator('option[value=""]').inner_text(),
            "Create a verification channel automatically",
        )
        setup = self.page.get_by_role("button", name="Set up verification", exact=True)
        self.assertTrue(setup.is_enabled())
        self.page.once("dialog", lambda dialog: dialog.accept())
        setup.click()
        self.page.locator("#verification-readiness .badge").get_by_text(
            "Ready"
        ).wait_for()
        settings = self.values["security"]["settings"]
        self.assertTrue(settings["verification"])
        self.assertEqual(settings["verification_channel"], "12")
        self.assertIsNotNone(settings["unverified_role"])
        self.assertIsNotNone(settings["verified_role"])
        self.assertEqual(channel.input_value(), "12")
        self.assertEqual(
            channel.locator("option:checked").inner_text(), "#verification"
        )
        self.assertTrue(self.actions[1][0].endswith("/security/panel"))
        self.assertEqual(self.actions[1][1], {})
        self.assertEqual(self.writes, [])
        self.assertEqual(self.errors, [])

    def test_verification_is_independent_opt_in_without_manual_role_selection(self):
        self.go("setup")
        self.page.locator('[data-action="setup-security"]').click()
        self.page.locator("#base-protection-setup .badge").get_by_text(
            "Base ready"
        ).wait_for()
        self.go("verification")
        self.assertIn(
            "Not enabled", self.page.locator("#verification-readiness").inner_text()
        )
        self.assertNotIn(
            "Needs repair", self.page.locator("#verification-readiness").inner_text()
        )
        self.page.locator(
            '[data-module="security"][data-path="verification_channel"]'
        ).select_option("10")
        post = self.page.locator('[data-action="post-verification"]')
        self.assertTrue(post.is_enabled())
        self.page.once("dialog", lambda dialog: dialog.accept())
        post.click()
        self.page.locator("#verification-readiness .badge").get_by_text(
            "Ready"
        ).wait_for()
        self.assertTrue(self.values["security"]["settings"]["verification"])
        self.assertTrue(self.actions[1][0].endswith("/security/panel"))
        self.assertEqual(self.actions[1][1], {"channel_id": "10"})
        self.assertEqual(self.writes, [])
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
