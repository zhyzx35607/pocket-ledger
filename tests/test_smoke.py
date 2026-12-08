"""真实命令行与网页入口的固定账单冒烟流程。"""

import csv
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
from datetime import date
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class RecurringBillsSmokeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.root = Path(self.temp.name)
        self.db = str(self.root / "账本.sqlite3")
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"

    def tearDown(self):
        self.temp.cleanup()

    def cli(self, *args):
        result = subprocess.run(
            [sys.executable, "-m", "pocket_ledger", *args, "--db", self.db],
            cwd=ROOT, env=self.env, text=True, capture_output=True, check=True,
        )
        return result.stdout

    def test_cli_help_uses_simplified_chinese(self):
        for command in (("--help",), ("split-set", "--help")):
            result = subprocess.run(
                [sys.executable, "-m", "pocket_ledger", *command],
                cwd=ROOT, env=self.env, text=True, capture_output=True, check=True,
            )
            self.assertIn("用法：", result.stdout)
            self.assertIn("选项:", result.stdout)
            self.assertIn("显示帮助信息并退出", result.stdout)
            self.assertNotIn("show this help message", result.stdout)
        self.assertIn("拆分明细，可重复填写", result.stdout)

    def test_cli_import_link_restart_dates_pause_and_amount_separation(self):
        source = self.root / "房租.csv"
        with source.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            writer.writerow(["日期", "摘要", "金额", "分类"])
            writer.writerow(["2026-12-01", "十二月房租", "-2800", "住房"])
        self.cli("import", str(source))
        added = self.cli("bill", "add", "--from-transaction", "1", "--cadence", "monthly", "--next-due", "2027-01-15")
        self.assertIn("十二月房租", added)
        before = self.cli("overview", "--month", "2027-01")
        self.assertIn("预计 2,800.00 元", before)
        self.assertIn("已支付真实交易 0.00 元", before)

        self.cli("bill", "edit", "1", "--next-due", "2027-01-20")
        self.cli("transaction", "add", "--date", "2027-01-20", "--description", "房租实际扣款", "--amount", "-2800")
        self.cli("bill", "link", "1", "2")
        paid = self.cli("upcoming", "--from-date", "2027-01-01", "--days", "31")
        self.assertIn("2027-01-20", paid)
        self.assertIn("已支付", paid)
        paid_summary = self.cli("overview", "--month", "2027-01")
        self.assertIn("已支付真实交易 2,800.00 元", paid_summary)
        self.assertIn("2027-02-20", self.cli("bill", "list"))
        self.assertIn("已支付", self.cli("bill", "history"))

        self.cli("bill", "unlink", "1", "2")
        self.assertIn("待支付", self.cli("upcoming", "--from-date", "2027-01-01", "--days", "31"))
        self.assertIn("已支付真实交易 0.00 元", self.cli("overview", "--month", "2027-01"))
        self.cli("bill", "link", "1", "2")

        # January 31 clamps to February's final day and retains the day-31 anchor.
        self.cli("bill", "add", "--name", "月底月租", "--amount", "900", "--cadence", "monthly", "--next-due", "2027-01-31")
        february = self.cli("upcoming", "--from-date", "2027-02-01", "--days", "28")
        self.assertIn("2027-02-28", february)
        self.assertIn("预计 3,700.00 元", self.cli("overview", "--month", "2027-02"))
        self.assertIn("2028-02-29", self.cli("upcoming", "--from-date", "2028-02-01", "--days", "29"))
        self.cli("bill", "pause", "2")
        paused = self.cli("upcoming", "--from-date", "2027-02-01", "--days", "28")
        self.assertNotIn("月底月租", paused)
        self.assertIn("预计 2,800.00 元", self.cli("overview", "--month", "2027-02"))

    @staticmethod
    def _free_port():
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    def _start_web(self, port):
        process = subprocess.Popen(
            [sys.executable, "-m", "pocket_ledger", "serve", "--db", self.db, "--port", str(port)],
            cwd=ROOT, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        url = f"http://127.0.0.1:{port}/"
        for _ in range(60):
            if process.poll() is not None:
                self.fail("网页进程提前退出")
            try:
                with urllib.request.urlopen(url, timeout=1) as response:
                    if response.status == 200:
                        return process, url
            except (urllib.error.URLError, TimeoutError):
                time.sleep(0.1)
        process.terminate()
        self.fail("网页未能在时限内启动")

    @staticmethod
    def _post(url, path, fields):
        data = urllib.parse.urlencode(fields).encode()
        request = urllib.request.Request(url.rstrip("/") + path, data=data, method="POST")
        with urllib.request.urlopen(request, timeout=3) as response:
            return response.read().decode()

    @staticmethod
    def _stop(process):
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)

    def test_main_web_dashboard_and_bill_management_survive_restart(self):
        today = date.today().isoformat()
        port = self._free_port()
        process, url = self._start_web(port)
        try:
            with urllib.request.urlopen(url + "bills", timeout=3) as response:
                self.assertIn("新增固定账单", response.read().decode())
            self._post(url, "/bills/create", {
                "name": "网页月租", "amount": "1250.00", "cadence": "monthly",
                "next_due": today, "source_transaction_id": "",
            })
            with urllib.request.urlopen(url + "api/dashboard?month=" + today[:7], timeout=3) as response:
                before = json.loads(response.read())
            self.assertEqual(before["summary"]["expenses"], 0)
            self.assertEqual(before["recurring_bills"]["summary"]["projected_cents"], 125000)
            self.assertEqual(before["recurring_bills"]["summary"]["actual_cents"], 0)
            self._post(url, "/bills/transaction", {"date": today, "description": "网页房租扣款", "amount": "1250.00"})
            page = self._post(url, "/bills/link/1", {"transaction_id": "1", "occurrence_date": today})
            self.assertIn("网页月租", page)
            self.assertIn("已支付", page)
            with urllib.request.urlopen(url + "api/dashboard?month=" + today[:7], timeout=3) as response:
                dashboard = json.loads(response.read())
            self.assertEqual(dashboard["summary"]["expenses"], 1250)
            self.assertEqual(dashboard["recurring_bills"]["summary"]["actual_cents"], 125000)
        finally:
            self._stop(process)

        # Restart the real app entry against the same database.
        process, url = self._start_web(port)
        try:
            with urllib.request.urlopen(url + "bills", timeout=3) as response:
                page = response.read().decode()
            self.assertIn("网页月租", page)
            self.assertIn("已支付", page)
            self.assertIn("网页房租扣款", page)
        finally:
            self._stop(process)


if __name__ == "__main__":
    unittest.main()
