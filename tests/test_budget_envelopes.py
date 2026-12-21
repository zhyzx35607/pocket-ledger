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
        self.temp = tempfile.TemporaryDirectory()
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

    def test_budget_copy_help_explains_target_month(self):
        result = subprocess.run(
            [sys.executable, "-m", "pocket_ledger", "budget", "copy", "--help"],
            cwd=ROOT, env=self.env, text=True, capture_output=True, check=True,
        )
        self.assertIn("目标月份 YYYY-MM；复制其上一个月的预算", result.stdout)
        result = subprocess.run(
            [sys.executable, "-m", "pocket_ledger", "budget", "--help"],
            cwd=ROOT, env=self.env, text=True, capture_output=True, check=True,
        )
        self.assertIn("复制上月预算到 2025-05", result.stdout)

    def test_category_budget_page_serves_delete_action(self):
        port = self._free_port()
        process, url = self._start_web(port)
        try:
            with urllib.request.urlopen(
                url + "category-budgets/assets/app.js", timeout=5
            ) as response:
                app = response.read().decode("utf-8")
            self.assertIn("data-delete-budget=", app)
            self.assertIn("此操作不可撤销", app)
            self.assertIn("method:'DELETE'", app)
        finally:
            self._stop(process)

    def test_dashboard_category_budget_overview_and_budget_edit(self):
        month = "2099-02"
        ledger = Ledger(self.db)
        ledger.add_transaction("2099-02-03", "午餐", -4550, "餐饮")
        ledger.add_transaction("2099-02-04", "旅行用品", -5750, "旅行")
        ledger.add_transaction("2099-02-05", "药品", -1200, "医疗")

        port = self._free_port()
        process, url = self._start_web(port)
        try:
            for category, amount in (("餐饮", 100), ("旅行", 50), ("预留", 40)):
                self._request(url, "/api/budgets", "POST", {
                    "month": month, "category": category, "amount": amount,
                })

            dashboard = self._request(url, f"/api/dashboard?month={month}")
            overview = {
                item["category"]: item for item in dashboard["category_budget_overview"]
            }
            self.assertEqual(set(overview), {"医疗", "旅行", "预留", "餐饮"})
            self.assertEqual(
                (overview["餐饮"]["budget_cents"], overview["餐饮"]["spent_cents"],
                 overview["餐饮"]["remaining_cents"], overview["餐饮"]["over_budget"]),
                (10000, 4550, 5450, False),
            )
            self.assertEqual(
                (overview["旅行"]["budget_cents"], overview["旅行"]["spent_cents"],
                 overview["旅行"]["remaining_cents"], overview["旅行"]["over_budget"]),
                (5000, 5750, -750, True),
            )
            self.assertEqual(
                (overview["预留"]["budget_cents"], overview["预留"]["spent_cents"],
                 overview["预留"]["remaining_cents"]),
                (4000, 0, 4000),
            )
            self.assertEqual(
                (overview["医疗"]["budget_cents"], overview["医疗"]["spent_cents"],
                 overview["医疗"]["status"]),
                (None, 1200, "未设置预算"),
            )

            self._request(url, "/api/budgets", "POST", {
                "month": month, "category": "旅行", "amount": 70,
            })
            updated = self._request(url, f"/api/dashboard?month={month}")
            updated_overview = {
                item["category"]: item for item in updated["category_budget_overview"]
            }
            self.assertEqual(
                (updated_overview["旅行"]["budget_cents"],
                 updated_overview["旅行"]["remaining_cents"],
                 updated_overview["旅行"]["status"]),
                (7000, 1250, "剩余 12.50 元"),
            )
            updated_budget = next(item for item in updated["budgets"] if item["category"] == "旅行")
            self.assertEqual((updated_budget["amount"], updated_budget["remaining"]), (70, 12.5))
        finally:
            self._stop(process)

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

    def test_budget_copy_and_active_state_shared_with_cli(self):
        port = self._free_port()
        process, url = self._start_web(port)
        try:
            for month, category, amount in (
                ("2099-02", "餐饮", 100),
                ("2099-02", "交通", 50),
                ("2099-03", "餐饮", 200),
            ):
                self._request(url, "/api/budgets", "POST", {
                    "month": month, "category": category, "amount": amount,
                })

            copied = self._request(url, "/api/budgets/copy", "POST", {"month": "2099-03"})
            self.assertEqual(copied, {"copied": 1, "skipped": 1})
            march = self._request(url, "/api/category-budgets?month=2099-03")["budgets"]
            self.assertEqual(
                [(item["category"], item["amount"], item["active"]) for item in march],
                [("交通", 50, True), ("餐饮", 200, True)],
            )

            cli_copy = self._cli("budget", "copy", "--month", "2099-04")
            self.assertIn("复制 2 项，跳过 0 项", cli_copy)
            april = self._request(url, "/api/category-budgets?month=2099-04")["budgets"]
            self.assertEqual(
                [(item["category"], item["amount"]) for item in april],
                [("交通", 50), ("餐饮", 200)],
            )

            deactivated = self._request(url, "/api/budgets/active", "POST", {
                "month": "2099-03", "category": "交通", "active": False,
            })
            self.assertEqual(deactivated, {"active": False})
            march_dashboard = self._request(url, "/api/dashboard?month=2099-03")
            self.assertEqual([item["category"] for item in march_dashboard["budgets"]], ["餐饮"])
            march_page = self._request(url, "/api/category-budgets?month=2099-03")["budgets"]
            traffic = next(item for item in march_page if item["category"] == "交通")
            self.assertFalse(traffic["active"])
            self.assertEqual(traffic["amount"], 50)
            overview = self._cli("overview", "--month", "2099-03")
            self.assertIn("餐饮｜预算 200.00 元", overview)
            self.assertNotIn("交通｜预算", overview)

            self._cli("budget", "deactivate", "--month", "2099-03", "--category", "餐饮")
            self.assertEqual(
                self._request(url, "/api/dashboard?month=2099-03")["budgets"],
                [],
            )
            self.assertIn("暂无分类预算", self._cli("overview", "--month", "2099-03"))

            self._cli("budget", "activate", "--month", "2099-03", "--category", "交通")
            self.assertEqual(
                [item["category"] for item in self._request(url, "/api/dashboard?month=2099-03")["budgets"]],
                ["交通"],
            )
            activated = self._request(url, "/api/budgets/active", "POST", {
                "month": "2099-03", "category": "餐饮", "active": True,
            })
            self.assertEqual(activated, {"active": True})
            march_dashboard = self._request(url, "/api/dashboard?month=2099-03")
            self.assertEqual([item["category"] for item in march_dashboard["budgets"]], ["交通", "餐饮"])
            self.assertIn("餐饮｜预算 200.00 元", self._cli("overview", "--month", "2099-03"))
        finally:
            self._stop(process)

    def test_split_transactions_count_toward_each_split_category_budget(self):
        month = "2099-02"
        ledger = Ledger(self.db)
        for category, amount in (("餐饮", 20), ("交通", 30), ("家庭支出", 50)):
            ledger.set_budget(month, category, amount)

        ledger.add_transaction(
            "2099-02-03",
            "超市采购",
            -4000,
            "家庭支出",
            splits=[
                {"category": "餐饮", "amount_cents": 1500},
                {"category": "交通", "amount_cents": 2500},
            ],
        )

        budgets = {item["category"]: item for item in ledger.budgets(month)}
        self.assertEqual(budgets["餐饮"]["spent_cents"], 1500)
        self.assertEqual(budgets["交通"]["spent_cents"], 2500)
        self.assertEqual(budgets["家庭支出"]["spent_cents"], 0)

    def test_category_budget_transaction_detail_api_returns_expense_and_received_refunds(self):
        ledger = Ledger(self.db)
        expense = ledger.add_transaction(
            "2099-02-20",
            "聚餐采购",
            -10000,
            "家庭支出",
            splits=[
                {"category": "餐饮", "amount_cents": 6000},
                {"category": "家庭用品", "amount_cents": 4000},
            ],
        )
        received_refund = ledger.register_refund(
            expense["id"],
            2500,
            date="2099-03-02",
            allocations=[
                {"category": "餐饮", "amount_cents": 1500},
                {"category": "家庭用品", "amount_cents": 1000},
            ],
        )
        pending_refund = ledger.register_refund(
            expense["id"], 1000, date="2099-03-03", pending=True,
        )
        ledger.set_budget("2099-02", "餐饮", 100)

        port = self._free_port()
        process, url = self._start_web(port)
        try:
            query = urllib.parse.urlencode({"month": "2099-02", "category": "餐饮"})
            detail = self._request(
                url, f"/api/category-budgets/transactions?{query}"
            )

            self.assertEqual(detail["month"], "2099-02")
            self.assertEqual(detail["category"], "餐饮")
            self.assertEqual(len(detail["transactions"]), 1)
            row = detail["transactions"][0]
            self.assertEqual(row["id"], expense["id"])
            self.assertEqual(row["date"], "2099-02-20")
            self.assertEqual(row["description"], "聚餐采购")
            self.assertEqual(row["gross_expense_cents"], 6000)
            self.assertEqual(row["refund_cents"], 1500)
            self.assertEqual(row["amount_cents"], 4500)
            self.assertEqual(
                row["refunds"],
                [{
                    "id": received_refund["id"],
                    "date": "2099-03-02",
                    "description": received_refund["description"],
                    "currency": "CNY",
                    "amount_cents": 1500,
                }],
            )
            self.assertNotIn(
                pending_refund["id"],
                [refund["id"] for refund in row["refunds"]],
            )

            empty_query = urllib.parse.urlencode({"month": "2099-02", "category": "交通"})
            empty_detail = self._request(
                url, f"/api/category-budgets/transactions?{empty_query}"
            )
            self.assertEqual(empty_detail["transactions"], [])
        finally:
            self._stop(process)

    def test_linked_refunds_reduce_original_month_budget_but_pending_refunds_do_not(self):
        ledger = Ledger(self.db)
        ledger.set_budget("2099-02", "餐饮", 150)
        ledger.set_budget("2099-03", "餐饮", 100)
        february_expense = ledger.add_transaction(
            "2099-02-20", "二月聚餐", -10000, "餐饮",
        )
        ledger.register_refund(
            february_expense["id"], 2500, date="2099-03-02",
        )
        ledger.register_refund(
            february_expense["id"], 1000, date="2099-03-03", pending=True,
        )
        ledger.add_transaction("2099-03-04", "三月午餐", -4000, "餐饮")

        february_budget = ledger.budgets("2099-02")[0]
        march_budget = ledger.budgets("2099-03")[0]
        self.assertEqual(february_budget["spent_cents"], 7500)
        self.assertEqual(february_budget["remaining_cents"], 7500)
        self.assertEqual(march_budget["spent_cents"], 4000)
        self.assertEqual(march_budget["remaining_cents"], 6000)


if __name__ == "__main__":
    unittest.main()
