"""商家支出排行与退款明细 CLI 测试。"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pocket_ledger.store import Ledger


ROOT = Path(__file__).resolve().parents[1]


class MerchantCliTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.temp.name) / "账本.sqlite3")
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"

        ledger = Ledger(self.db)
        january_expense = ledger.add_transaction("2026-01-03", "青禾超市", -1250, "食品")
        ledger.register_refund(
            january_expense["id"], 250, tx_date="2026-02-05", description="青禾超市退款"
        )
        ledger.register_refund(
            january_expense["id"], 100, tx_date="2026-01-20", description="青禾待退款",
            pending=True,
        )
        ledger.add_transaction("2026-02-02", "青禾超市", -500, "日用")
        ledger.add_transaction("2026-02-03", "山野咖啡", -880, "餐饮")
        ledger.add_transaction("2026-02-04", "工资", 100000, "收入")

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "pocket_ledger", *args, "--db", self.db],
            cwd=ROOT,
            env=self.env,
            text=True,
            capture_output=True,
        )

    def cli(self, *args):
        result = self.run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_merchant_list_shows_gross_refund_and_net_rankings(self):
        output = self.cli("transaction", "merchant", "list")

        self.assertIn("商家消费排行（按净支出降序）", output)
        self.assertIn(
            "1. 青禾超市｜消费 2 笔｜原始支出 17.50 元｜已到账退款 2.50 元｜净支出 15.00 元",
            output,
        )
        self.assertIn("2. 山野咖啡｜消费 1 笔｜原始支出 8.80 元｜已到账退款 0.00 元｜净支出 8.80 元", output)
        self.assertIn("原始支出 26.30 元｜已到账退款 2.50 元｜净支出 23.80 元", output)

    def test_merchant_list_and_detail_apply_inclusive_original_expense_dates(self):
        output = self.cli(
            "transaction", "merchant", "list", "--from-date", "2026-02-02", "--to-date", "2026-02-02"
        )
        self.assertIn("统计范围：2026-02-02 至 2026-02-02（按原消费日期，含首尾日期）", output)
        self.assertIn("青禾超市｜消费 1 笔｜原始支出 5.00 元｜已到账退款 0.00 元｜净支出 5.00 元", output)
        self.assertNotIn("山野咖啡", output)

        detail = self.cli(
            "transaction", "merchant", "detail", "青禾超市",
            "--from-date", "2026-02-02", "--to-date", "2026-02-02",
        )
        self.assertIn("消费 1 笔｜原始支出 5.00 元｜已到账退款 0.00 元｜净支出 5.00 元", detail)
        self.assertIn("消费明细：\n消费 #4｜2026-02-02｜青禾超市｜日用｜原始支出 5.00 元", detail)
        self.assertIn("暂无关联到账退款", detail)

    def test_merchant_detail_lists_actual_linked_refund_and_net_spend(self):
        output = self.cli("transaction", "merchant", "detail", "青禾超市")

        self.assertIn("消费 2 笔｜原始支出 17.50 元｜已到账退款 2.50 元｜净支出 15.00 元", output)
        self.assertIn("2026-01｜消费 1 笔｜原始支出 12.50 元｜已到账退款 2.50 元｜净支出 10.00 元", output)
        self.assertIn("已到账退款 2.50 元｜净支出 10.00 元", output)
        self.assertIn("退款 #2｜2026-02-05｜青禾超市退款｜2.50 元｜关联消费 #1 2026-01-03", output)
        self.assertNotIn("青禾待退款", output)

    def test_merchant_commands_reject_invalid_date_range(self):
        result = self.run_cli(
            "transaction", "merchant", "list", "--from-date", "2026-03-01", "--to-date", "2026-02-01"
        )

        self.assertEqual(result.returncode, 2)
        self.assertIn("开始日期不能晚于结束日期", result.stderr)


if __name__ == "__main__":
    unittest.main()
