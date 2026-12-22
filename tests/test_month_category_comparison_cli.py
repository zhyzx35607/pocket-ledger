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

    def test_compare_months_displays_refunds_and_is_read_only(self):
        food = self.ledger.add_transaction("2026-01-10", "食品采购", -10000, "食品")
        self.ledger.add_transaction("2026-01-12", "交通卡", -5000, "交通")
        self.ledger.register_refund(food["id"], 2000, date="2026-02-02")
        self.ledger.add_transaction("2026-02-05", "食品采购", -4000, "食品")
        self.ledger.add_transaction("2026-02-06", "书籍", -2000, "阅读")
        before = self.ledger.transactions()
        before_summaries = (
            self.ledger.summary("2026-01"),
            self.ledger.summary("2026-02"),
        )

        output = self.run_cli(
            "--months", "2026-01", "2026-02", "--category", "食品"
        )

        self.assertIn("月度分类净支出对比（按原消费月份）：2026-01 → 2026-02", output)
        self.assertIn("总计 | 130.00 元 | 60.00 元 | 减少 70.00 元 | 下降 53.8%", output)
        self.assertLess(output.index("阅读 |"), output.index("食品 |"))
        self.assertLess(output.index("食品 |"), output.index("交通 |"))
        self.assertIn("主要增支类别（最多三项）｜阅读 增加 20.00 元", output)
        self.assertIn("分类明细：食品", output)
        self.assertIn("2026-01（基准月）｜分类净支出 80.00 元", output)
        self.assertIn("关联到账退款抵扣", output)
        self.assertIn("2026-02（对比月）｜分类净支出 40.00 元", output)
        self.assertIn("此命令只读，不修改账本。", output)
        self.assertEqual(self.ledger.transactions(), before)
        self.assertEqual(
            (
                self.ledger.summary("2026-01"),
                self.ledger.summary("2026-02"),
            ),
            before_summaries,
        )

    def test_empty_ledger_has_clear_no_spending_message(self):
        output = self.run_cli("--months", "2026-01", "2026-02")

        self.assertIn("账本暂无交易记录，所选月份没有分类支出可对比。", output)
        self.assertIn("总计 | 0.00 | 0.00 | 无变化 | 无变化", output)
        self.assertNotIn("金额币种", output)

    def test_new_spending_from_zero_has_no_infinite_percentage(self):
        self.ledger.add_transaction("2026-02-05", "新分类消费", -2000, "新分类")

        output = self.run_cli("--months", "2026-01", "2026-02")

        self.assertIn("新分类 | 0.00 元 | 20.00 元 | 增加 20.00 元 | 新增支出", output)
        self.assertNotIn("inf", output.lower())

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

    def test_major_increases_are_explicitly_ranked_and_limited_to_three(self):
        for category, amount in (("餐饮", 101), ("交通", 202), ("娱乐", 303), ("购物", 404)):
            self.ledger.add_transaction("2026-02-01", category, -amount, category)
        self.ledger.add_transaction("2026-01-01", "旧消费", -1000, "旧分类")

        output = self.run_cli("--months", "2026-01", "2026-02")

        summary = next(line for line in output.splitlines() if line.startswith("主要增支类别"))
        self.assertEqual(
            summary,
            "主要增支类别（最多三项）｜购物 增加 4.04 元；娱乐 增加 3.03 元；交通 增加 2.02 元",
        )

    def test_explicit_month_order_controls_the_direction_of_the_difference(self):
        self.ledger.add_transaction("2026-01-01", "食品采购", -3000, "食品")
        self.ledger.add_transaction("2026-02-01", "食品采购", -1000, "食品")

        output = self.run_cli("--months", "2026-02", "2026-01")

        self.assertIn("2026-02 → 2026-01", output)
        self.assertIn("差额为对比月减基准月", output)
        self.assertIn("总计 | 10.00 元 | 30.00 元 | 增加 20.00 元 | 上升 200.0%", output)

    def test_same_month_shows_equal_amounts_and_zero_difference(self):
        self.ledger.add_transaction("2026-01-01", "食品采购", -3000, "食品")

        output = self.run_cli("--months", "2026-01", "2026-01")

        self.assertIn("基准月与对比月相同", output)
        self.assertIn("总计 | 30.00 元 | 30.00 元 | 无变化 | 无变化", output)
        self.assertIn("所选月份没有增支类别。", output)

    def test_current_month_shows_the_statistics_date(self):
        today = date.today()
        current_month = today.strftime("%Y-%m")
        previous_month = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")

        output = self.run_cli("--months", previous_month, current_month)

        self.assertIn(f"{previous_month} 已结束", output)
        self.assertIn(
            f"{current_month} 数据读取截至 {today.isoformat()}（自然月尚未结束）",
            output,
        )

    def test_single_foreign_currency_is_displayed_throughout_the_report(self):
        purchase = self.ledger.add_transaction(
            "2026-01-01", "食品采购", -1000, "食品", currency="USD"
        )
        self.ledger.register_refund(purchase["id"], 100, date="2026-02-02")
        self.ledger.add_transaction("2026-02-01", "食品采购", -3025, "食品", currency="USD")

        output = self.run_cli("--months", "2026-01", "2026-02", "--category", "食品")

        self.assertIn("金额币种｜USD", output)
        self.assertIn("总计 | USD 9.00 | USD 30.25 | 增加 USD 21.25", output)
        self.assertIn("分类净支出 USD 9.00", output)
        self.assertIn("原支出 USD 10.00｜退款抵扣 USD 1.00｜分类净贡献 USD 9.00", output)
        self.assertIn("主要增支类别（最多三项）｜食品 增加 USD 21.25", output)
        self.assertNotIn(" 元", output)

    def test_mixed_currencies_are_reported_separately_with_zero_baseline(self):
        self.ledger.add_transaction("2026-01-01", "食品采购", -1000, "食品", currency="CNY")
        self.ledger.add_transaction("2026-02-01", "食品采购", -1000, "食品", currency="USD")

        output = self.run_cli("--months", "2026-01", "2026-02")

        self.assertIn("金额币种｜CNY", output)
        self.assertIn("总计 | 10.00 元 | 0.00 元 | 减少 10.00 元 | 下降 100.0%", output)
        self.assertIn("食品 | 10.00 元 | 0.00 元 | 减少 10.00 元 | 下降 100.0%", output)
        self.assertIn("金额币种｜USD", output)
        self.assertIn("总计 | USD 0.00 | USD 10.00 | 增加 USD 10.00 | 新增支出", output)
        self.assertIn("食品 | USD 0.00 | USD 10.00 | 增加 USD 10.00 | 新增支出", output)

    def test_blank_category_is_rejected(self):
        for category in ("", "   "):
            with self.subTest(category=category):
                with self.assertRaises(subprocess.CalledProcessError) as rejected:
                    self.run_cli(
                        "--months", "2026-01", "2026-02", "--category", category
                    )

                self.assertEqual(rejected.exception.returncode, 2)
                self.assertIn("分类不能为空", rejected.exception.stderr)

    def test_help_explains_month_order_currency_and_reporting_rules(self):
        output = self.run_cli("--help")

        self.assertIn("差额为对比月减基准月", output)
        self.assertIn("基准月和对比月", output)
        self.assertIn("收入和账户转账排除", output)
        self.assertIn("金额保留两位小数", output)
        self.assertIn("各币种分开比较", output)
        self.assertIn("已到账退款", output)
        self.assertIn("当前月显示数据读取截至日期", output)


if __name__ == "__main__":
    unittest.main()
