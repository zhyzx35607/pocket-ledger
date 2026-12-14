"""验证报销跟踪 CLI 的已有收入关联和 CSV 导出。"""

import csv
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from pocket_ledger.store import Ledger


ROOT = Path(__file__).resolve().parents[1]


class ReimbursementCliTest(unittest.TestCase):
    def run_cli(self, db_path, *arguments):
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        return subprocess.run(
            [
                sys.executable, "-m", "pocket_ledger", "transaction", "reimbursement",
                *arguments, "--db", str(db_path),
            ],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
        )

    def test_multiple_reimbursements_allow_partial_and_full_links(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR", tempfile.gettempdir())) as folder:
            db_path = Path(folder) / "ledger.sqlite3"
            ledger = Ledger(db_path)
            first_expense = ledger.add_transaction("2026-12-10", "车站至客户处", -10000, "交通")
            second_expense = ledger.add_transaction("2026-12-11", "客户停车费", -5000, "交通")
            first_income = ledger.add_transaction("2026-12-12", "差旅报销第一笔", 1234, "收入")
            second_income = ledger.add_transaction("2026-12-13", "差旅报销尾款", 8766, "收入")
            third_income = ledger.add_transaction("2026-12-14", "停车费报销", 5000, "收入")
            excessive_income = ledger.add_transaction("2026-12-14", "超额报销", 5001, "收入")
            original_transactions = ledger.transactions()

            marked_first = self.run_cli(
                db_path, "mark", str(first_expense["id"]), "--purpose", "客户拜访"
            )
            self.assertEqual(marked_first.returncode, 0, marked_first.stderr)
            marked_second = self.run_cli(
                db_path, "mark", str(second_expense["id"]), "--purpose", "客户停车"
            )
            self.assertEqual(marked_second.returncode, 0, marked_second.stderr)

            pending = self.run_cli(db_path, "pending")
            self.assertIn("剩余 100.00 元", pending.stdout)
            self.assertIn("剩余 50.00 元", pending.stdout)

            first_link = self.run_cli(
                db_path, "link", str(first_expense["id"]), str(first_income["id"])
            )
            self.assertEqual(first_link.returncode, 0, first_link.stderr)
            self.assertIn("已回款 12.34 元", first_link.stdout)

            duplicate = self.run_cli(
                db_path, "link", str(first_expense["id"]), str(first_income["id"])
            )
            self.assertEqual(duplicate.returncode, 2)
            self.assertIn("已关联", duplicate.stderr)

            reused_income = self.run_cli(
                db_path, "link", str(second_expense["id"]), str(first_income["id"])
            )
            self.assertEqual(reused_income.returncode, 2)
            self.assertIn("已关联其他报销", reused_income.stderr)

            excessive = self.run_cli(
                db_path, "link", str(second_expense["id"]), str(excessive_income["id"])
            )
            self.assertEqual(excessive.returncode, 2)
            self.assertIn("累计报销金额", excessive.stderr)

            reopened = Ledger(db_path)
            first_record = reopened.list_reimbursements(first_expense["id"])[0]
            self.assertEqual(first_record["linked_amount_cents"], 1234)
            self.assertEqual(first_record["remaining_amount_cents"], 8766)
            self.assertEqual(first_record["status"], "pending")

            first_settlement = self.run_cli(
                db_path, "link", str(first_expense["id"]), str(second_income["id"])
            )
            self.assertEqual(first_settlement.returncode, 0, first_settlement.stderr)
            self.assertIn("剩余 0.00 元", first_settlement.stdout)
            second_settlement = self.run_cli(
                db_path, "link", str(second_expense["id"]), str(third_income["id"])
            )
            self.assertEqual(second_settlement.returncode, 0, second_settlement.stderr)
            self.assertIn("剩余 0.00 元", second_settlement.stdout)
            self.assertEqual(self.run_cli(db_path, "pending").stdout, "暂无待回款报销支出\n")

            settled = reopened.list_reimbursements()
            settled_by_id = {record["expense_id"]: record for record in settled}
            self.assertEqual(settled_by_id[first_expense["id"]]["status"], "complete")
            self.assertEqual(settled_by_id[first_expense["id"]]["remaining_amount_cents"], 0)
            self.assertEqual(settled_by_id[second_expense["id"]]["status"], "complete")
            self.assertEqual(settled_by_id[second_expense["id"]]["remaining_amount_cents"], 0)
            self.assertEqual(ledger.transactions(), original_transactions)

            destination = Path(folder) / "reports" / "reimbursements.csv"
            exported = self.run_cli(db_path, "export", str(destination))
            self.assertEqual(exported.returncode, 0, exported.stderr)
            with destination.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.reader(stream))
            self.assertEqual(
                rows[0],
                ["原支出编号", "日期", "原交易", "用途", "垫付金额", "已回款", "剩余金额", "回款交易编号"],
            )
            exported_by_id = {row[0]: row for row in rows[1:]}
            self.assertEqual(
                exported_by_id[str(first_expense["id"])],
                [str(first_expense["id"]), "2026-12-10", "车站至客户处", "客户拜访", "100.00", "100.00", "0.00", f"{first_income['id']},{second_income['id']}"],
            )
            self.assertEqual(
                exported_by_id[str(second_expense["id"])],
                [str(second_expense["id"]), "2026-12-11", "客户停车费", "客户停车", "50.00", "50.00", "0.00", str(third_income["id"])],
            )
            self.assertEqual(settled_by_id[first_expense["id"]]["expense_category"], "交通")


if __name__ == "__main__":
    unittest.main()
