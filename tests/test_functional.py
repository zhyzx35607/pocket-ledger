import csv
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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

    def test_cli_demo_generates_sample_import_and_monthly_summary(self):
        output = self.root / "demo"
        env = os.environ.copy()
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
        result = subprocess.run(
            [sys.executable, "-m", "pocket_ledger", "demo", "--output", str(output)],
            check=False,
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2026-", result.stdout)
        generated = list(output.rglob("*.csv"))
        self.assertTrue(generated, "demo should generate a sample bill CSV")
        self.assertTrue(list(output.rglob("*.sqlite3")) or list(output.rglob("*.db")))


if __name__ == "__main__":
    unittest.main()
