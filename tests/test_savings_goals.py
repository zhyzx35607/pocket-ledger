"""储蓄目标金额、月度存入汇总和重开后的持久化验证。"""

import tempfile
import unittest
from pathlib import Path

from pocket_ledger.savings_goals import SavingsGoalStore


class SavingsGoalsTest(unittest.TestCase):
    def test_deposits_monthly_progress_and_restart_persistence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "账本.sqlite3"
            store = SavingsGoalStore(path)
            goal = store.create_goal("应急备用金", 50_000, "2027-12-31")
            goal_id = goal["id"]

            store.add_deposit(goal_id, 2_500, "2027-02-01", "每月储蓄")
            store.add_deposit(goal_id, 10_000, "2027-02-28")
            store.add_deposit(goal_id, 5_000, "2027-03-03")

            reopened = SavingsGoalStore(path)
            persisted = reopened.get_goal(goal_id)
            self.assertEqual(persisted["deposited_cents"], 17_500)
            self.assertEqual(persisted["remaining_cents"], 32_500)
            self.assertAlmostEqual(persisted["progress"], 0.35)
            self.assertEqual(
                reopened.monthly_summary(goal_id),
                [
                    {"month": "2027-02", "amount_cents": 12_500, "count": 2},
                    {"month": "2027-03", "amount_cents": 5_000, "count": 1},
                ],
            )
            self.assertEqual(len(reopened.list_deposits(goal_id)), 3)

    def test_edit_archive_and_preserve_deposit_history(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SavingsGoalStore(Path(directory) / "账本.sqlite3")
            goal = store.create_goal("旅行", 100_000)
            goal_id = goal["id"]
            store.add_deposit(goal_id, 20_000, "2027-01-15")

            edited = store.edit_goal(
                goal_id, name="暑假旅行", target_cents=120_000, target_date="2027-08-01"
            )
            self.assertEqual(edited["name"], "暑假旅行")
            self.assertEqual(edited["target_cents"], 120_000)
            self.assertEqual(edited["deposited_cents"], 20_000)

            archived = store.archive_goal(goal_id)
            self.assertTrue(archived["archived"])
            self.assertEqual(store.list_goals(), [])
            self.assertEqual(store.list_goals(include_archived=True)[0]["id"], goal_id)
            self.assertEqual(len(store.list_deposits(goal_id)), 1)
            with self.assertRaisesRegex(ValueError, "已归档"):
                store.add_deposit(goal_id, 100)


if __name__ == "__main__":
    unittest.main()
