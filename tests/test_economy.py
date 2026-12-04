import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from cogs.economy import EconomyDatabase


class EconomyDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "economy.json"
        self.database = EconomyDatabase(self.path)

    def tearDown(self):
        self.database.closed = True
        self.directory.cleanup()

    def test_starting_balance_survives_database_restart(self):
        self.assertEqual(self.database.get_account(1, 10)["wallet"], 1000)
        self.database.closed = True
        restarted = EconomyDatabase(self.path)
        try:
            self.assertEqual(restarted.get_account(1, 10)["wallet"], 1000)
        finally:
            restarted.closed = True

    def test_accounts_and_leaderboards_are_isolated_by_guild(self):
        self.database.get_account(1, 10)
        self.database.get_account(2, 10)
        self.database.transfer(1, 10, 11, 250, 1001, now=100)
        self.assertEqual(self.database.get_account(1, 10)["wallet"], 750)
        self.assertEqual(self.database.get_account(2, 10)["wallet"], 1000)
        self.assertEqual([row["user_id"] for row in self.database.leaderboard(1)], [11, 10])
        self.assertEqual([row["user_id"] for row in self.database.leaderboard(2)], [10])

    def test_transfer_is_atomic_and_rejects_insufficient_or_invalid_amounts(self):
        failed = self.database.transfer(1, 10, 11, 1001, 2001, now=100)
        self.assertEqual(failed["status"], "insufficient")
        self.assertEqual(self.database.get_account(1, 10)["wallet"], 1000)
        self.assertEqual([row["user_id"] for row in self.database.leaderboard(1)], [10])
        for amount in (0, -1, 1_000_001):
            self.assertEqual(self.database.transfer(1, 10, 11, amount, 2002 + abs(amount))["status"], "invalid")
        self.assertEqual(self.database.transfer(1, 10, 10, 1, 2004)["status"], "invalid")

    def test_duplicate_interaction_does_not_repeat_a_transfer(self):
        first = self.database.transfer(1, 10, 11, 250, 3001, now=100)
        duplicate = self.database.transfer(1, 10, 11, 250, 3001, now=101)
        self.assertEqual(first["status"], "transferred")
        self.assertEqual(duplicate["status"], "duplicate")
        self.assertEqual(self.database.get_account(1, 10)["wallet"], 750)
        self.assertEqual(self.database.get_account(1, 11)["wallet"], 1250)
        self.assertEqual(len(self.database.history(1, 10)), 1)

    def test_daily_cooldown_streak_and_missed_streak_reset(self):
        first = self.database.claim_daily(1, 10, 4001, now=1_700_000_000)
        blocked = self.database.claim_daily(1, 10, 4002, now=1_700_000_000 + 86_399)
        second = self.database.claim_daily(1, 10, 4003, now=1_700_000_000 + 86_400)
        reset = self.database.claim_daily(1, 10, 4004, now=1_700_000_000 + 86_400 + 172_801)
        self.assertEqual((first["status"], first["amount"], first["streak"]), ("claimed", 100, 1))
        self.assertEqual(blocked["status"], "cooldown")
        self.assertEqual((second["status"], second["amount"], second["streak"]), ("claimed", 125, 2))
        self.assertEqual((reset["status"], reset["amount"], reset["streak"]), ("claimed", 100, 1))
        self.assertEqual(reset["wallet"], 1325)

    def test_duplicate_daily_interaction_is_idempotent(self):
        first = self.database.claim_daily(1, 10, 5001, now=1_700_000_000)
        duplicate = self.database.claim_daily(1, 10, 5001, now=1_700_000_100)
        self.assertEqual(first["status"], "claimed")
        self.assertEqual(duplicate["status"], "duplicate")
        self.assertEqual(duplicate["wallet"], 1100)
        self.assertEqual(len(self.database.history(1, 10)), 1)

    def test_bank_deposit_and_withdraw_preserve_total_balance(self):
        deposited = self.database.move_funds(1, 10, 350, 6001, "deposit", now=100)
        withdrawn = self.database.move_funds(1, 10, 80, 6002, "withdraw", now=101)
        failed = self.database.move_funds(1, 10, 1000, 6003, "deposit", now=102)
        invalid = self.database.move_funds(1, 10, 10, 6004, "steal", now=102)
        self.assertEqual((deposited["wallet"], deposited["bank"]), (650, 350))
        self.assertEqual((withdrawn["wallet"], withdrawn["bank"]), (730, 270))
        self.assertEqual(failed["status"], "insufficient")
        self.assertEqual(invalid["status"], "invalid")
        account = self.database.get_account(1, 10)
        self.assertEqual(account["wallet"] + account["bank"], 1000)
        self.assertEqual([row["kind"] for row in self.database.history(1, 10)], ["withdraw", "deposit"])

    def test_transfer_history_and_leaderboard_include_recipient_balances(self):
        self.database.claim_daily(1, 10, 7001, now=100)
        self.database.transfer(1, 10, 11, 200, 7002, now=101)
        rows = self.database.leaderboard(1)
        self.assertEqual(rows[0]["user_id"], 11)
        self.assertEqual(rows[0]["total"], 1200)
        self.assertEqual(rows[1]["user_id"], 10)
        self.assertEqual(rows[1]["total"], 900)
        receiver_history = self.database.history(1, 11)
        self.assertEqual(len(receiver_history), 1)
        self.assertEqual(receiver_history[0]["actor_id"], 10)
        self.assertEqual(receiver_history[0]["target_id"], 11)
        self.assertEqual(receiver_history[0]["kind"], "transfer")

    def test_concurrent_daily_claims_award_once(self):
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(
                lambda interaction_id: self.database.claim_daily(
                    1, 10, interaction_id, now=1_700_000_000
                ),
                range(8001, 8009),
            ))
        self.assertEqual(sum(result["status"] == "claimed" for result in results), 1)
        self.assertEqual(sum(result["status"] == "cooldown" for result in results), 7)
        self.assertEqual(self.database.get_account(1, 10)["wallet"], 1100)
        self.assertEqual(len(self.database.history(1, 10)), 1)

    def test_concurrent_transfers_cannot_overspend(self):
        self.database.get_account(1, 10)
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(
                lambda item: self.database.transfer(1, 10, item[0], 700, item[1], now=100),
                ((11, 9001), (12, 9002)),
            ))
        self.assertEqual(sorted(result["status"] for result in results), ["insufficient", "transferred"])
        total = sum(row["total"] for row in self.database.leaderboard(1))
        self.assertEqual(total, 2000)
        self.assertEqual(self.database.get_account(1, 10)["wallet"], 300)
        self.assertEqual(len(self.database.history(1, 10)), 1)


if __name__ == "__main__":
    unittest.main()
