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

    def test_currency_selection_keeps_totals_refunds_details_and_notes_separate(self):
        cny = self.ledger.add_transaction(
            "2026-01-05", "人民币食品", -10000, "食品", note="人民币备注"
        )
        self.ledger.register_refund(
            cny["id"], 2000, date="2026-02-02", description="人民币到账退款"
        )
        self.ledger.add_transaction("2026-02-05", "人民币本月", -4000, "食品")
        usd = self.ledger.add_transaction(
            "2026-01-06", "美元食品", -3000, "食品", currency="USD", note="美元备注"
        )
        usd_refund = self.ledger.register_refund(
            usd["id"], 500, date="2026-02-03", description="美元到账退款"
        )
        self.ledger.add_transaction("2026-02-06", "美元本月", -1200, "食品", currency="USD")
        self.ledger.add_transaction("2026-02-07", "美元书籍", -700, "阅读", currency="USD")

        default_output = self.run_cli("--months", "2026-01", "2026-02", "--category", "食品")
        usd_output = self.run_cli(
            "--months", "2026-01", "2026-02", "--category", "食品", "--currency", " usd "
        )

        self.assertIn("币种：CNY", default_output)
        self.assertIn("总计 | 80.00 元 | 40.00 元 | 减少 40.00 元 | 下降 50.0%", default_output)
        self.assertIn("备注：人民币备注", default_output)
        self.assertIn("人民币到账退款", default_output)
        self.assertNotIn("美元", default_output)
        self.assertNotIn("阅读 |", default_output)
        self.assertIn("币种：USD", usd_output)
        self.assertIn("总计 | 25.00 USD | 19.00 USD | 减少 6.00 USD | 下降 24.0%", usd_output)
        self.assertIn("食品 | 25.00 USD | 12.00 USD | 减少 13.00 USD | 下降 52.0%", usd_output)
        self.assertIn("阅读 | 0.00 USD | 7.00 USD | 增加 7.00 USD | 新增支出", usd_output)
        self.assertIn("2026-01（基准月）｜分类净支出 25.00 USD", usd_output)
        self.assertIn("2026-02（对比月）｜分类净支出 12.00 USD", usd_output)
        self.assertIn("原支出 30.00 USD｜退款抵扣 5.00 USD｜分类净贡献 25.00 USD", usd_output)
        self.assertIn(f"关联到账退款抵扣 #{usd_refund['id']}｜2026-02-03｜美元到账退款｜5.00 USD", usd_output)
        self.assertIn("备注：美元备注", usd_output)
        self.assertNotIn("人民币", usd_output)
        self.assertNotIn(" 元", usd_output)

    def test_currency_without_matching_transactions_has_zero_totals_and_no_details(self):
        self.ledger.add_transaction("2026-01-05", "人民币食品", -10000, "食品")

        output = self.run_cli(
            "--months", "2026-01", "2026-02", "--category", "食品", "--currency", "USD"
        )

        self.assertIn("总计 | 0.00 USD | 0.00 USD | 无变化 | 无变化", output)
        self.assertIn("所选月份均无净分类支出。", output)
        self.assertIn("2026-01（基准月）｜分类净支出 0.00 USD", output)
        self.assertIn("2026-02（对比月）｜分类净支出 0.00 USD", output)
        self.assertEqual(output.count("无分类交易"), 2)
        self.assertNotIn("人民币食品", output)
        self.assertNotIn(" 元", output)


if __name__ == "__main__":
    unittest.main()
