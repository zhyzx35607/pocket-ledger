import csv
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pocket_ledger.account_transfers.service import Ledger as AccountLedger
from pocket_ledger.store import Ledger


class LedgerWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.root = Path(self.temp_dir.name)
        self.ledger = Ledger(self.root / "ledger.sqlite3")

    def tearDown(self):
        self.temp_dir.cleanup()

    def write_csv(self, name, rows):
        path = self.root / name
        with path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            writer.writerow(["日期", "摘要", "金额", "分类"])
            writer.writerows(rows)
        return path

    def test_import_deduplication_validation_rules_and_budget_summary(self):
        self.ledger.add_rule("咖啡", "餐饮")
        csv_path = self.write_csv(
            "may.csv",
            [
                ["2026-05-01", "咖啡店", "-28.50", ""],
                ["2026-05-02", "工资", "8000.00", "收入"],
                ["2026-05-03", "咖啡店", "-11.50", ""],
            ],
        )

        first = self.ledger.import_csv(csv_path)
        second = self.ledger.import_csv(csv_path)
        self.assertEqual((first["imported"], first["duplicates"]), (3, 0))
        self.assertEqual((second["imported"], second["duplicates"]), (0, 3))
        self.assertEqual(first["errors"], [])

        may = self.ledger.summary("2026-05")
        self.assertEqual((may["income"], may["expenses"], may["net"]), (8000, 40, 7960))
        food = next(item for item in may["categories"] if item["category"] == "餐饮")
        self.assertEqual(food["expenses"], 40)

        self.ledger.set_budget("2026-05", "餐饮", 100)
        budget = next(item for item in self.ledger.budgets("2026-05") if item["category"] == "餐饮")
        self.assertEqual(budget["amount"], 100)
        self.assertEqual(budget["spent"], 40)
        self.assertAlmostEqual(budget["progress"], 0.4)

        transactions = self.ledger.transactions(month="2026-05")
        coffee = next(item for item in transactions if item["description"] == "咖啡店")
        self.ledger.set_category(coffee["id"], "零食")
        revised = self.ledger.transactions(month="2026-05", category="零食")
        self.assertEqual(len(revised), 1)
        self.assertEqual(revised[0]["category"], "零食")

        invalid = self.write_csv(
            "invalid.csv",
            [
                ["不是日期", "便利店", "-4.20", ""],
                ["2026-05-06", "便利店", "很多", ""],
            ],
        )
        report = self.ledger.import_csv(invalid)
        self.assertEqual(report["imported"], 0)
        self.assertEqual(len(report["errors"]), 2)
        self.assertIn("日期", " ".join(report["errors"]))
        self.assertIn("金额", " ".join(report["errors"]))

    def test_cli_import_generates_monthly_summary(self):
        csv_path = self.write_csv(
            "may.csv",
            [
                ["2026-05-01", "房租", "-2800.00", "住房"],
                ["2026-05-02", "工资", "8000.00", "收入"],
            ],
        )
        db_path = self.root / "ledger.sqlite3"
        env = os.environ.copy()
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
        result = subprocess.run(
            [sys.executable, "-m", "pocket_ledger", "import", str(csv_path), "--db", str(db_path), "--yes"],
            check=False,
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("新增 2 笔", result.stdout)
        may = Ledger(db_path).summary("2026-05")
        self.assertEqual((may["income"], may["expenses"], may["net"]), (8000, 2800, 5200))

    def test_transfer_moves_balance_without_affecting_spending_or_budget(self):
        ledger = AccountLedger(self.root / "ledger.sqlite3")
        cash = ledger.create_account("零钱", 100_000)
        card = ledger.create_account("银行卡", 10_000)
        ledger.set_budget("2026-05", "餐饮", 100)
        transfer = ledger.create_transfer(cash["id"], card["id"], 20_000, "2026-05-01", "账户调拨")

        balances = [item["current_balance_cents"] for item in ledger.list_accounts()]
        self.assertEqual(balances, [80_000, 30_000])
        self.assertEqual(sum(balances), 110_000)
        summary = ledger.summary("2026-05")
        self.assertEqual((summary["income"], summary["expenses"]), (0, 0))
        self.assertEqual(ledger.budgets("2026-05")[0]["spent"], 0)

        ledger.add_transaction("2026-05-02", "银行卡消费", -5_000, "餐饮", card["id"])
        balances = [item["current_balance_cents"] for item in ledger.list_accounts()]
        self.assertEqual(balances, [80_000, 25_000])
        self.assertEqual(ledger.summary("2026-05")["expenses"], 50)
        self.assertEqual(ledger.budgets("2026-05")[0]["spent"], 50)
        self.assertEqual(ledger.list_transfers("2026-05")[0]["id"], transfer["id"])


if __name__ == "__main__":
    unittest.main()
