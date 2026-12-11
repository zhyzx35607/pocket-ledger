"""分类月预算的网页、交易与 CLI 真实数据流冒烟。"""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from pocket_ledger.store import Ledger


ROOT = Path(__file__).resolve().parents[1]


class BudgetEnvelopesSmokeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.root = Path(self.temp.name)
        self.db = str(self.root / "预算账本.sqlite3")
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def _free_port():
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    def _start_web(self, port):
        log_path = self.root / "web.log"
        with log_path.open("w", encoding="utf-8") as log:
            process = subprocess.Popen(
                [sys.executable, "-m", "pocket_ledger", "serve", "--db", self.db, "--port", str(port)],
                cwd=ROOT, env=self.env, stdout=log, stderr=subprocess.STDOUT,
            )
        url = f"http://127.0.0.1:{port}/"
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if process.poll() is not None:
                self.fail(f"网页进程提前退出：{log_path.read_text(encoding='utf-8')}")
            try:
                with urllib.request.urlopen(url, timeout=0.5) as response:
                    if response.status == 200:
                        return process, url
            except (urllib.error.URLError, TimeoutError):
                time.sleep(0.1)
        self._stop(process)
        self.fail(f"网页未能在时限内启动：{log_path.read_text(encoding='utf-8')}")

    @staticmethod
    def _stop(process):
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)

    @staticmethod
    def _request(url, path, method="GET", payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(url.rstrip("/") + path, data=data, method=method)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.loads(response.read())

    def _cli(self, *args):
        result = subprocess.run(
            [sys.executable, "-m", "pocket_ledger", *args, "--db", self.db],
            cwd=ROOT, env=self.env, text=True, capture_output=True, check=True,
        )
        return result.stdout

    def test_web_budget_lifecycle_shared_with_transactions_and_cli(self):
        month = "2099-02"
        port = self._free_port()
        process, url = self._start_web(port)
        try:
            page = urllib.request.urlopen(url, timeout=15).read().decode()
            self.assertIn("预算进度", page)
            self.assertIn('role="status" aria-live="polite"', page)
            self.assertIn("over=progress>1", page)
            self.assertIn("near=!over&&progress>=.8", page)
            self.assertIn("超支提醒：超出", page)
            self.assertIn("接近预算：剩余 ${money(remaining)}", page)
            self.assertIn("剩余 ${money(remaining)}", page)

            self._request(url, "/api/budgets", "POST", {
                "month": month, "category": "餐饮", "amount": 100,
            })
            self._cli(
                "transaction", "add", "--date", "2099-02-03", "--description", "午餐",
                "--amount", "-45.50", "--category", "餐饮",
            )

            february = self._request(url, f"/api/dashboard?month={month}")
            budget = february["budgets"][0]
            self.assertEqual(budget["category"], "餐饮")
            self.assertEqual(budget["amount"], 100)
            self.assertEqual(budget["spent"], 45.5)
            self.assertEqual(budget["remaining"], 54.5)
            self.assertEqual(budget["progress"], 0.455)
            cli = self._cli("budget", "--month", month)
            for value in ("餐饮", "预算 100.00 元", "已用 45.50 元", "剩余 54.50 元", "进度 45.5%"):
                self.assertIn(value, cli)
            monthly_summary = self._cli("transaction", "summary", "--month", month)
            self.assertIn("餐饮｜预算 100.00 元｜已用 45.50 元｜剩余 54.50 元", monthly_summary)
            overview = self._cli("overview", "--month", month)
            self.assertIn("餐饮｜预算 100.00 元｜已用 45.50 元｜剩余 54.50 元", overview)

            expense = next(item for item in Ledger(self.db).transactions(month) if item["description"] == "午餐")
            refund = Ledger(self.db).add_transaction(
                "2099-02-20", "午餐退款", 1000, "餐饮", kind="refund",
            )
            Ledger(self.db).link_refund(refund["id"], expense["id"])
            refunded = self._request(url, f"/api/dashboard?month={month}")
            self.assertEqual(refunded["budgets"][0]["spent"], 35.5)
            self.assertEqual(refunded["summary"]["categories"][0]["net_expense_cents"], 3550)
            self.assertIn("已用 35.50 元", self._cli("budget", "--month", month))

            march = self._request(url, "/api/dashboard?month=2099-03")
            self.assertEqual(march["budgets"], [])
            self.assertIn("暂无分类预算", self._cli("budget", "--month", "2099-03"))

            self._cli(
                "budget", "edit", "--month", month,
                "--category", "餐饮", "--amount", "80",
            )
            updated = self._request(url, f"/api/dashboard?month={month}")["budgets"][0]
            self.assertEqual((updated["amount"], updated["spent"], updated["remaining"]), (80, 35.5, 44.5))

            self._cli(
                "transaction", "add", "--date", "2099-02-26", "--description", "晚餐",
                "--amount", "-50", "--category", "餐饮",
            )
            over_budget = self._request(url, f"/api/dashboard?month={month}")["budgets"][0]
            self.assertEqual(over_budget["spent"], 85.5)
            self.assertEqual(over_budget["remaining"], -5.5)
            self.assertEqual(over_budget["progress"], 1.06875)
            self.assertGreater(over_budget["progress"], 1)
            self.assertLess(over_budget["remaining"], 0)
            cli = self._cli("budget", "--month", month)
            self.assertIn("剩余 -5.50 元", cli)
            self.assertIn("超支提醒", cli)
            overview = self._cli("overview", "--month", month)
            self.assertIn("餐饮｜预算 80.00 元｜已用 85.50 元｜剩余 -5.50 元", overview)
            self.assertIn("超支提醒", overview)

            self._stop(process)
            process, url = self._start_web(port)
            persisted = self._request(url, f"/api/dashboard?month={month}")["budgets"][0]
            self.assertEqual((persisted["amount"], persisted["spent"], persisted["remaining"]), (80, 85.5, -5.5))

            delete_path = "/api/budgets?" + urllib.parse.urlencode({"month": month, "category": "餐饮"})
            self._request(url, delete_path, "DELETE")
            self.assertEqual(self._request(url, f"/api/dashboard?month={month}")["budgets"], [])

            self._cli(
                "budget", "set", "--month", month,
                "--category", "交通", "--amount", "30",
            )
            self.assertIn("交通", self._cli("budget", "list", "--month", month))
            self._cli(
                "budget", "delete", "--month", month,
                "--category", "交通",
            )
            self.assertIn("暂无分类预算", self._cli("budget", "list", "--month", month))
        finally:
            self._stop(process)


if __name__ == "__main__":
    unittest.main()
