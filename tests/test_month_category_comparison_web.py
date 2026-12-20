"""月度分类对比网页和 API 路由测试。"""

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
from datetime import date
from pathlib import Path

from pocket_ledger.store import Ledger


ROOT = Path(__file__).resolve().parents[1]


class MonthCategoryComparisonWebTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.temp.name) / "账本.sqlite3")
        self.ledger = Ledger(self.db)
        january_expense = self.ledger.add_transaction("2026-01-10", "一月上旬食品", -10000, "食品")
        self.ledger.add_transaction("2026-01-20", "一月下旬食品", -9000, "食品")
        self.ledger.add_transaction("2026-02-10", "二月上旬食品", -6000, "食品")
        self.ledger.add_transaction("2026-02-20", "二月下旬食品", -4000, "食品")
        self.ledger.register_refund(
            january_expense["id"], 2000, date="2026-02-25", description="关联退款"
        )

        self.port = self._free_port()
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
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._wait_for_server()

    def tearDown(self):
        if getattr(self, "server", None):
            self.server.terminate()
            try:
                self.server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.server.kill()
                self.server.wait(timeout=5)
            if self.server.stderr:
                self.server.stderr.close()
        self.temp.cleanup()

    @staticmethod
    def _free_port():
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    def _wait_for_server(self):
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

    def _get(self, path):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        connection.request("GET", path)
        response = connection.getresponse()
        result = response.status, response.getheader("Content-Type"), response.read().decode("utf-8")
        connection.close()
        return result

    @staticmethod
    def _query(**values):
        return urllib.parse.urlencode(values)

    def test_page_renders_requested_period_controls_and_default_values(self):
        query = self._query(
            month="2026-02",
            base_month="2026-01",
            period="full_month",
            as_of="2026-02-15",
        )
        status, content_type, page = self._get("/month-category-comparison?" + query)

        self.assertEqual(status, 200)
        self.assertIn("text/html", content_type)
        self.assertIn('id="baseMonth" name="base_month" type="month" value="2026-01"', page)
        self.assertIn('id="comparisonMonth" name="month" type="month" value="2026-02"', page)
        self.assertIn('<option value="full_month" selected>完整月份</option>', page)
        self.assertIn('id="asOf" name="as_of" type="date" value="2026-02-15"', page)

        status, _, default_page = self._get("/month-category-comparison?month=2026-02")
        self.assertEqual(status, 200)
        self.assertIn('<option value="same_period" selected>截至同期</option>', default_page)
        self.assertIn(f'type="date" value="{date.today().isoformat()}"', default_page)

    def test_api_compares_requested_ranges_and_filters_category_details(self):
        comparison_query = self._query(
            month="2026-02",
            base_month="2026-01",
            period="same_period",
            as_of="2026-02-15",
        )
        status, content_type, body = self._get("/api/month-category-comparison?" + comparison_query)

        self.assertEqual(status, 200)
        self.assertIn("application/json", content_type)
        comparison = json.loads(body)
        self.assertEqual(comparison["period"], "same_period")
        self.assertEqual(
            (
                comparison["base_start_date"],
                comparison["base_end_date"],
                comparison["start_date"],
                comparison["end_date"],
            ),
            ("2026-01-01", "2026-01-15", "2026-02-01", "2026-02-15"),
        )
        self.assertEqual((comparison["base_total_cents"], comparison["total_cents"]), (8000, 6000))

        detail_query = self._query(
            month="2026-02",
            base_month="2026-01",
            category="食品",
            period="same_period",
            as_of="2026-02-15",
        )
        status, _, body = self._get(
            "/api/month-category-comparison/transactions?" + detail_query
        )
        self.assertEqual(status, 200)
        details = json.loads(body)
        self.assertEqual(
            [(row["date"], row["description"], row["amount_cents"]) for row in details["base_transactions"]],
            [("2026-01-10", "一月上旬食品", 8000)],
        )
        self.assertEqual(
            [(row["date"], row["description"]) for row in details["comparison_transactions"]],
            [("2026-02-10", "二月上旬食品")],
        )
        self.assertEqual(len(details["base_transactions"][0]["refunds"]), 1)
        refund = details["base_transactions"][0]["refunds"][0]
        self.assertEqual(
            (refund["date"], refund["description"], refund["amount_cents"]),
            ("2026-02-25", "关联退款", 2000),
        )

    def test_invalid_period_parameters_return_400(self):
        for path in (
            "/month-category-comparison?month=2026-02&period=quarter",
            "/api/month-category-comparison?month=2026-02&as_of=2026-02-30",
            "/api/month-category-comparison/transactions?month=2026-02&base_month=2026-01&category=%E9%A3%9F%E5%93%81&period=quarter",
        ):
            with self.subTest(path=path):
                status, content_type, body = self._get(path)
                self.assertEqual(status, 400)
                self.assertIn("json" if "/api/" in path else "text/html", content_type)
                self.assertIn("比较范围" if "period=quarter" in path else "截至日期", body)

    def test_get_requests_do_not_modify_ledger(self):
        transactions_before = self.ledger.transactions()
        january_before = self.ledger.summary("2026-01")
        february_before = self.ledger.summary("2026-02")
        query = self._query(
            month="2026-02",
            base_month="2026-01",
            category="食品",
            period="same_period",
            as_of="2026-02-15",
        )

        for path in (
            "/month-category-comparison?" + query,
            "/api/month-category-comparison?" + query,
            "/api/month-category-comparison/transactions?" + query,
        ):
            status, _, _ = self._get(path)
            self.assertEqual(status, 200)

        self.assertEqual(self.ledger.transactions(), transactions_before)
        self.assertEqual(self.ledger.summary("2026-01"), january_before)
        self.assertEqual(self.ledger.summary("2026-02"), february_before)


if __name__ == "__main__":
    unittest.main()
