"""真实网页入口的固定账单冒烟测试。"""

import datetime as dt
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse


ROOT = Path(__file__).resolve().parents[1]


class RecurringWebSmokeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.db = str(Path(self.temp.name) / "账本.sqlite3")
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            self.port = listener.getsockname()[1]
        self.start_server()

    def start_server(self):
        self.server = subprocess.Popen(
            [
                sys.executable, "-m", "pocket_ledger", "serve", "--db", self.db,
                "--host", "127.0.0.1", "--port", str(self.port),
            ],
            cwd=ROOT,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if self.server.poll() is not None:
                self.fail(f"网页服务意外退出：{self.server.stderr.read()}")
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.2):
                    return
            except OSError:
                time.sleep(0.1)
        self.fail("网页服务未能在限定时间内启动")

    def tearDown(self):
        self.stop_server()
        self.temp.cleanup()

    def stop_server(self):
        if not getattr(self, "server", None):
            return
        if self.server.poll() is None:
            self.server.terminate()
            try:
                self.server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.server.kill()
                self.server.wait(timeout=5)
        if self.server.stderr:
            self.server.stderr.close()
        self.server = None

    def request(self, method, path, fields=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        body = urlencode(fields).encode("utf-8") if fields is not None else None
        headers = {"Content-Type": "application/x-www-form-urlencoded"} if body is not None else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        result = response.status, response.headers, response.read()
        connection.close()
        return result

    def post_json(self, path, payload):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        body = json.dumps(payload).encode("utf-8")
        connection.request("POST", path, body=body, headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        result = response.status, response.headers, response.read()
        connection.close()
        return result

    def get(self, path):
        return self.request("GET", path)

    def dashboard(self, month):
        status, _, body = self.get(f"/api/dashboard?month={month}")
        self.assertEqual(status, 200)
        return json.loads(body)

    def accounts(self):
        status, _, body = self.get("/api/accounts")
        self.assertEqual(status, 200)
        return json.loads(body)["accounts"]

    def selected_month(self, body):
        page = body.decode("utf-8")
        marker = '<input type="month" name="month" value="'
        return page.split(marker, 1)[1].split('"', 1)[0]

    def monthly_section(self, body, month):
        page = body.decode("utf-8")
        year, month_number = month.split("-")
        heading = f"<section><h2>{year}年{int(month_number)}月账单清单</h2>"
        section = page.split(heading, 1)[1]
        return section.split("</section>", 1)[0]

    def assert_month_redirect(self, status, headers, month):
        self.assertEqual(status, 303)
        location = urlparse(headers["Location"])
        self.assertEqual(location.path, "/bills")
        self.assertEqual(parse_qs(location.query).get("month"), [month])

    def test_create_edit_view_and_pay_updates_monthly_expense(self):
        today = dt.date.today()
        month = today.strftime("%Y-%m")
        due_date = today.isoformat()

        status, _, body = self.post_json("/api/accounts", {
            "name": "临时工资卡", "opening_balance": "1000.00",
        })
        self.assertEqual(status, 201)
        account_id = json.loads(body)["account"]["id"]
        self.assertEqual(self.accounts()[0]["current_balance_cents"], 100000)

        status, _, home = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("固定账单与未来安排".encode(), home)
        status, _, bills_page = self.get("/bills")
        self.assertEqual(status, 200)
        self.assertIn("固定账单管理".encode(), bills_page)
        self.assertEqual(self.selected_month(bills_page), month)

        status, _, bills_page = self.get(f"/bills?month={month}")
        self.assertEqual(status, 200)
        self.assertEqual(self.selected_month(bills_page), month)
        self.assertIn(f"{today.year}年{today.month}月账单清单".encode(), bills_page)

        before = self.dashboard(month)
        self.assertEqual(before["summary"]["expenses"], 0)
        self.assertEqual(before["recurring_bills"]["summary"]["actual_expense_cents"], 0)

        status, headers, _ = self.request("POST", f"/bills/create?month={month}", {
            "name": "本月房租",
            "kind": "expense",
            "category": "住房",
            "amount": "128.50",
            "cadence": "monthly",
            "next_due": due_date,
            "account_id": str(account_id),
            "source_transaction_id": "",
        })
        self.assert_month_redirect(status, headers, month)

        status, _, bills_page = self.get(f"/bills?month={month}")
        self.assertEqual(status, 200)
        self.assertEqual(self.selected_month(bills_page), month)
        monthly_section = self.monthly_section(bills_page, month)
        self.assertIn("本月房租", monthly_section)
        self.assertIn(due_date, monthly_section)
        self.assertIn("即将到期", monthly_section)

        created = self.dashboard(month)
        scheduled = next(
            item for item in created["recurring_bills"]["month_occurrences"]
            if item["name"] == "本月房租" and item["due_date"] == due_date
        )
        self.assertEqual((scheduled["status"], scheduled["amount_cents"]), ("pending", 12850))
        self.assertEqual(scheduled["account_id"], account_id)
        status, _, bills_page = self.get(f"/bills?month={month}")
        self.assertEqual(status, 200)
        self.assertIn(b'list="ledger-categories"', bills_page)
        self.assertIn('value="住房"'.encode(), bills_page)
        status, _, home = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn(b'list="recurringCategoryChoices"', home)
        self.assertIn(b"/bills/preview/${encodeURIComponent(item.bill_id)}", home)
        bill_id = scheduled["bill_id"]

        status, headers, _ = self.request("POST", f"/bills/edit/{bill_id}?month={month}", {
            "name": "本月房租（已调整）",
            "kind": "expense",
            "category": "住房",
            "amount": "130.00",
            "cadence": "monthly",
            "next_due": due_date,
        })
        self.assert_month_redirect(status, headers, month)

        status, _, bills_page = self.get(f"/bills?month={month}")
        self.assertEqual(status, 200)
        self.assertEqual(self.selected_month(bills_page), month)
        monthly_section = self.monthly_section(bills_page, month)
        self.assertIn("本月房租（已调整）", monthly_section)
        self.assertIn("即将到期", monthly_section)
        edited = self.dashboard(month)
        scheduled = next(
            item for item in edited["recurring_bills"]["month_occurrences"]
            if item["bill_id"] == bill_id and item["due_date"] == due_date
        )
        self.assertEqual((scheduled["status"], scheduled["amount_cents"]), ("pending", 13000))

        month_start = dt.date(today.year, today.month, 1)
        previous_month = (month_start - dt.timedelta(days=1)).strftime("%Y-%m")
        next_month = (month_start + dt.timedelta(days=32)).replace(day=1).strftime("%Y-%m")
        previous_dashboard = self.dashboard(previous_month)
        self.assertEqual(previous_dashboard["recurring_bills"]["month_occurrences"], [])
        next_dashboard = self.dashboard(next_month)
        next_scheduled = next(
            item for item in next_dashboard["recurring_bills"]["month_occurrences"]
            if item["bill_id"] == bill_id
        )
        self.assertEqual(next_scheduled["status"], "pending")
        self.assertTrue(all(
            item["due_date"].startswith(next_month)
            for item in next_dashboard["recurring_bills"]["month_occurrences"]
        ))

        generation_fields = {
            "occurrence_date": due_date,
            "amount": "129.75",
            "transaction_date": due_date,
            "category": "其他支出",
            "account_id": str(account_id),
        }
        status, _, preview = self.request(
            "POST", f"/bills/preview/{bill_id}?month={month}", generation_fields,
        )
        self.assertEqual(status, 200)
        preview_page = preview.decode("utf-8")
        self.assertIn("生成前核对", preview_page)
        self.assertIn(f'action="/bills/generate/{bill_id}', preview_page)

        previewed = self.dashboard(month)
        self.assertEqual(previewed["transactions"], [])
        self.assertEqual(previewed["summary"]["expenses"], 0)
        self.assertEqual(previewed["recurring_bills"]["summary"]["actual_expense_cents"], 0)
        self.assertEqual(self.accounts()[0]["current_balance_cents"], 100000)

        status, headers, _ = self.request(
            "POST", f"/bills/generate/{bill_id}?month={month}", generation_fields,
        )
        self.assert_month_redirect(status, headers, month)

        status, _, bills_page = self.get(f"/bills?month={month}")
        self.assertEqual(status, 200)
        self.assertEqual(self.selected_month(bills_page), month)
        monthly_section = self.monthly_section(bills_page, month)
        self.assertIn("本月房租（已调整）", monthly_section)
        self.assertIn("已支付", monthly_section)

        paid = self.dashboard(month)
        paid_bill = next(
            item for item in paid["recurring_bills"]["month_occurrences"]
            if item["bill_id"] == bill_id and item["due_date"] == due_date
        )
        self.assertEqual(paid_bill["status"], "paid")
        self.assertEqual(paid["summary"]["expenses"], 129.75)
        self.assertEqual(paid["recurring_bills"]["summary"]["actual_expense_cents"], 12975)
        transaction = next(tx for tx in paid["transactions"] if tx["description"] == "本月房租（已调整）")
        self.assertEqual((transaction["date"], transaction["amount_cents"], transaction["category"]),
                         (due_date, -12975, "其他支出"))
        self.assertEqual(transaction["account_id"], account_id)
        self.assertEqual(self.accounts()[0]["current_balance_cents"], 87025)

    def test_paused_bill_is_excluded_from_due_lists(self):
        today = dt.date.today()
        month = today.strftime("%Y-%m")
        due_date = today.isoformat()
        status, headers, _ = self.request("POST", f"/bills/create?month={month}", {
            "name": "暂停的订阅",
            "kind": "expense",
            "category": "订阅",
            "amount": "29.00",
            "cadence": "monthly",
            "next_due": due_date,
            "source_transaction_id": "",
        })
        self.assert_month_redirect(status, headers, month)
        bill = next(
            item for item in self.dashboard(month)["recurring_bills"]["month_occurrences"]
            if item["name"] == "暂停的订阅"
        )

        status, headers, _ = self.request("POST", f"/bills/pause/{bill['bill_id']}?month={month}", {
            "paused": "1",
        })
        self.assert_month_redirect(status, headers, month)

        dashboard = self.dashboard(month)
        self.assertNotIn("暂停的订阅", {item["name"] for item in dashboard["recurring_bills"]["month_occurrences"]})
        self.assertNotIn("暂停的订阅", {item["name"] for item in dashboard["recurring_bills"]["upcoming"]})
        status, _, page = self.get(f"/bills?month={month}")
        self.assertEqual(status, 200)
        self.assertIn("暂停的订阅".encode(), page)
        self.assertIn("已暂停".encode(), page)


if __name__ == "__main__":
    unittest.main()
