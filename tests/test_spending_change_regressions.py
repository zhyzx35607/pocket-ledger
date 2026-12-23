"""验证同期支出报告不改变原有整月对比与逐笔 CSV 导出口径。"""

import csv
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pocket_ledger.month_category_comparison.service import (
    category_transactions,
    compare_months,
    compare_spending_change,
)
from pocket_ledger.store import Ledger


ROOT = Path(__file__).resolve().parents[1]


class SpendingChangeCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db_path = self.root / "账本.sqlite3"
        self.ledger = Ledger(self.db_path)

    def tearDown(self):
        self.temp.cleanup()

    def test_same_day_report_preserves_full_month_comparison_and_refund_details(self):
        self.ledger.add_transaction("2026-04-01", "月初采购", -5000, "餐饮")
        base_late = self.ledger.add_transaction("2026-04-30", "上月末采购", -2000, "餐饮")
        current_early = self.ledger.add_transaction("2026-05-01", "本月初采购", -3000, "餐饮")
        current_late = self.ledger.add_transaction(
            "2026-05-31",
            "本月末拆分消费",
            -4000,
            "未分类",
            splits=[
                {"category": "餐饮", "amount_cents": 3000},
                {"category": "阅读", "amount_cents": 1000},
            ],
        )
        self.ledger.register_refund(base_late["id"], 500, date="2026-06-02")
        received = self.ledger.register_refund(
            current_early["id"], 1000, date="2026-06-01"
        )
        self.ledger.register_refund(
            current_early["id"], 500, date="2026-06-03", pending=True
        )
        database_snapshot = self.db_path.read_bytes()
        legacy_before = compare_months(self.ledger, "2026-05", "2026-04")
        details_before = category_transactions(self.ledger, "2026-05", "餐饮")

        report = compare_spending_change(self.ledger, "2026-05-15")

        self.assertEqual(report["groups"][0]["total_cents"], 2000)
        self.assertEqual(report["groups"][0]["base_total_cents"], 5000)
        legacy_after = compare_months(self.ledger, "2026-05", "2026-04")
        self.assertEqual(legacy_after, legacy_before)
        self.assertEqual(legacy_after["total_cents"], 6000)
        self.assertEqual(legacy_after["base_total_cents"], 6500)
        self.assertEqual(legacy_after["delta_cents"], -500)
        self.assertEqual(
            {
                item["category"]: (item["current_cents"], item["base_cents"])
                for item in legacy_after["categories"]
            },
            {"餐饮": (5000, 6500), "阅读": (1000, 0)},
        )
        details_after = category_transactions(self.ledger, "2026-05", "餐饮")
        self.assertEqual(details_after, details_before)
        self.assertEqual(
            [(item["id"], item["amount_cents"]) for item in details_after],
            [(current_early["id"], 2000), (current_late["id"], 3000)],
        )
        self.assertEqual(
            [(item["id"], item["date"]) for item in details_after[0]["refunds"]],
            [(received["id"], "2026-06-01")],
        )
        self.assertEqual(self.db_path.read_bytes(), database_snapshot)

    def test_filtered_csv_keeps_raw_rows_and_currency_totals_after_same_day_report(self):
        description = '采购,含"零食"\n已核对'
        note = '凭证,含"备注"\n第二行'
        self.ledger.add_transaction("2026-04-30", "范围前", -9900, "餐饮")
        expense = self.ledger.add_transaction(
            "2026-05-01", description, -5000, "餐饮", note=note
        )
        self.ledger.add_transaction("2026-05-01", "美元采购", -1200, "餐饮", currency="USD")
        self.ledger.add_transaction("2026-05-10", "餐饮补贴", 1000, "餐饮")
        self.ledger.add_transaction(
            "2026-05-15",
            "拆分源交易",
            -4000,
            "未分类",
            splits=[
                {"category": "餐饮", "amount_cents": 3000},
                {"category": "阅读", "amount_cents": 1000},
            ],
        )
        self.ledger.add_transaction("2026-05-15", "其他分类", -700, "交通")
        self.ledger.register_refund(
            expense["id"], 1500, date="2026-05-20", description="到账退款"
        )
        self.ledger.register_refund(
            expense["id"], 500, date="2026-05-21", description="待到账退款", pending=True
        )
        self.ledger.add_transaction("2026-05-25", "未关联退款", 999, "餐饮", kind="refund")
        self.ledger.add_transaction("2026-05-31", "月末消费", -2000, "餐饮")
        self.ledger.add_transaction("2026-06-01", "范围后", -9900, "餐饮")
        database_snapshot = self.db_path.read_bytes()

        report = compare_spending_change(self.ledger, "2026-05-15")

        self.assertEqual(
            [(group["currency"], group["total_cents"]) for group in report["groups"]],
            [("CNY", 8200), ("USD", 1200)],
        )
        with self.assertRaisesRegex(ValueError, "多种币种"):
            compare_months(self.ledger, "2026-05", "2026-04")
        destination = self.root / "日期与分类筛选.csv"
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(ROOT) + os.pathsep + environment.get("PYTHONPATH", "")
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        completed = subprocess.run(
            [
                sys.executable, "-m", "pocket_ledger", "transaction", "export", str(destination),
                "--from-date", "2026-05-01", "--to-date", "2026-05-31",
                "--category", "餐饮", "--db", str(self.db_path),
            ],
            cwd=ROOT,
            env=environment,
            text=True,
            capture_output=True,
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("已导出 8 条交易明细", completed.stdout)
        with destination.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        details = [row for row in rows if row["摘要"] != "合计"]
        self.assertEqual(
            {
                row["摘要"]: (row["收支类型"], row["金额（元）"], row["币种"])
                for row in details
            },
            {
                description: ("支出", "-50.00", "CNY"),
                "美元采购": ("支出", "-12.00", "USD"),
                "餐饮补贴": ("收入", "10.00", "CNY"),
                "拆分源交易": ("支出", "-40.00", "CNY"),
                "到账退款": ("退款", "15.00", "CNY"),
                "待到账退款": ("待退款", "5.00", "CNY"),
                "未关联退款": ("退款", "9.99", "CNY"),
                "月末消费": ("支出", "-20.00", "CNY"),
            },
        )
        self.assertEqual(
            {row["摘要"]: row["分类"] for row in details},
            {
                description: "餐饮",
                "美元采购": "餐饮",
                "餐饮补贴": "餐饮",
                "拆分源交易": "未分类",
                "到账退款": "餐饮",
                "待到账退款": "餐饮",
                "未关联退款": "餐饮",
                "月末消费": "餐饮",
            },
        )
        escaped_row = next(row for row in details if row["摘要"] == description)
        self.assertEqual(escaped_row["备注"], note)
        self.assertEqual(
            [(row["币种"], row["金额（元）"]) for row in rows if row["摘要"] == "合计"],
            [("CNY", "-70.01"), ("USD", "-12.00")],
        )
        self.assertEqual(self.db_path.read_bytes(), database_snapshot)


if __name__ == "__main__":
    unittest.main()
