"""通过真实 CLI 验证按月份、日期范围和分类导出逐笔交易 CSV。"""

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
        ledger.add_transaction("2026-05-03", "海外订阅", -2000, "软件", currency="USD")
        ledger.add_transaction("2026-06-01", "下月消费", -4500, "新分类")
        database_snapshot = self.db.read_bytes()
        destination = self.root / "导出" / "2026-05.csv"

        result = self.run_cli(
            "transaction", "export", str(destination), "--month", "2026-05",
            "--db", str(self.db),
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("已导出 2026-05 月 3 条交易明细", result.stdout)
        self.assertIn(str(destination), result.stdout)
        self.assertEqual(self.db.read_bytes(), database_snapshot)
        with destination.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(
            rows[0],
            ["交易编号", "日期", "摘要", "分类", "收支类型", "金额（元）", "币种", "账户", "备注"],
        )
        rows_by_description = {row[2]: row for row in rows[1:-2]}
        self.assertEqual(
            rows_by_description["工资"][1:6],
            ["2026-05-01", "工资", "收入", "收入", "3500.00"],
        )
        self.assertEqual(rows_by_description["工资"][6], "CNY")
        self.assertEqual(
            rows_by_description["咖啡"][1:6],
            ["2026-05-02", "咖啡", "餐饮", "支出", "-12.34"],
        )
        self.assertEqual(rows_by_description["咖啡"][6:], ["CNY", "", "早晨"])
        self.assertEqual(rows_by_description["海外订阅"][5:], ["-20.00", "USD", "", ""])
        self.assertEqual(rows[-2:], [
            ["", "", "合计", "", "", "3487.66", "CNY", "", ""],
            ["", "", "合计", "", "", "-20.00", "USD", "", ""],
        ])
        self.assertEqual(len(rows[1:-2]), 3)

    def test_export_requires_a_valid_month(self):
        result = self.run_cli(
            "transaction", "export", str(self.root / "月份.csv"), "--month", "2026-13",
            "--db", str(self.db),
        )

        self.assertEqual(result.returncode, 2)
        self.assertIn("月份须采用有效的 YYYY-MM 日期", result.stderr)
        self.assertFalse((self.root / "月份.csv").exists())

    def test_export_filters_inclusive_date_range_and_category(self):
        ledger = Ledger(self.db)
        ledger.add_transaction("2026-05-01", "早餐", -1200, "餐饮", note="豆浆")
        ledger.add_transaction("2026-05-31", "晚餐", -2800, "餐饮", note="聚餐")
        ledger.add_transaction("2026-06-01", "书籍", -4500, "阅读")
        ledger.add_transaction("2026-05-15", "交通", -600, "交通")
        database_snapshot = self.db.read_bytes()
        destination = self.root / "筛选.csv"

        result = self.run_cli(
            "transaction", "export", str(destination),
            "--from-date", "2026-05-01", "--to-date", "2026-05-31",
            "--category", "餐饮", "--db", str(self.db),
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("已导出 2 条交易明细", result.stdout)
        self.assertEqual(self.db.read_bytes(), database_snapshot)
        with destination.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        total_row = rows[-1]
        self.assertEqual(total_row["摘要"], "合计")
        self.assertEqual(total_row["金额（元）"], "-40.00")
        self.assertEqual(total_row["币种"], "CNY")
        rows = rows[:-1]
        self.assertEqual(
            [(row["日期"], row["分类"], row["金额（元）"], row["备注"]) for row in rows],
            [
                ("2026-05-31", "餐饮", "-28.00", "聚餐"),
                ("2026-05-01", "餐饮", "-12.00", "豆浆"),
            ],
        )

    def test_export_with_no_matches_writes_header_and_zero_total_row(self):
        Ledger(self.db).add_transaction("2026-05-01", "早餐", -1200, "餐饮")
        database_snapshot = self.db.read_bytes()
        destination = self.root / "空结果.csv"

        result = self.run_cli(
            "transaction", "export", str(destination), "--category", "阅读",
            "--db", str(self.db),
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("已导出 0 条交易明细", result.stdout)
        self.assertIn("未找到符合筛选条件的交易。", result.stdout)
        self.assertEqual(self.db.read_bytes(), database_snapshot)
        with destination.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(
            rows,
            [
                ["交易编号", "日期", "摘要", "分类", "收支类型", "金额（元）", "币种", "账户", "备注"],
                ["", "", "合计", "", "", "0.00", "", "", ""],
            ],
        )

    def test_export_accepts_date_only_category_only_and_month_with_category(self):
        ledger = Ledger(self.db)
        description = '五月,补贴 "报销"\n已核对'
        note = '补贴,含"交通"\n凭证已核对'
        ledger.add_transaction("2026-05-01", description, 12345, "补贴", note=note)
        ledger.add_transaction("2026-06-01", "六月补贴", 20000, "补贴")
        ledger.add_transaction("2026-05-01", "早餐", -1200, "餐饮")
        database_snapshot = self.db.read_bytes()
        destination = self.root / "筛选组合.csv"
        cases = [
            (
                ["--from-date", "2026-05-01", "--to-date", "2026-05-01"],
                ["早餐", description],
                "111.45",
            ),
            (["--category", "补贴"], ["六月补贴", description], "323.45"),
            (["--month", "2026-05", "--category", "补贴"], [description], "123.45"),
        ]
        for filters, descriptions, expected_total in cases:
            with self.subTest(filters=filters):
                result = self.run_cli(
                    "transaction", "export", str(destination), *filters, "--db", str(self.db),
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                with destination.open(encoding="utf-8-sig", newline="") as stream:
                    rows = list(csv.DictReader(stream))
                total_row = rows[-1]
                detail_rows = rows[:-1]
                self.assertEqual(total_row["摘要"], "合计")
                self.assertEqual(total_row["金额（元）"], expected_total)
                self.assertEqual(total_row["币种"], "CNY")
                self.assertEqual([row["摘要"] for row in detail_rows], descriptions)
                self.assertTrue(all(row["币种"] == "CNY" for row in detail_rows))
                subsidy = next(row for row in detail_rows if row["摘要"] == description)
                self.assertEqual(subsidy["收支类型"], "收入")
                self.assertEqual(subsidy["金额（元）"], "123.45")
                self.assertEqual(subsidy["备注"], note)
                self.assertEqual(self.db.read_bytes(), database_snapshot)

    def test_export_rejects_invalid_filters_without_overwriting_output(self):
        destination = self.root / "保留.csv"
        destination.write_text("保留已有文件", encoding="utf-8")
        cases = [
            [],
            ["--category", " "],
            ["--from-date", "2026-05-01"],
            ["--to-date", "2026-05-31"],
            ["--from-date", "2026-05-31", "--to-date", "2026-05-01"],
            ["--from-date", "2026-02-30", "--to-date", "2026-05-01"],
            ["--from-date", "2026-5-01", "--to-date", "2026-05-31"],
            ["--month", "2026-05", "--from-date", "2026-05-01", "--to-date", "2026-05-31"],
            ["--month", "2026-05", "--to-date", "2026-05-31"],
        ]
        for filters in cases:
            with self.subTest(filters=filters):
                result = self.run_cli(
                    "transaction", "export", str(destination), *filters, "--db", str(self.db),
                )
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(destination.read_text(encoding="utf-8"), "保留已有文件")
                self.assertFalse(self.db.exists())


if __name__ == "__main__":
    unittest.main()
