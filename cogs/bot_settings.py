import copy
import hashlib
import json
import os
import re
from pathlib import Path

from cogs.json_store import JsonDocumentStore
from cogs.welcome_settings import SettingsConflict

DEFAULTS = {
    "general": {"command_prefix": "ss!", "activity": "ss!help | /help"},
    "economy": {
        "enabled": True,
        "starting_balance": 1000,
        "daily_cooldown": 86400,
        "daily_reward": 100,
        "daily_streak_bonus": 25,
        "daily_streak_max": 7,
        "work_cooldown": 3600,
        "work_reward_min": 40,
        "work_reward_max": 120,
        "max_amount": 1000000,
    },
    "messages": {"enabled": True, "ignored_channels": [], "ignored_roles": []},
}

LIMITS = {
    "starting_balance": (0, 1000000000),
    "daily_cooldown": (1, 2592000),
    "daily_reward": (1, 1000000),
    "daily_streak_bonus": (0, 1000000),
    "daily_streak_max": (1, 365),
    "work_cooldown": (1, 2592000),
    "work_reward_min": (1, 1000000),
    "work_reward_max": (1, 1000000),
    "max_amount": (1, 1000000),
}

_SNOWFLAKE = re.compile(r"[1-9][0-9]{0,19}\Z")


def revision(settings):
    serialized = json.dumps(settings, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode()).hexdigest()


def validate_settings(payload):
    if not isinstance(payload, dict) or set(payload) != set(DEFAULTS):
        raise ValueError("Provide general, economy, and messages settings.")
    settings = copy.deepcopy(payload)
    for section, defaults in DEFAULTS.items():
        if not isinstance(settings[section], dict) or set(settings[section]) != set(
            defaults
        ):
            raise ValueError(f"Invalid {section} settings fields.")
    general = settings["general"]
    prefix = general["command_prefix"]
    if (
        not isinstance(prefix, str)
        or not 1 <= len(prefix) <= 16
        or any(character.isspace() for character in prefix)
    ):
        raise ValueError(
            "The command prefix must contain 1 to 16 characters without spaces."
        )
    if any(ord(character) < 32 or ord(character) == 127 for character in prefix):
        raise ValueError("The command prefix contains unsupported characters.")
    activity = general["activity"]
    if (
        not isinstance(activity, str)
        or len(activity) > 128
        or any(ord(character) < 32 for character in activity)
    ):
        raise ValueError("The bot activity must be text with at most 128 characters.")
    for section in ("economy", "messages"):
        if type(settings[section]["enabled"]) is not bool:
            raise ValueError(f"{section.title()} enabled must be true or false.")
    economy = settings["economy"]
    for key, (minimum, maximum) in LIMITS.items():
        value = economy[key]
        if type(value) is not int or not minimum <= value <= maximum:
            raise ValueError(
                f"{key.replace('_', ' ').title()} must be a whole number from {minimum:,} to {maximum:,}."
            )
    if economy["work_reward_min"] > economy["work_reward_max"]:
        raise ValueError(
            "The minimum work reward cannot exceed the maximum work reward."
        )
    if economy["work_reward_max"] > economy["max_amount"]:
        raise ValueError("The maximum work reward cannot exceed the transaction limit.")
    for key in ("ignored_channels", "ignored_roles"):
        values = settings["messages"][key]
        if not isinstance(values, list) or len(values) > 100:
            raise ValueError(
                f"{key.replace('_', ' ').title()} must be a list of at most 100 IDs."
            )
        if any(
            not isinstance(value, str)
            or not _SNOWFLAKE.fullmatch(value)
            or int(value) >= 2**64
            for value in values
        ):
            raise ValueError(
                f"{key.replace('_', ' ').title()} must contain Discord IDs as strings."
            )
        settings["messages"][key] = list(dict.fromkeys(values))
    return settings


class BotSettingsStore:
    def __init__(self, path=None):
        path = (
            path
            or os.getenv("SS_BOT_SETTINGS_DATABASE")
            or Path(__file__).resolve().parents[1] / "data" / "bot.json"
        )
        self.database = JsonDocumentStore(path, {"bot_settings": {}, "bot_global": {}})

    @staticmethod
    def _settings(document, guild_id):
        settings = copy.deepcopy(DEFAULTS)
        saved = document["bot_settings"].get(str(guild_id), {})
        for section in settings:
            settings[section].update(saved.get(section, {}))
        settings["general"]["activity"] = document["bot_global"].get(
            "activity", DEFAULTS["general"]["activity"]
        )
        return validate_settings(settings)

    def get(self, guild_id):
        with self.database.document() as document:
            settings = self._settings(document, guild_id)
        return {"settings": settings, "revision": revision(settings)}

    def save(self, guild_id, payload, expected_revision):
        settings = validate_settings(payload)
        with self.database.document(write=True) as document:
            current = self._settings(document, guild_id)
            if not isinstance(expected_revision, str) or expected_revision != revision(
                current
            ):
                raise SettingsConflict(
                    "These settings changed elsewhere. Reload the latest settings before saving."
                )
            saved = copy.deepcopy(settings)
            activity = saved["general"].pop("activity")
            document["bot_settings"][str(guild_id)] = saved
            document["bot_global"]["activity"] = activity
        return {"settings": settings, "revision": revision(settings)}

    def activity(self):
        with self.database.document() as document:
            return document["bot_global"].get(
                "activity", DEFAULTS["general"]["activity"]
            )

    def close(self):
        self.database.close()
