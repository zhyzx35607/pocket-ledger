"""真实网页入口的固定账单冒烟测试。"""

import datetime as dt
import calendar
import http.client
import json
import os
import sqlite3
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
        for _ in range(100):
            if self.server.poll() is not None:
                self.fail(f"网页服务意外退出：{self.server.stderr.read()}")
            try:
                status, _, _ = self.get("/")
                if status == 200:
                    break
            except OSError:
                time.sleep(0.05)
        else:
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
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        body = urlencode(fields).encode("utf-8") if fields is not None else None
        headers = {"Content-Type": "application/x-www-form-urlencoded"} if body is not None else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        result = response.status, response.headers, response.read()
        connection.close()
        return result

    def get(self, path):
        return self.request("GET", path)

    def request_json(self, method, path, payload):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        connection.request(method, path, body=body, headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        result = response.status, response.headers, response.read()
        connection.close()
        return result

    def bill_id(self, name):
        with sqlite3.connect(self.db) as db:
            row = db.execute("SELECT id FROM bills WHERE name = ?", (name,)).fetchone()
        self.assertIsNotNone(row, f"账单未创建：{name}")
        return row[0]

    def test_recurring_schedule_payment_skip_reopen_and_restart(self):
        status, _, page = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("固定账单与未来安排".encode(), page)
        status, _, bills_page = self.get("/bills")
        self.assertEqual(status, 200)
        self.assertIn("固定账单管理".encode(), bills_page)

        status, _, account_body = self.request_json("POST", "/api/accounts", {
            "name": "日常账户", "opening_balance": "0.00",
        })
        self.assertEqual(status, 201)
        account_id = json.loads(account_body)["account"]["id"]

        today = dt.date.today()
        month_end = calendar.monthrange(today.year, today.month)[1]
        monthly_due_date = dt.date(today.year, today.month, month_end)
        weekly_due_date = today + dt.timedelta(days=7)
        yearly_due_date = today + dt.timedelta(days=20)
        bill_specs = [
            ("月底房租", "2800.00", "monthly", monthly_due_date),
            ("每周菜箱", "12.50", "weekly", weekly_due_date),
            ("年度域名", "120.00", "yearly", yearly_due_date),
        ]
        for name, amount, cadence, due_date in bill_specs:
            status, headers, _ = self.request("POST", "/bills/create", {
                "name": name,
                "kind": "expense",
                "category": "住房" if cadence == "monthly" else "生活",
                "amount": amount,
                "cadence": cadence,
                "next_due": due_date.isoformat(),
                "source_transaction_id": "",
            })
            self.assertEqual(status, 303)
            self.assertEqual(urlparse(headers["Location"]).path, "/bills")

        rent_id = self.bill_id("月底房租")
        weekly_id = self.bill_id("每周菜箱")
        annual_id = self.bill_id("年度域名")

        status, _, dashboard = self.get(f"/api/dashboard?month={dt.date.today():%Y-%m}")
        self.assertEqual(status, 200)
        schedule = json.loads(dashboard)["recurring_bills"]["upcoming"]
        if monthly_due_date <= today + dt.timedelta(days=29):
            self.assertTrue(any(item["name"] == "月底房租" and item["due_date"] == monthly_due_date.isoformat()
                                for item in schedule))
        self.assertTrue(any(item["name"] == "每周菜箱" and item["cadence"] == "weekly" for item in schedule))
        annual = next(item for item in schedule if item["bill_id"] == annual_id)
        self.assertEqual((annual["due_date"], annual["amount_cents"], annual["status"]),
                         (yearly_due_date.isoformat(), 12000, "pending"))
        horizon_end = today + dt.timedelta(days=29)
        expected_total = sum(item["amount_cents"] for item in schedule if item["status"] == "pending")
        expected_by_date = 1250 * sum(
            1 for offset in range(7, 30, 7) if weekly_due_date + dt.timedelta(days=offset - 7) <= horizon_end
        ) + 12000
        if today <= monthly_due_date <= horizon_end:
            expected_by_date += 280000
        self.assertEqual(expected_total, expected_by_date)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM transactions").fetchone(), (0,))

        status, _, bills_page = self.get("/bills")
        self.assertEqual(status, 200)
        self.assertIn(monthly_due_date.isoformat().encode(), bills_page)
        self.assertIn("2,800.00".encode(), bills_page)

        payment = {
            "occurrence_date": monthly_due_date.isoformat(),
            "amount": "2900.00",
            "transaction_date": monthly_due_date.isoformat(),
            "account_id": str(account_id),
            "category": "实际住房支出",
        }
        status, _, _ = self.request("POST", f"/bills/generate/{rent_id}", payment)
        self.assertEqual(status, 303)
        status, headers, _ = self.request("POST", f"/bills/generate/{rent_id}", payment)
        self.assertEqual(status, 303)
        notice = parse_qs(urlparse(headers["Location"]).query)["notice"][0]
        self.assertIn("操作失败", notice)
        status, _, dashboard = self.get(f"/api/dashboard?month={today:%Y-%m}")
        self.assertEqual(status, 200)
        transactions = json.loads(dashboard)["transactions"]
        actual_transaction = next(tx for tx in transactions if tx["description"] == "月底房租")
        self.assertEqual(
            (actual_transaction["date"], actual_transaction["amount_cents"], actual_transaction["account_id"], actual_transaction["category"]),
            (monthly_due_date.isoformat(), -290000, account_id, "实际住房支出"),
        )
        transaction_id = actual_transaction["id"]

        first_weekly_due = weekly_due_date.isoformat()
        annual_due = yearly_due_date.isoformat()
        status, _, _ = self.request("POST", f"/bills/skip/{weekly_id}", {
            "occurrence_date": first_weekly_due,
        })
        self.assertEqual(status, 303)
        status, _, dashboard = self.get(f"/api/dashboard?month={today:%Y-%m}")
        self.assertEqual(status, 200)
        schedule = json.loads(dashboard)["recurring_bills"]["upcoming"]
        skipped = next(item for item in schedule if item["bill_id"] == weekly_id and item["due_date"] == first_weekly_due)
        self.assertEqual(skipped["status"], "skipped")

        status, _, _ = self.request("POST", f"/bills/reopen/{weekly_id}", {
            "occurrence_date": first_weekly_due,
        })
        self.assertEqual(status, 303)
        status, _, _ = self.request("POST", f"/bills/skip/{annual_id}", {
            "occurrence_date": annual_due,
        })
        self.assertEqual(status, 303)

        self.stop_server()
        self.start_server()
        status, _, page = self.get("/")
        self.assertEqual(status, 200)
        status, _, dashboard = self.get(f"/api/dashboard?month={today:%Y-%m}")
        self.assertEqual(status, 200)
        schedule = json.loads(dashboard)["recurring_bills"]["upcoming"]
        reopened = next(item for item in schedule if item["bill_id"] == weekly_id and item["due_date"] == first_weekly_due)
        still_skipped = next(item for item in schedule if item["bill_id"] == annual_id and item["due_date"] == annual_due)
        self.assertEqual(reopened["status"], "pending")
        self.assertEqual(still_skipped["status"], "skipped")
        if monthly_due_date <= today + dt.timedelta(days=29):
            paid = next(item for item in schedule if item["bill_id"] == rent_id and item["due_date"] == monthly_due_date.isoformat())
            self.assertEqual(paid["status"], "paid")
        transactions = json.loads(dashboard)["transactions"]
        self.assertEqual(len(transactions), 1)
        self.assertEqual(transactions[0]["id"], transaction_id)

        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute(
                "SELECT amount_cents, account_id, category FROM transactions"
            ).fetchall(), [(-290000, account_id, "实际住房支出")])
            self.assertEqual(db.execute("SELECT transaction_id FROM bill_payments").fetchone(), (transaction_id,))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM bill_skips").fetchone(), (1,))
            next_month_year = today.year + (today.month == 12)
            next_month = today.month % 12 + 1
            next_month_day = min(month_end, calendar.monthrange(next_month_year, next_month)[1])
            expected_next_month = dt.date(next_month_year, next_month, next_month_day).isoformat()
            self.assertEqual(db.execute("SELECT next_due_date FROM bills WHERE id = ?", (rent_id,)).fetchone(),
                             (expected_next_month,))


if __name__ == "__main__":
    unittest.main()
