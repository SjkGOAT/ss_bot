import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from cogs.tickets import DEFAULT_PANEL, Ticket, normalize_panel, valid_channel_template


class TicketConfigurationTests(unittest.TestCase):
    def test_older_panel_configurations_receive_defaults(self):
        panel = normalize_panel({"title": "Billing", "staff_role_ids": None})
        self.assertEqual(panel["title"], "Billing")
        self.assertEqual(panel["button_label"], DEFAULT_PANEL["button_label"])
        self.assertEqual(panel["staff_role_ids"], [])
        self.assertEqual(panel["open_ping_role_ids"], [])

    def test_channel_name_templates_only_allow_documented_fields(self):
        self.assertTrue(valid_channel_template("help-{number}-{user}"))
        self.assertFalse(valid_channel_template("help-{unknown}"))
        self.assertFalse(valid_channel_template("help-{number"))


class TicketStoreTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {"TICKETS_JSON_DATABASE": ":memory:"})
        self.environment.start()
        self.cog = Ticket(SimpleNamespace())

    def tearDown(self):
        self.cog.ticket_store.close()
        self.environment.stop()

    def test_open_ticket_count_respects_owner_panel_and_status(self):
        user = SimpleNamespace(id=10)
        guild = SimpleNamespace(id=1)
        with self.cog.ticket_store.document(write=True) as document:
            state = self.cog._guild_state(document, guild.id)
            state["tickets"] = {
                "100": {"user_id": 10, "panel_serial": 1, "status": "open"},
                "101": {"user_id": 10, "panel_serial": 1, "status": "close_requested"},
                "102": {"user_id": 10, "panel_serial": 1, "status": "closed"},
                "103": {"user_id": 10, "panel_serial": 2, "status": "open"},
                "104": {"user_id": 20, "panel_serial": 1, "status": "open"},
            }

        self.assertEqual(self.cog.count_open_tickets(user, guild, 1), 2)
        self.assertEqual(self.cog.count_open_tickets(user, guild, 2), 1)

    def test_ticket_settings_survive_panel_removal_via_snapshot(self):
        saved = {**DEFAULT_PANEL, "title": "Old support team", "staff_role_ids": [22]}
        with self.cog.ticket_store.document(write=True) as document:
            state = self.cog._guild_state(document, 1)
            state["tickets"]["100"] = {"panel_serial": 5, "panel_snapshot": saved}

        panel = self.cog._ticket_panel(1, {"panel_serial": 5, "panel_snapshot": saved})
        self.assertEqual(panel["title"], "Old support team")
        self.assertEqual(panel["staff_role_ids"], [22])


if __name__ == "__main__":
    unittest.main()
