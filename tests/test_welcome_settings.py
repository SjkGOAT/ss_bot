import copy
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from cogs.welcome_settings import (
    DEFAULT_SETTINGS,
    SettingsConflict,
    WelcomeSettingsStore,
    build_message,
    render_template,
)


class WelcomeSettingsTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.store = WelcomeSettingsStore(self.root)

    def tearDown(self):
        self.directory.cleanup()

    def test_defaults_are_disabled_and_independent(self):
        first = self.store.get(1)
        self.assertFalse(first["welcome"]["enabled"])
        self.assertFalse(first["leave"]["enabled"])
        first["welcome"]["role_ids"].append("123")
        self.assertEqual(self.store.get(1)["welcome"]["role_ids"], [])

    def test_legacy_channel_migrates_without_erasing_other_configuration(self):
        path = self.root / "1.json"
        path.write_text(
            json.dumps({"welcome_channel": 123, "moderation": {"enabled": True}})
        )
        settings = self.store.get(1)
        self.assertEqual(settings["welcome"]["channel_id"], "123")
        self.assertTrue(settings["welcome"]["enabled"])
        settings["leave"]["content"] = "Goodbye {display_name}."
        saved = self.store.save(1, settings, settings["revision"])
        self.assertEqual(WelcomeSettingsStore(self.root).get(1), saved)
        self.assertEqual(json.loads(path.read_text())["moderation"], {"enabled": True})

    def test_independent_instances_observe_changes_without_restart(self):
        other = WelcomeSettingsStore(self.root)
        settings = self.store.get(1)
        settings["welcome"]["content"] = "Hello {user_name}!"
        saved = self.store.save(1, settings, settings["revision"])
        self.assertEqual(other.get(1), saved)
        self.assertNotEqual(other.get(2)["welcome"]["content"], "Hello {user_name}!")

    def test_stale_save_does_not_overwrite_newer_edits(self):
        initial = self.store.get(1)
        newer = copy.deepcopy(initial)
        newer["welcome"]["content"] = "A newer message."
        self.store.save(1, newer, initial["revision"])
        initial["leave"]["content"] = "A stale edit."
        with self.assertRaises(SettingsConflict):
            self.store.save(1, initial, initial["revision"])
        self.assertEqual(self.store.get(1)["welcome"]["content"], "A newer message.")

    def test_simultaneous_saves_only_allow_one_revision_winner(self):
        initial = self.store.get(1)

        def save(index):
            candidate = copy.deepcopy(initial)
            candidate["welcome"]["content"] = f"Message {index}"
            try:
                WelcomeSettingsStore(self.root).save(1, candidate, initial["revision"])
                return True
            except SettingsConflict:
                return False

        with ThreadPoolExecutor(max_workers=8) as executor:
            self.assertEqual(sum(executor.map(save, range(8))), 1)

    def test_invalid_settings_never_replace_saved_document(self):
        initial = self.store.get(1)
        for changes in (
            {"enabled": "yes"},
            {"delete_after": -1},
            {"delete_after": True},
            {"content": "x" * 2001},
            {"channel_id": "../secrets"},
            {
                "embed": {
                    **initial["welcome"]["embed"],
                    "image_url": "javascript:alert(1)",
                }
            },
        ):
            with self.subTest(changes=changes):
                candidate = copy.deepcopy(initial)
                candidate["welcome"].update(changes)
                with self.assertRaises(ValueError):
                    self.store.save(1, candidate, initial["revision"])
                self.assertEqual(self.store.get(1), initial)

    def test_guild_id_cannot_escape_config_directory(self):
        for guild_id in ("../other", "a/b", "-1"):
            with self.subTest(guild_id=guild_id), self.assertRaises(ValueError):
                self.store.get(guild_id)


class WelcomeRenderingTests(unittest.TestCase):
    def setUp(self):
        self.member = SimpleNamespace(
            id=123,
            name="alex",
            display_name="Alex {server}",
            mention="<@123>",
            display_avatar=SimpleNamespace(url="https://cdn.example.com/avatar.png"),
            guild=SimpleNamespace(name="The Workshop", member_count=42, icon=None),
        )

    def test_template_values_are_substituted_once(self):
        rendered = render_template(
            "{display_name} joined {server} as #{member_count}", self.member
        )
        self.assertEqual(rendered, "Alex {server} joined The Workshop as #42")

    def test_mentions_only_allow_the_target_member(self):
        settings = copy.deepcopy(DEFAULT_SETTINGS["welcome"])
        settings["content"] = "@everyone {user} <@999>"
        settings["mention_user"] = True
        message = build_message(settings, self.member)
        mentions = message["allowed_mentions"].to_dict()
        self.assertEqual(mentions.get("users"), [123])
        self.assertNotIn("everyone", mentions.get("parse", []))
        self.assertNotIn("roles", mentions.get("parse", []))
        settings["mention_user"] = False
        self.assertNotIn(
            "users",
            build_message(settings, self.member)["allowed_mentions"]
            .to_dict()
            .get("parse", []),
        )

    def test_rendered_message_obeys_discord_limits(self):
        settings = copy.deepcopy(DEFAULT_SETTINGS["welcome"])
        self.member.display_name = "A" * 32
        settings["content"] = "{display_name}" * 140
        with self.assertRaisesRegex(ValueError, "2000"):
            build_message(settings, self.member)

    def test_embed_content_and_avatar_use_same_renderer(self):
        settings = copy.deepcopy(DEFAULT_SETTINGS["welcome"])
        settings["embed"].update(
            enabled=True, title="Hello {user_name}", thumbnail="avatar"
        )
        message = build_message(settings, self.member)
        self.assertEqual(message["embed"].title, "Hello alex")
        self.assertEqual(message["embed"].thumbnail.url, self.member.display_avatar.url)


if __name__ == "__main__":
    unittest.main()
