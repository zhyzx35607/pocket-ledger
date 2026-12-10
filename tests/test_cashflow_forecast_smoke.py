"""用真实 CLI 检查逐日余额预测、账单变更和付款去重。"""

from __future__ import annotations

import calendar
import datetime as dt
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _next_month(today: dt.date) -> tuple[str, dt.date]:
    year, month = today.year, today.month + 1
    if month == 13:
        year, month = year + 1, 1
    return f"{year:04d}-{month:02d}", dt.date(year, month, 1)


class CashflowForecastSmokeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix=".smoke-cashflow-", dir=ROOT)
        self.db = Path(self.temp.name) / "ledger.sqlite3"
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"
        self.month, self.month_start = _next_month(dt.date.today())
        self.previous_month = self.month_start - dt.timedelta(days=1)

    def tearDown(self):
        self.temp.cleanup()

    def cli(self, *args: str) -> str:
        result = subprocess.run(
            [sys.executable, "-m", "pocket_ledger", *args, "--db", str(self.db)],
            cwd=ROOT,
            env=self.env,
            text=True,
            capture_output=True,
            check=True,
        )
        return result.stdout

    def transactions(self) -> list[tuple]:
        with sqlite3.connect(self.db) as db:
            return db.execute("SELECT * FROM transactions ORDER BY id").fetchall()

    def day_line(self, output: str, day: dt.date) -> str:
        prefix = day.isoformat() + "｜"
        return next(line for line in output.splitlines() if line.startswith(prefix))

    def test_cli_forecast_tracks_bill_edits_skips_and_payment_once(self):
        self.cli("account", "add", "--name", "烟测账户", "--opening-balance", "1000.00")
        self.cli(
            "transaction", "add", "--date", self.previous_month.isoformat(),
            "--description", "上月支出", "--amount", "-250.00",
        )
        self.cli(
            "transaction", "add", "--date", (self.month_start + dt.timedelta(days=2)).isoformat(),
            "--description", "本月消费", "--amount", "-50.00",
        )

        income_day = self.month_start + dt.timedelta(days=9)
        rent_day = self.month_start + dt.timedelta(days=14)
        skip_day = self.month_start + dt.timedelta(days=19)
        self.cli(
            "bill", "add", "--name", "月度收入", "--amount", "300.00", "--kind", "income",
            "--cadence", "monthly", "--next-due", income_day.isoformat(),
        )
        self.cli(
            "bill", "add", "--name", "房租", "--amount", "120.00", "--cadence", "monthly",
            "--next-due", rent_day.isoformat(),
        )
        self.cli(
            "bill", "add", "--name", "可跳过账单", "--amount", "30.00", "--cadence", "monthly",
            "--next-due", skip_day.isoformat(),
        )
        self.cli("bill", "skip", "3", "--occurrence-date", skip_day.isoformat())

        original_transactions = self.transactions()
        initial = self.cli("forecast", "--month", self.month)
        self.assertIn(f"{self.month} 月度现金流预测｜月初余额 750.00 元｜预计月末余额 880.00 元", initial)
        self.assertIn("计划收入｜月度收入｜300.00 元", initial)
        self.assertIn("计划支出｜房租｜-120.00 元", initial)
        self.assertNotIn("可跳过账单", initial)
        self.assertIn("日末 700.00 元", self.day_line(initial, self.month_start + dt.timedelta(days=2)))
        self.assertIn("日末 1,000.00 元", self.day_line(initial, income_day))
        self.assertIn("日末 880.00 元", self.day_line(initial, rent_day))
        self.assertEqual(self.transactions(), original_transactions, "查看预测不能改写已有交易")

        edited_rent_day = self.month_start + dt.timedelta(days=15)
        self.cli("bill", "edit", "2", "--amount", "150.00", "--next-due", edited_rent_day.isoformat())
        edited = self.cli("forecast", "--month", self.month)
        self.assertIn(f"预计月末余额 850.00 元", edited)
        self.assertIn("计划支出｜房租｜-150.00 元", edited)
        self.assertIn("日末 850.00 元", self.day_line(edited, edited_rent_day))
        self.assertNotIn("计划支出｜房租｜-120.00 元", edited)

        self.cli("bill", "generate", "2", "--date", edited_rent_day.isoformat(), "--amount", "145.00")
        paid = self.cli("forecast", "--month", self.month)
        self.assertIn("预计月末余额 855.00 元", paid)
        self.assertIn("日末 855.00 元", self.day_line(paid, edited_rent_day))
        paid_events = [line for line in paid.splitlines() if "房租" in line]
        self.assertEqual(len(paid_events), 1, "已支付账期只应显示一笔实际交易")
        self.assertIn("实际支出｜房租｜-145.00 元", paid_events[0])
        after_payment = self.transactions()
        self.assertEqual(len(after_payment), len(original_transactions) + 1)
        self.assertEqual(after_payment[:len(original_transactions)], original_transactions)
        self.assertEqual(self.transactions(), after_payment, "重新查看预测不能再次写入交易")


if __name__ == "__main__":
    unittest.main()
