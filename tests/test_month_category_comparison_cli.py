"""月度分类净支出对比命令的端到端测试。"""

import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from pocket_ledger.store import Ledger


ROOT = Path(__file__).resolve().parents[1]


class MonthCategoryComparisonCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "ledger.sqlite3"
        self.ledger = Ledger(self.db_path)

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *arguments):
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(ROOT) + os.pathsep + environment.get("PYTHONPATH", "")
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "pocket_ledger",
                "transaction",
                "compare-months",
                *arguments,
                "--db",
                str(self.db_path),
            ],
            cwd=ROOT,
            env=environment,
            text=True,
            capture_output=True,
            check=True,
        ).stdout

    def test_compare_months_displays_net_changes_and_category_refund_details(self):
        food = self.ledger.add_transaction("2026-01-10", "食品采购", -10000, "食品")
        self.ledger.add_transaction("2026-01-12", "交通卡", -5000, "交通")
        self.ledger.register_refund(food["id"], 2000, date="2026-02-02")
        self.ledger.add_transaction("2026-02-05", "食品采购", -4000, "食品")
        self.ledger.add_transaction("2026-02-06", "书籍", -2000, "阅读")

        output = self.run_cli(
            "--months", "2026-01", "2026-02", "--category", "食品"
        )

        self.assertIn("月度分类净支出对比（按原消费月份）：2026-01 → 2026-02", output)
        self.assertIn("总计 | 130.00 元 | 60.00 元 | 减少 70.00 元 | 下降 53.8%", output)
        self.assertLess(output.index("阅读 |"), output.index("食品 |"))
        self.assertLess(output.index("食品 |"), output.index("交通 |"))
        self.assertIn("分类明细：食品", output)
        self.assertIn("2026-01（基准月）｜分类净支出 80.00 元", output)
        self.assertIn("关联到账退款抵扣", output)
        self.assertIn("2026-02（对比月）｜分类净支出 40.00 元", output)

    def test_empty_ledger_has_clear_no_spending_message(self):
        output = self.run_cli("--months", "2026-01", "2026-02")

        self.assertIn("账本暂无交易记录，所选月份没有分类支出可对比。", output)
        self.assertIn("总计 | 0.00 元 | 0.00 元 | 无变化 | 无变化", output)

    def test_new_spending_from_zero_has_no_infinite_percentage(self):
        self.ledger.add_transaction("2026-02-05", "新分类消费", -2000, "新分类")

        output = self.run_cli("--months", "2026-01", "2026-02")

        self.assertIn("新分类 | 0.00 元 | 20.00 元 | 增加 20.00 元 | 新增支出", output)
        self.assertNotIn("inf", output.lower())

    def test_same_period_options_limit_totals_and_category_details(self):
        self.ledger.add_transaction("2026-01-10", "一月上旬食品", -10000, "食品")
        self.ledger.add_transaction("2026-01-20", "一月下旬食品", -9000, "食品")
        self.ledger.add_transaction("2026-02-10", "二月上旬食品", -6000, "食品")
        self.ledger.add_transaction("2026-02-20", "二月下旬食品", -4000, "食品")

        output = self.run_cli(
            "--months", "2026-01", "2026-02",
            "--period", "same_period",
            "--as-of", "2026-02-15",
            "--category", "食品",
        )

        self.assertIn("截至同期", output)
        self.assertIn("2026-01-01 至 2026-01-15", output)
        self.assertIn("2026-02-01 至 2026-02-15", output)
        self.assertIn("总计 | 100.00 元 | 60.00 元", output)
        self.assertIn("一月上旬食品", output)
        self.assertNotIn("一月下旬食品", output)
        self.assertIn("二月上旬食品", output)
        self.assertNotIn("二月下旬食品", output)

    def test_full_month_option_includes_month_end_transactions(self):
        self.ledger.add_transaction("2026-01-31", "一月月底食品", -9000, "食品")
        self.ledger.add_transaction("2026-02-28", "二月月底食品", -6000, "食品")

        output = self.run_cli(
            "--months", "2026-01", "2026-02",
            "--period", "full_month",
            "--as-of", "2026-02-15",
            "--category", "食品",
        )

        self.assertIn("完整月份", output)
        self.assertIn("2026-01-01 至 2026-01-31", output)
        self.assertIn("2026-02-01 至 2026-02-28", output)
        self.assertIn("一月月底食品", output)
        self.assertIn("二月月底食品", output)

    def test_future_month_is_marked_as_not_started(self):
        next_month = (date.today().replace(day=1) + timedelta(days=32)).replace(day=1)
        following_month = (next_month.replace(day=1) + timedelta(days=32)).replace(day=1)
        base_month = next_month.strftime("%Y-%m")
        comparison_month = following_month.strftime("%Y-%m")

        output = self.run_cli("--months", base_month, comparison_month)

        self.assertIn(
            f"月份状态：{base_month} 尚未开始；{comparison_month} 尚未开始。",
            output,
        )


if __name__ == "__main__":
    unittest.main()
