"""储蓄目标金额、月度存入汇总和重开后的持久化验证。"""

import tempfile
import unittest
from pathlib import Path

from pocket_ledger.account_transfers import Ledger as AccountLedger
from pocket_ledger.savings_goals import SavingsGoalStore


class SavingsGoalsTest(unittest.TestCase):
    def test_linked_account_transactions_update_monthly_progress_and_survive_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "账本.sqlite3"
            ledger = AccountLedger(path)
            account = ledger.create_account("旅行储蓄", 10_000)
            store = SavingsGoalStore(path)
            goal = store.create_goal("应急备用金", 100_000, "2027-12-31", account["id"])
            goal_id = goal["id"]
            self.assertEqual(goal["deposited_cents"], 10_000)

            ledger.add_transaction("2026-12-10", "工资结余存入", 25_000, "储蓄", account["id"])
            december = store.get_goal(goal_id)
            self.assertEqual(december["deposited_cents"], 35_000)
            self.assertEqual(december["remaining_cents"], 65_000)
            self.assertEqual(december["progress"], 0.35)

            ledger.add_transaction("2027-01-05", "年终奖金存入", 15_000, "储蓄", account["id"])

            reopened = SavingsGoalStore(path)
            persisted = reopened.get_goal(goal_id)
            self.assertEqual(persisted["account_id"], account["id"])
            self.assertEqual(persisted["deposited_cents"], 50_000)
            self.assertEqual(persisted["remaining_cents"], 50_000)
            self.assertEqual(persisted["progress"], 0.5)
            self.assertEqual(
                reopened.monthly_summary(goal_id),
                [
                    {
                        "month": "2026-12", "amount_cents": 25_000, "count": 1,
                        "balance_cents": 35_000, "deposited_cents": 35_000,
                        "remaining_cents": 65_000, "progress": 0.35,
                    },
                    {
                        "month": "2027-01", "amount_cents": 15_000, "count": 1,
                        "balance_cents": 50_000, "deposited_cents": 50_000,
                        "remaining_cents": 50_000, "progress": 0.5,
                    },
                ],
            )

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
            self.assertEqual(store.monthly_summary(goal_id), [{
                "month": "2027-01", "amount_cents": 20_000, "count": 1,
                "balance_cents": 20_000, "deposited_cents": 20_000,
                "remaining_cents": 100_000, "progress": 1 / 6,
            }])
            with self.assertRaisesRegex(ValueError, "已归档"):
                store.add_deposit(goal_id, 100)

    def test_explicit_completion_is_persisted_without_changing_saved_amount(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "账本.sqlite3"
            store = SavingsGoalStore(path)
            goal = store.create_goal("应急备用金", 100_000)
            goal_id = goal["id"]
            store.add_deposit(goal_id, 20_000, "2027-01-15")

            completed = store.complete_goal(goal_id)
            self.assertTrue(completed["completed"])
            self.assertEqual(completed["deposited_cents"], 20_000)
            self.assertEqual(completed["remaining_cents"], 80_000)
            self.assertEqual(completed["progress"], 0.2)

            reopened = SavingsGoalStore(path)
            persisted = reopened.get_goal(goal_id)
            self.assertTrue(persisted["completed"])
            self.assertEqual(persisted["deposited_cents"], 20_000)
            self.assertEqual(len(reopened.list_deposits(goal_id)), 1)

    def test_delete_goal_removes_goal_and_its_deposit_history(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SavingsGoalStore(Path(directory) / "账本.sqlite3")
            goal = store.create_goal("已取消计划", 100_000)
            goal_id = goal["id"]
            store.add_deposit(goal_id, 20_000, "2027-01-15")

            store.delete_goal(goal_id)

            self.assertIsNone(store.get_goal(goal_id))
            self.assertNotIn(goal_id, [item["id"] for item in store.list_goals()])
            with self.assertRaisesRegex(ValueError, "找不到"):
                store.list_deposits(goal_id)


if __name__ == "__main__":
    unittest.main()
