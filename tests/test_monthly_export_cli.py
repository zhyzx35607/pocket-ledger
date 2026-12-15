"""通过真实 CLI 验证指定月份逐笔交易 CSV 导出。"""

import csv
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pocket_ledger.store import Ledger


ROOT = Path(__file__).resolve().parents[1]


class MonthlyExportCliTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = self.root / "账本.sqlite3"
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "pocket_ledger", *args],
            cwd=ROOT,
            env=self.env,
            text=True,
            capture_output=True,
        )

    def test_export_writes_only_the_requested_month_to_csv(self):
        ledger = Ledger(self.db)
        ledger.add_transaction("2026-04-30", "上月消费", -9900, "旧分类")
        ledger.add_transaction("2026-05-01", "工资", 350000, "收入")
        ledger.add_transaction("2026-05-02", "咖啡", -1234, "餐饮", note="早晨")
        ledger.add_transaction("2026-06-01", "下月消费", -4500, "新分类")
        destination = self.root / "导出" / "2026-05.csv"

        result = self.run_cli(
            "transaction", "export", str(destination), "--month", "2026-05",
            "--db", str(self.db),
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("已导出 2026-05 月 2 条交易明细", result.stdout)
        self.assertIn(str(destination), result.stdout)
        with destination.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(
            rows[0],
            ["交易编号", "日期", "摘要", "分类", "收支类型", "金额（元）", "账户", "备注"],
        )
        rows_by_description = {row[2]: row for row in rows[1:]}
        self.assertEqual(
            rows_by_description["工资"][1:6],
            ["2026-05-01", "工资", "收入", "收入", "3500.00"],
        )
        self.assertEqual(
            rows_by_description["咖啡"][1:6],
            ["2026-05-02", "咖啡", "餐饮", "支出", "-12.34"],
        )
        self.assertEqual(rows_by_description["咖啡"][7], "早晨")
        self.assertEqual(len(rows), 3)

    def test_export_requires_a_valid_month(self):
        result = self.run_cli(
            "transaction", "export", str(self.root / "月份.csv"), "--month", "2026-13",
            "--db", str(self.db),
        )

        self.assertEqual(result.returncode, 2)
        self.assertIn("月份须采用有效的 YYYY-MM 日期", result.stderr)
        self.assertFalse((self.root / "月份.csv").exists())


if __name__ == "__main__":
    unittest.main()
