"""真实命令行与网页入口的固定账单冒烟流程。"""

import calendar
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
from datetime import date, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def cli_command(*args):
    entrypoint = os.environ.get("POCKET_LEDGER_CLI")
    if entrypoint:
        return [entrypoint, *args]
    return [sys.executable, "-m", "pocket_ledger", *args]


class CliHelpSmokeTest(unittest.TestCase):
    def test_cli_help_uses_simplified_chinese(self):
        for command in (
            ("--help",),
            ("split-set", "--help"),
            ("transfer", "add", "--help"),
            ("transaction", "compare-months", "--help"),
        ):
            result = subprocess.run(
                cli_command(*command),
                cwd=ROOT, text=True, capture_output=True, check=True,
            )
            self.assertIn("用法：", result.stdout)
            self.assertIn("选项:", result.stdout)
            self.assertIn("显示帮助信息并退出", result.stdout)
            self.assertNotIn("show this help message", result.stdout)
            if command[:2] == ("transfer", "add"):
                self.assertIn("--from-account 转出账户编号", result.stdout)
                self.assertIn("--to-account 转入账户编号", result.stdout)
            if command == ("split-set", "--help"):
                self.assertIn("拆分明细，可重复填写", result.stdout)
                self.assertIn("仅支出，至少两项，每项为正且合计须等于原支出", result.stdout)
                self.assertIn("金额单位为元，最多两位小数", result.stdout)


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
        cli_env = self.env.copy()
        cli_cwd = ROOT
        if cli_env.get("POCKET_LEDGER_CLI"):
            # Exercise the installed package without importing from the checkout.
            cli_env.pop("PYTHONPATH", None)
            cli_cwd = self.root
        result = subprocess.run(
            cli_command(*args, "--db", self.db),
            cwd=cli_cwd, env=cli_env, text=True, capture_output=True, check=True,
        )
        return result.stdout

    def test_cli_import_link_restart_dates_pause_and_amount_separation(self):
        source = self.root / "房租.csv"
        with source.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            writer.writerow(["日期", "摘要", "金额", "分类"])
            writer.writerow(["2026-12-01", "十二月房租", "-2800", "住房"])
        self.cli("import", str(source), "--yes")
        added = self.cli("bill", "add", "--from-transaction", "1", "--cadence", "monthly", "--next-due", "2027-01-15")
        self.assertIn("十二月房租", added)
        before = self.cli("overview", "--month", "2027-01")
        self.assertIn("预计支出 2,800.00 元", before)
        self.assertIn("已关联实际收支 0.00 元", before)

        self.cli("bill", "edit", "1", "--next-due", "2027-01-20")
        self.cli("transaction", "add", "--date", "2027-01-20", "--description", "房租实际扣款", "--amount", "-2800")
        self.cli("bill", "link", "1", "2")
        paid = self.cli("upcoming", "--from-date", "2027-01-01", "--days", "31")
        self.assertIn("2027-01-20", paid)
        self.assertIn("已支付", paid)
        paid_summary = self.cli("overview", "--month", "2027-01")
        self.assertIn("已关联实际收支 2,800.00 元", paid_summary)
        self.assertIn("2027-02-20", self.cli("bill", "list"))
        self.assertIn("已支付", self.cli("bill", "history"))

        self.cli("bill", "unlink", "1", "2")
        self.assertIn("待支付", self.cli("upcoming", "--from-date", "2027-01-01", "--days", "31"))
        self.assertIn("已关联实际收支 0.00 元", self.cli("overview", "--month", "2027-01"))
        self.cli("bill", "link", "1", "2")

        # January 31 clamps to February's final day and retains the day-31 anchor.
        self.cli("bill", "add", "--name", "月底月租", "--amount", "900", "--cadence", "monthly", "--next-due", "2027-01-31")
        february = self.cli("upcoming", "--from-date", "2027-02-01", "--days", "28")
        self.assertIn("2027-02-28", february)
        self.assertIn("预计支出 3,700.00 元", self.cli("overview", "--month", "2027-02"))
        self.assertIn("2028-02-29", self.cli("upcoming", "--from-date", "2028-02-01", "--days", "29"))
        self.cli("bill", "pause", "2")
        paused = self.cli("upcoming", "--from-date", "2027-02-01", "--days", "28")
        self.assertNotIn("月底月租", paused)
        self.assertIn("预计支出 2,800.00 元", self.cli("overview", "--month", "2027-02"))

    def test_cli_subscription_and_yearly_bill_lifecycle(self):
        self.cli(
            "bill", "add", "--name", "音乐订阅", "--amount", "12.99",
            "--cadence", "monthly", "--next-due", "2027-05-01",
        )
        self.cli(
            "bill", "add", "--name", "年度保险", "--amount", "2400",
            "--cadence", "yearly", "--next-due", "2027-05-30",
        )
        self.cli("bill", "edit", "1", "--name", "音乐订阅已调整", "--amount", "15.90", "--next-due", "2027-05-03")
        self.cli(
            "transaction", "add", "--date", "2027-05-03",
            "--description", "音乐订阅扣款", "--amount", "-15.90",
        )
        self.cli("bill", "link", "1", "1")

        may_schedule = self.cli("upcoming", "--from-date", "2027-05-01", "--days", "30")
        self.assertIn("2027-05-03｜音乐订阅已调整", may_schedule)
        self.assertIn("已支付", may_schedule)
        self.assertIn("2027-05-30｜年度保险", may_schedule)
        self.cli(
            "bill", "add", "--name", "窗口外账单", "--amount", "1",
            "--cadence", "yearly", "--next-due", "2027-05-31",
        )
        self.assertNotIn("窗口外账单", self.cli("upcoming", "--from-date", "2027-05-01", "--days", "30"))
        self.cli("bill", "delete", "3")
        summary = self.cli("overview", "--month", "2027-05")
        self.assertIn("预计支出 2,400.00 元", summary)
        self.assertIn("已关联实际收支 15.90 元", summary)
        self.assertIn("2027-06-03", self.cli("bill", "list"))

        self.cli(
            "transaction", "add", "--date", "2027-05-30",
            "--description", "年度保险扣款", "--amount", "-2400",
        )
        self.cli("bill", "link", "2", "2")
        self.assertIn("2028-05-30", self.cli("bill", "list"))
        self.cli("bill", "unlink", "2", "2")
        self.assertIn("2027-05-30", self.cli("bill", "list"))

        self.cli("bill", "unlink", "1", "1")
        unlinked_schedule = self.cli("upcoming", "--from-date", "2027-05-01", "--days", "30")
        self.assertIn("2027-05-03｜音乐订阅已调整", unlinked_schedule)
        self.assertIn("待支付", unlinked_schedule)
        unlinked_summary = self.cli("overview", "--month", "2027-05")
        self.assertIn("预计支出 2,415.90 元", unlinked_summary)
        self.assertIn("已关联实际收支 0.00 元", unlinked_summary)

        self.cli("bill", "pause", "1")
        self.assertNotIn("音乐订阅已调整", self.cli("upcoming", "--from-date", "2027-05-01", "--days", "30"))
        self.cli("bill", "resume", "1")
        self.assertIn("音乐订阅已调整", self.cli("upcoming", "--from-date", "2027-05-01", "--days", "30"))
        self.cli("bill", "pause", "2")
        self.assertNotIn("年度保险", self.cli("upcoming", "--from-date", "2027-05-01", "--days", "30"))
        self.cli("bill", "resume", "2")
        self.assertIn("年度保险", self.cli("upcoming", "--from-date", "2027-05-01", "--days", "30"))

        self.cli("bill", "delete", "2")
        remaining = self.cli("bill", "list")
        self.assertIn("音乐订阅已调整", remaining)
        self.assertNotIn("年度保险", remaining)

    def test_cli_weekly_schedule_advances_by_seven_days(self):
        self.cli(
            "bill", "add", "--name", "每周云盘订阅", "--amount", "5.00",
            "--cadence", "weekly", "--next-due", "2027-05-01",
        )
        schedule = self.cli("upcoming", "--from-date", "2027-05-01", "--days", "8")
        dates = [line.split("｜", 1)[0] for line in schedule.strip().splitlines()]
        self.assertEqual(dates, ["2027-05-01", "2027-05-08"])

    @staticmethod
    def _free_port():
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    def _start_web(self, port):
        log_path = self.root / f"web-{port}.log"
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
        log = log_path.read_text(encoding="utf-8")
        self.fail(f"网页未能在时限内启动：{log}")

    @staticmethod
    def _post(url, path, fields):
        data = urllib.parse.urlencode(fields).encode()
        request = urllib.request.Request(url.rstrip("/") + path, data=data, method="POST")
        with urllib.request.urlopen(request, timeout=15) as response:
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
        today_date = date.today()
        today = today_date.isoformat()
        summary_month = today[:7]
        next_annual_due = date(
            today_date.year + 1,
            today_date.month,
            min(today_date.day, calendar.monthrange(today_date.year + 1, today_date.month)[1]),
        )
        port = self._free_port()
        process, url = self._start_web(port)
        try:
            with urllib.request.urlopen(url + "bills", timeout=15) as response:
                self.assertIn("新增固定账单", response.read().decode())
            self._post(url, "/bills/transaction", {
                "date": today, "description": "网页房租扣款", "amount": "1250.00",
            })
            with urllib.request.urlopen(url + "transactions/1", timeout=15) as response:
                detail = response.read().decode()
            self.assertIn("/bills?from_transaction=1", detail)
            with urllib.request.urlopen(url + "bills?from_transaction=1", timeout=15) as response:
                prefilled = response.read().decode()
            self.assertIn('value="网页房租扣款"', prefilled)
            self.assertIn('value="1250.00"', prefilled)
            self.assertRegex(prefilled, r'<option value="1"[^>]*selected')
            self._post(url, "/bills/create", {
                "name": "网页月租", "amount": "1250.00", "cadence": "monthly",
                "next_due": today, "source_transaction_id": "1",
            })
            self._post(url, "/bills/create", {
                "name": "网页订阅", "amount": "12.99", "cadence": "monthly",
                "next_due": today, "source_transaction_id": "",
            })
            self._post(url, "/bills/create", {
                "name": "网页年度保险", "amount": "2400.00", "cadence": "yearly",
                "next_due": today, "source_transaction_id": "",
            })
            with urllib.request.urlopen(url + "bills", timeout=15) as response:
                self.assertIn("来源交易 #1", response.read().decode())
            with urllib.request.urlopen(url + "api/dashboard?month=" + summary_month, timeout=15) as response:
                before = json.loads(response.read())
            self.assertEqual(before["summary"]["expenses"], 1250)
            self.assertEqual(before["recurring_bills"]["summary"]["projected_cents"], 366299)
            self.assertEqual(before["recurring_bills"]["summary"]["actual_cents"], 0)
            self.assertEqual({item["name"] for item in before["recurring_bills"]["upcoming"]}, {
                "网页月租", "网页订阅", "网页年度保险",
            })

            for name, days in (("网页窗口内账单", 29), ("网页窗口外账单", 30)):
                self._post(url, "/bills/create", {
                    "name": name, "amount": "1.00", "cadence": "yearly",
                    "next_due": (today_date + timedelta(days=days)).isoformat(), "source_transaction_id": "",
                })
            with urllib.request.urlopen(url + "api/dashboard?month=" + summary_month, timeout=15) as response:
                window = json.loads(response.read())
            window_names = {item["name"] for item in window["recurring_bills"]["upcoming"]}
            self.assertIn("网页窗口内账单", window_names)
            self.assertNotIn("网页窗口外账单", window_names)
            self._post(url, "/bills/delete/4", {})
            self._post(url, "/bills/delete/5", {})

            self._post(url, "/bills/edit/2", {
                "name": "网页订阅已调整", "amount": "15.99", "cadence": "monthly", "next_due": today,
            })
            page = self._post(url, "/bills/pause/2", {"paused": "1"})
            self.assertIn("已暂停", page)
            with urllib.request.urlopen(url + "api/dashboard?month=" + summary_month, timeout=15) as response:
                paused = json.loads(response.read())
            self.assertNotIn("网页订阅已调整", {item["name"] for item in paused["recurring_bills"]["upcoming"]})
            self._post(url, "/bills/pause/2", {"paused": "0"})

            page = self._post(url, "/bills/link/1", {"transaction_id": "1", "occurrence_date": today})
            self.assertIn("网页月租", page)
            self.assertIn("已支付", page)
            with urllib.request.urlopen(url + "api/dashboard?month=" + summary_month, timeout=15) as response:
                dashboard = json.loads(response.read())
            self.assertEqual(dashboard["summary"]["expenses"], 1250)
            self.assertEqual(dashboard["recurring_bills"]["summary"]["actual_cents"], 125000)
            self.assertEqual(dashboard["recurring_bills"]["summary"]["projected_cents"], 241599)
            self.assertEqual({item["name"] for item in dashboard["recurring_bills"]["upcoming"]}, {
                "网页月租", "网页订阅已调整", "网页年度保险",
            })

            page = self._post(url, "/bills/unlink/1", {"occurrence_date": today})
            self.assertIn("关联已解除", page)
            with urllib.request.urlopen(url + "api/dashboard?month=" + summary_month, timeout=15) as response:
                unlinked = json.loads(response.read())
            self.assertEqual(unlinked["recurring_bills"]["summary"]["actual_cents"], 0)
            self.assertEqual(unlinked["recurring_bills"]["summary"]["projected_cents"], 366599)
            self._post(url, "/bills/link/1", {"transaction_id": "1", "occurrence_date": today})

            self._post(url, "/bills/transaction", {
                "date": today, "description": "网页年度保险扣款", "amount": "2400.00",
            })
            page = self._post(url, "/bills/link/3", {"transaction_id": "2", "occurrence_date": today})
            self.assertIn("已支付", page)
            with urllib.request.urlopen(url + "bills", timeout=15) as response:
                page = response.read().decode()
            self.assertIn(next_annual_due.isoformat(), page)
            with urllib.request.urlopen(url + "api/dashboard?month=" + summary_month, timeout=15) as response:
                annual_paid = json.loads(response.read())
            self.assertEqual(annual_paid["recurring_bills"]["summary"]["projected_cents"], 1599)
            self.assertEqual(annual_paid["recurring_bills"]["summary"]["actual_cents"], 365000)

            page = self._post(url, "/bills/unlink/3", {"occurrence_date": today})
            self.assertIn("关联已解除", page)
            with urllib.request.urlopen(url + "bills", timeout=15) as response:
                page = response.read().decode()
            self.assertIn(today, page)
            with urllib.request.urlopen(url + "api/dashboard?month=" + summary_month, timeout=15) as response:
                annual_unlinked = json.loads(response.read())
            self.assertEqual(annual_unlinked["recurring_bills"]["summary"]["projected_cents"], 241599)
            self.assertEqual(annual_unlinked["recurring_bills"]["summary"]["actual_cents"], 125000)
            self._post(url, "/bills/link/3", {"transaction_id": "2", "occurrence_date": today})

            self._post(url, "/bills/delete/2", {})
            with urllib.request.urlopen(url + "bills", timeout=15) as response:
                page = response.read().decode()
            self.assertNotIn("网页订阅已调整", page)

            # The CLI opens the same SQLite file as the live web process.
            cli_bills = self.cli("bill", "list")
            cli_transactions = self.cli("transaction", "list")
            self.assertIn("网页月租", cli_bills)
            self.assertIn("网页年度保险", cli_bills)
            self.assertIn("网页房租扣款", cli_transactions)
            self.assertIn("网页年度保险扣款", cli_transactions)
            self.cli("bill", "unlink", "1", "1")
            with urllib.request.urlopen(url + "api/dashboard?month=" + summary_month, timeout=15) as response:
                cli_unlinked = json.loads(response.read())
            self.assertEqual(cli_unlinked["recurring_bills"]["summary"]["projected_cents"], 125000)
            self.assertEqual(cli_unlinked["recurring_bills"]["summary"]["actual_cents"], 240000)
            self.cli("bill", "link", "1", "1")
        finally:
            self._stop(process)

        # Restart the real app entry against the same database.
        process, url = self._start_web(port)
        try:
            with urllib.request.urlopen(url + "bills", timeout=15) as response:
                page = response.read().decode()
            self.assertIn("网页月租", page)
            self.assertIn("已支付", page)
            self.assertIn("网页房租扣款", page)
            self.assertIn("网页年度保险", page)
            with urllib.request.urlopen(url + "api/dashboard?month=" + summary_month, timeout=15) as response:
                restarted = json.loads(response.read())
            self.assertEqual(restarted["summary"]["expenses"], 3650)
            self.assertEqual(restarted["recurring_bills"]["summary"]["projected_cents"], 0)
            self.assertEqual(restarted["recurring_bills"]["summary"]["actual_cents"], 365000)
            self.assertEqual({item["name"] for item in restarted["recurring_bills"]["upcoming"]}, {
                "网页月租", "网页年度保险",
            })
            # After the web server restart, fresh CLI processes still read the same bills,
            # payment links, transactions, and monthly totals from that database.
            self.assertIn("网页月租", self.cli("bill", "list"))
            self.assertIn(next_annual_due.isoformat(), self.cli("bill", "list"))
            self.assertIn("真实交易 #1", self.cli("bill", "history"))
            self.assertIn("网页年度保险扣款", self.cli("transaction", "list"))
            cli_summary = self.cli("overview", "--month", summary_month)
            self.assertIn("预计支出 0.00 元", cli_summary)
            self.assertIn("已关联实际收支 3,650.00 元", cli_summary)
        finally:
            self._stop(process)


if __name__ == "__main__":
    unittest.main()
