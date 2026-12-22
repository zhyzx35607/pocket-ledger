"""月度分类对比的网页和 JSON 路由测试。"""

import http.client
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


class MonthCategoryComparisonWebTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = str(Path(self.temp.name) / "ledger.sqlite3")
        self.category = "食品 / 日常 & 咖啡"
        ledger = Ledger(self.db)
        self.base_expense = ledger.add_transaction(
            "2026-01-10", "一月采购", -10000, self.category
        )
        self.refund = ledger.register_refund(
            self.base_expense["id"], 2000, date="2026-03-02", description="采购退款"
        )
        ledger.add_transaction("2026-01-12", "交通卡", -5000, "交通")
        self.comparison_expense = ledger.add_transaction(
            "2026-02-05", "二月采购", -4000, self.category
        )
        ledger.add_transaction("2026-02-06", "书籍", -2000, "阅读")
        self.dollar_expense = ledger.add_transaction(
            "2026-02-07", "外币采购", -1100, self.category, currency="USD"
        )

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(ROOT) + os.pathsep + environment.get("PYTHONPATH", "")
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        self.server = subprocess.Popen(
            [sys.executable, "-m", "pocket_ledger", "serve", "--db", self.db, "--port", str(self.port)],
            cwd=ROOT,
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(self._stop_server)
        self.base_url = f"http://127.0.0.1:{self.port}"
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.server.poll() is not None:
                error = self.server.stderr.read().decode("utf-8", errors="replace")
                self.fail(f"网页服务意外退出：{error}")
            try:
                with urllib.request.urlopen(self.base_url + "/", timeout=0.5) as response:
                    if response.status == 200:
                        return
            except (urllib.error.URLError, TimeoutError):
                time.sleep(0.05)
        self.fail("网页服务未能启动")

    def _stop_server(self):
        self.server.terminate()
        try:
            self.server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.server.kill()
            self.server.wait(timeout=5)
        self.server.stderr.close()

    def _get(self, path, **params):
        if params:
            path += "?" + urllib.parse.urlencode(params)
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            return response.status, response.headers, response.read().decode("utf-8")
        finally:
            connection.close()

    def test_dashboard_entry_page_months_and_assets(self):
        status, _, dashboard = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn('id="month-category-comparison-link"', dashboard)
        self.assertIn('href="/month-category-comparison"', dashboard)

        status, headers, page = self._get(
            "/month-category-comparison", month="2026-02", base_month="2025-12"
        )
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn('name="base_month" type="month" value="2025-12"', page)
        self.assertIn('name="month" type="month" value="2026-02"', page)
        self.assertIn('value="increase"', page)

        status, _, page = self._get("/month-category-comparison", month="2026-01")
        self.assertEqual(status, 200)
        self.assertIn('name="base_month" type="month" value="2025-12"', page)

        for name, content_type in (("app.js", "text/javascript"), ("style.css", "text/css")):
            with self.subTest(asset=name):
                status, headers, body = self._get("/month-category-comparison/assets/" + name)
                self.assertEqual(status, 200)
                self.assertIn(content_type, headers["Content-Type"])
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertTrue(body)

    def test_comparison_api_preserves_months_currency_and_increase_order(self):
        status, headers, body = self._get("/api/month-category-comparison", month="2026-02")
        self.assertEqual(status, 200)
        self.assertIn("application/json", headers["Content-Type"])
        data = json.loads(body)
        self.assertEqual((data["base_month"], data["month"]), ("2026-01", "2026-02"))
        self.assertEqual([item["currency"] for item in data["currencies"]], ["CNY", "USD"])
        yuan = data["currencies"][0]
        self.assertEqual(
            (yuan["base_total_cents"], yuan["total_cents"], yuan["delta_cents"]),
            (13000, 6000, -7000),
        )
        self.assertEqual(
            [(row["category"], row["base_cents"], row["current_cents"], row["delta_cents"])
             for row in yuan["categories"]],
            [("阅读", 0, 2000, 2000), (self.category, 8000, 4000, -4000), ("交通", 5000, 0, -5000)],
        )

    def test_category_detail_keeps_original_transactions_and_refund_dates(self):
        params = dict(month="2026-02", base_month="2026-01", category=self.category, currency="cny")
        status, _, body = self._get("/api/month-category-comparison/transactions", **params)
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["currency"], "CNY")
        self.assertEqual(data["category"], self.category)
        self.assertEqual([row["id"] for row in data["base_transactions"]], [self.base_expense["id"]])
        self.assertEqual(
            [row["id"] for row in data["comparison_transactions"]], [self.comparison_expense["id"]]
        )
        base = data["base_transactions"][0]
        self.assertEqual((base["gross_expense_cents"], base["refund_cents"], base["amount_cents"]), (10000, 2000, 8000))
        self.assertEqual(base["refunds"][0]["date"], "2026-03-02")
        for transaction in (base, *base["refunds"]):
            status, _, detail = self._get(f"/transactions/{transaction['id']}")
            self.assertEqual(status, 200)
            self.assertIn(transaction["description"], detail)

        params["currency"] = "USD"
        status, _, body = self._get("/api/month-category-comparison/transactions", **params)
        self.assertEqual(status, 200)
        dollars = json.loads(body)
        self.assertEqual(dollars["base_transactions"], [])
        self.assertEqual([row["id"] for row in dollars["comparison_transactions"]], [self.dollar_expense["id"]])

    def test_invalid_months_and_missing_detail_fields_return_400(self):
        for path, params in (
            ("/month-category-comparison", {"month": "2026-13"}),
            ("/month-category-comparison", {"base_month": "invalid"}),
            ("/api/month-category-comparison", {"month": "invalid"}),
            ("/api/month-category-comparison", {"base_month": "2026-00"}),
            ("/api/month-category-comparison/transactions", {"category": self.category}),
            ("/api/month-category-comparison/transactions", {"currency": "CNY"}),
        ):
            with self.subTest(path=path, params=params):
                status, _, body = self._get(path, **params)
                self.assertEqual(status, 400)
                if path.startswith("/api/"):
                    self.assertTrue(json.loads(body)["error"])

        status, _, _ = self._get("/month-category-comparison/assets/index.html")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
