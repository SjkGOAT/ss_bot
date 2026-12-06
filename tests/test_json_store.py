import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from cogs.economy import EconomyDatabase
from cogs.security import SecurityStore


class JsonStoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "bot.json"

    def tearDown(self):
        self.directory.cleanup()

    def test_economy_and_security_share_json_without_overwriting_each_other(self):
        economy = EconomyDatabase(self.path)
        security = SecurityStore(self.path)
        try:
            economy.get_account(1, 10)
            security.set_state(1, "pending", 10, {"joined": 123})
            economy.close()
            security.close()

            reopened_economy = EconomyDatabase(self.path)
            reopened_security = SecurityStore(self.path)
            try:
                self.assertEqual(reopened_economy.get_account(1, 10)["wallet"], 1000)
                self.assertEqual(
                    reopened_security.get_state(1, "pending", 10), {"joined": 123}
                )
            finally:
                reopened_economy.close()
                reopened_security.close()

            with self.path.open(encoding="utf-8") as source:
                data = json.load(source)
            self.assertIn("economy_accounts", data)
            self.assertIn("security_state", data)
        finally:
            economy.close()
            security.close()

    def test_independent_instances_keep_concurrent_daily_claims_atomic(self):
        first = EconomyDatabase(self.path)
        second = EconomyDatabase(self.path)
        instances = (first, second)
        try:
            with ThreadPoolExecutor(max_workers=8) as executor:
                results = list(
                    executor.map(
                        lambda item: instances[item[0] % 2].claim_daily(
                            1, 10, item[0] + 100, now=1_700_000_000
                        ),
                        enumerate(range(8)),
                    )
                )
            self.assertEqual(
                sum(result["status"] == "claimed" for result in results), 1
            )
            self.assertEqual(first.get_account(1, 10)["wallet"], 1100)
        finally:
            first.close()
            second.close()


if __name__ == "__main__":
    unittest.main()
