"""通过真实 CLI 验证月度分类收支汇总。"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pocket_ledger.store import Ledger


ROOT = Path(__file__).resolve().parents[1]


class MonthlySummaryCliTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "账本.sqlite3"
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "pocket_ledger",
                "transaction",
                "summary",
                *args,
                "--db",
                str(self.db),
            ],
            cwd=ROOT,
            env=self.env,
            text=True,
            capture_output=True,
        )

    def test_summary_groups_income_and_expenses_by_category_and_month(self):
        ledger = Ledger(self.db)
        ledger.add_transaction("2026-04-30", "旧月支出", -9900, "旧分类")
        ledger.add_transaction("2026-05-01", "工资", 350000, "工资")
        ledger.add_transaction("2026-05-02", "咖啡", -1234, "餐饮")
        ledger.add_transaction("2026-05-03", "公交", -580, "交通")
        ledger.add_transaction("2026-05-04", "利息", 1299, "其他收入")
        ledger.add_transaction("2026-06-01", "未来月支出", -4500, "未来分类")

        result = self.run_cli("--month", "2026-05")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2026-05 月度交易摘要", result.stdout)
        self.assertIn("工资｜收入 3,500.00 元｜支出 0.00 元", result.stdout)
        self.assertIn("其他收入｜收入 12.99 元｜支出 0.00 元", result.stdout)
        self.assertIn("餐饮｜收入 0.00 元｜支出 12.34 元", result.stdout)
        self.assertIn("交通｜收入 0.00 元｜支出 5.80 元", result.stdout)
        self.assertIn("分类合计｜收入 3,512.99 元｜支出 18.14 元", result.stdout)
        self.assertNotIn("旧分类｜", result.stdout)
        self.assertNotIn("未来分类｜", result.stdout)

    def test_empty_month_reports_that_there_are_no_transactions(self):
        result = self.run_cli("--month", "2099-02")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("本月暂无交易", result.stdout)

    def test_summary_includes_budget_progress_and_unbudgeted_categories(self):
        ledger = Ledger(self.db)
        ledger.add_transaction("2026-05-02", "晚餐", -12500, "餐饮")
        ledger.add_transaction("2026-05-03", "公交", -580, "交通")
        ledger.set_budget("2026-05", "餐饮", 100)
        ledger.set_budget("2026-05", "住房", 50)

        result = self.run_cli("--month", "2026-05")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2026-05 分类预算进度：", result.stdout)
        self.assertIn(
            "餐饮｜预算 100.00 元｜已用 125.00 元｜剩余 -25.00 元｜进度 125.0%｜"
            "超支提醒｜超支金额 25.00 元",
            result.stdout,
        )
        self.assertIn("交通｜实际消费 5.80 元｜未设置预算", result.stdout)
        self.assertIn("住房｜预算 50.00 元｜已用 0.00 元｜剩余 50.00 元", result.stdout)


if __name__ == "__main__":
    unittest.main()
