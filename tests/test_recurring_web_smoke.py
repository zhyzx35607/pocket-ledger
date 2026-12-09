"""真实网页入口的固定账单冒烟测试。"""

import datetime as dt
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
        if self.server.poll() is None:
            self.server.terminate()
            try:
                self.server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.server.kill()
                self.server.wait(timeout=5)
        if self.server.stderr:
            self.server.stderr.close()
        self.temp.cleanup()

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

    def test_create_preview_adjust_and_generate_once(self):
        status, _, page = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("固定账单与未来安排".encode(), page)
        status, _, bills_page = self.get("/bills")
        self.assertEqual(status, 200)
        self.assertIn("固定账单管理".encode(), bills_page)

        due = (dt.date.today() + dt.timedelta(days=8)).isoformat()
        status, headers, _ = self.request("POST", "/bills/create", {
            "name": "每月房租",
            "kind": "expense",
            "category": "住房",
            "amount": "2800.00",
            "cadence": "monthly",
            "next_due": due,
            "source_transaction_id": "",
        })
        self.assertEqual(status, 303)
        self.assertTrue(urlparse(headers["Location"]).path == "/bills")

        status, _, dashboard = self.get(f"/api/dashboard?month={dt.date.today():%Y-%m}")
        self.assertEqual(status, 200)
        schedule = json.loads(dashboard)["recurring_bills"]["upcoming"]
        rent = next(item for item in schedule if item["name"] == "每月房租")
        self.assertEqual((rent["due_date"], rent["amount_cents"], rent["status"]), (due, 280000, "pending"))
        status, _, bills_page = self.get("/bills")
        self.assertEqual(status, 200)
        self.assertIn(due.encode(), bills_page)
        self.assertIn("2,800.00".encode(), bills_page)

        payment = {"occurrence_date": due, "amount": "2900.00", "transaction_date": due}
        status, _, _ = self.request("POST", "/bills/generate/1", payment)
        self.assertEqual(status, 303)
        status, headers, _ = self.request("POST", "/bills/generate/1", payment)
        self.assertEqual(status, 303)
        notice = parse_qs(urlparse(headers["Location"]).query)["notice"][0]
        self.assertIn("操作失败", notice)

        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT amount_cents FROM transactions").fetchall(), [(-290000,)])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM bill_payments").fetchone(), (1,))


if __name__ == "__main__":
    unittest.main()
