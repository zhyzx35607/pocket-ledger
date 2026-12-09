"""共享活动的精确分摊、结清和本地重开冒烟。"""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from pocket_ledger.shared_expenses import SharedExpenseStore, split_equally


class SharedExpensesSmokeTest(unittest.TestCase):
    def test_cents_settlement_restart_edit_and_personal_ledger_separation(self):
        self.assertEqual(split_equally(1001, ["a", "b", "c", "d"]), {
            "a": 251, "b": 250, "c": 250, "d": 250,
        })
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "账本.sqlite3"
            store = SharedExpenseStore(path)
            activity = store.create_activity("周末旅行", ["安安", "贝贝", "晨晨", "冬冬"])
            members = activity["members"]
            a, b, c, d = [member["id"] for member in members]

            activity = store.add_expense(activity["id"], "民宿", a, 1001, participants=[a, b, c, d])
            activity = store.add_expense(activity["id"], "晚餐", b, 750, shares={a: 100, b: 200, c: 250, d: 200})
            activity = store.add_expense(activity["id"], "门票", c, 367, participants=[a, b, c, d])
            self.assertEqual(sum(row["net_cents"] for row in activity["balances"]), 0)
            self.assertEqual(sum(row["paid_cents"] for row in activity["balances"]), 2118)
            self.assertEqual(sum(row["owed_cents"] for row in activity["balances"]), 2118)
            self.assertTrue(activity["transfers"])

            while activity["transfers"]:
                activity = store.mark_transfer_settled(activity["id"], activity["transfers"][0]["id"])
            self.assertTrue(activity["all_settled"])
            self.assertEqual(len(activity["settled_transfers"]), 3)

            reopened = SharedExpenseStore(path).get_activity(activity["id"])
            self.assertTrue(reopened["all_settled"])
            self.assertEqual(reopened["settled_transfers"], activity["settled_transfers"])
            self.assertIn("全部结清", SharedExpenseStore(path).share_text(activity["id"]))

            edited = store.update_expense(
                activity["id"], reopened["expenses"][0]["id"], "民宿改价", a, 1101,
                participants=[a, b, c, d],
            )
            self.assertEqual(edited["settled_transfers"], [])
            self.assertFalse(edited["all_settled"])
            self.assertEqual(sum(row["net_cents"] for row in edited["balances"]), 0)
            with sqlite3.connect(path) as db:
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("shared_expense_activities", tables)
            self.assertNotIn("transactions", tables)


if __name__ == "__main__":
    unittest.main()
