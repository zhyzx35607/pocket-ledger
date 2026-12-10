"""通过真实 CLI 冒烟验证固定账单付款和月度支出。"""

import datetime as dt
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class RecurringGenerationSmokeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.db = str(Path(self.temp.name) / "账本.sqlite3")
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"

    def tearDown(self):
        self.temp.cleanup()

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "pocket_ledger", *args, "--db", self.db],
            cwd=ROOT,
            env=self.env,
            text=True,
            capture_output=True,
            check=True,
        ).stdout

    def test_create_list_pay_and_update_monthly_expense(self):
        today = dt.date.today()
        month = today.strftime("%Y-%m")
        due_date = today.isoformat()

        created = self.cli(
            "bill", "add", "--name", "本月房租", "--amount", "128.50",
            "--cadence", "monthly", "--next-due", due_date, "--category", "住房",
        )
        self.assertIn("已创建固定支出 #1：本月房租", created)

        pending = self.cli("bill", "month", "--month", month)
        self.assertIn("待支付预计支出 128.50 元", pending)
        self.assertIn(f"{due_date}｜本月房租｜住房｜每月｜支出 128.50 元｜", pending)

        paid = self.cli("bill", "generate", "1", "--date", due_date, "--amount", "129.75")
        self.assertIn("已生成账单 #1 的真实交易 #1", paid)
        paid_month = self.cli("bill", "month", "--month", month)
        self.assertIn("已支付实际支出 129.75 元", paid_month)
        self.assertIn("本月房租｜住房｜每月｜支出 129.75 元｜已支付", paid_month)

        spending = self.cli("transaction", "summary", "--month", month)
        self.assertIn("总支出 129.75 元", spending)
        self.assertIn("实际支出 129.75 元", spending)


if __name__ == "__main__":
    unittest.main()
