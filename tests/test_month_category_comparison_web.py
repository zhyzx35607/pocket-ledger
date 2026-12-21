"""月度分类净支出对比网页接口的币种隔离回归测试。"""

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
from urllib.parse import urlencode

from pocket_ledger.store import Ledger


ROOT = Path(__file__).resolve().parents[1]
COMPARISON_PATH = "/api/month-category-comparison"
DETAIL_PATH = "/api/month-category-comparison/transactions"


class MonthCategoryComparisonWebTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db_path = Path(self.temp.name) / "ledger.sqlite3"
        self.ledger = Ledger(self.db_path)
        self.cny_base = self.ledger.add_transaction(
            "2026-01-05", "人民币食品", -10000, "食品", note="人民币核对备注"
        )
        self.cny_refund = self.ledger.register_refund(
            self.cny_base["id"], 2000, date="2026-02-02"
        )
        self.cny_current = self.ledger.add_transaction(
            "2026-02-05", "人民币本月", -4000, "食品"
        )
        self.usd_base = self.ledger.add_transaction(
            "2026-01-06", "美元拆分采购", -3000, "未分类", currency="USD",
            note="美元核对备注",
            splits=[
                {"category": "食品", "amount_cents": 2000},
                {"category": "家居", "amount_cents": 1000},
            ],
        )
        self.usd_base_refund = self.ledger.register_refund(
            self.usd_base["id"], 600, date="2026-02-03",
            allocations=[
                {"category": "食品", "amount_cents": 400},
                {"category": "家居", "amount_cents": 200},
            ],
        )
        self.pending_refund = self.ledger.register_refund(
            self.usd_base["id"], 300, date="2026-02-04", pending=True
        )
        self.usd_current = self.ledger.add_transaction(
            "2026-02-06", "美元食品", -1200, "食品", currency="USD"
        )
        self.usd_current_refund = self.ledger.register_refund(
            self.usd_current["id"], 200, date="2026-03-01"
        )
        self.usd_reading = self.ledger.add_transaction(
            "2026-02-07", "美元书籍", -700, "阅读", currency="USD"
        )
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            self.port = listener.getsockname()[1]
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(ROOT) + os.pathsep + environment.get("PYTHONPATH", "")
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        self.server = subprocess.Popen(
            [
                sys.executable, "-m", "pocket_ledger", "serve", "--db", str(self.db_path),
                "--host", "127.0.0.1", "--port", str(self.port),
            ],
            cwd=ROOT,
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self._stop_server)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.server.poll() is not None:
                self.fail(f"网页服务意外退出：{self.server.stderr.read()}")
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.2):
                    return
            except OSError:
                time.sleep(0.05)
        self.fail("网页服务未能启动")

    def _stop_server(self):
        if self.server.poll() is None:
            self.server.terminate()
            try:
                self.server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.server.kill()
                self.server.wait(timeout=5)
        self.server.stderr.close()

    def request_json(self, path, **query):
        parameters = {"month": "2026-02", "base_month": "2026-01", **query}
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request("GET", f"{path}?{urlencode(parameters)}")
            response = connection.getresponse()
            self.assertIn("application/json", response.getheader("Content-Type"))
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_default_cny_and_normalized_usd_keep_totals_and_details_consistent(self):
        selections = (
            ({}, "CNY", (8000, 4000), {"食品"}, self.cny_base, self.cny_current,
             self.cny_refund, None, "人民币核对备注"),
            ({"currency": " usd "}, "USD", (2400, 1700), {"食品", "家居", "阅读"},
             self.usd_base, self.usd_current, self.usd_base_refund,
             self.usd_current_refund, "美元核对备注"),
        )
        for query, currency, totals, categories, base, current, base_refund, current_refund, note in selections:
            with self.subTest(currency=currency):
                status, comparison = self.request_json(COMPARISON_PATH, **query)
                self.assertEqual(status, 200, comparison)
                self.assertEqual(comparison["currency"], currency)
                self.assertEqual(comparison["currencies"], ["CNY", "USD"])
                self.assertEqual(
                    (comparison["base_total_cents"], comparison["total_cents"]), totals
                )
                self.assertEqual(comparison["delta_cents"], totals[1] - totals[0])
                self.assertEqual({row["category"] for row in comparison["categories"]}, categories)
                for category in comparison["categories"]:
                    status, details = self.request_json(
                        DETAIL_PATH, category=category["category"], **query
                    )
                    self.assertEqual(status, 200, details)
                    self.assertEqual(details["currency"], currency)
                    self.assertEqual(details["category"], category["category"])
                    for rows_key, cents_key in (
                        ("base_transactions", "base_cents"),
                        ("comparison_transactions", "current_cents"),
                    ):
                        rows = details[rows_key]
                        self.assertEqual(sum(row["amount_cents"] for row in rows), category[cents_key])
                        self.assertTrue(all(row["currency"] == currency for row in rows))
                        refunds = [refund for row in rows for refund in row["refunds"]]
                        self.assertTrue(all(refund["currency"] == currency for refund in refunds))
                        self.assertNotIn(self.pending_refund["id"], [refund["id"] for refund in refunds])
                    if category["category"] != "食品":
                        continue
                    self.assertEqual([row["id"] for row in details["base_transactions"]], [base["id"]])
                    self.assertEqual([row["id"] for row in details["comparison_transactions"]], [current["id"]])
                    self.assertEqual(details["base_transactions"][0]["note"], note)
                    base_refunds = details["base_transactions"][0]["refunds"]
                    self.assertEqual([refund["id"] for refund in base_refunds], [base_refund["id"]])
                    self.assertEqual(base_refunds[0]["date"], base_refund["date"])
                    current_refunds = details["comparison_transactions"][0]["refunds"]
                    self.assertEqual(
                        [refund["id"] for refund in current_refunds],
                        [current_refund["id"]] if current_refund else [],
                    )

    def test_explicit_cny_matches_default_for_both_endpoints(self):
        for path, query in ((COMPARISON_PATH, {}), (DETAIL_PATH, {"category": "食品"})):
            with self.subTest(path=path):
                default_status, default = self.request_json(path, **query)
                explicit_status, explicit = self.request_json(path, currency=" cny ", **query)
                self.assertEqual(default_status, 200, default)
                self.assertEqual(explicit_status, 200, explicit)
                self.assertEqual(default, explicit)

    def test_currency_without_transactions_returns_empty_summary_and_details(self):
        status, comparison = self.request_json(COMPARISON_PATH, currency=" gbp ")

        self.assertEqual(status, 200, comparison)
        self.assertEqual(comparison["currency"], "GBP")
        self.assertEqual(comparison["currencies"], ["CNY", "GBP", "USD"])
        self.assertEqual(
            (comparison["base_total_cents"], comparison["total_cents"], comparison["delta_cents"]),
            (0, 0, 0),
        )
        self.assertEqual(comparison["categories"], [])
        status, details = self.request_json(DETAIL_PATH, category="食品", currency=" gbp ")
        self.assertEqual(status, 200, details)
        self.assertEqual(details["currency"], "GBP")
        self.assertEqual(details["base_transactions"], [])
        self.assertEqual(details["comparison_transactions"], [])

    def test_blank_currency_and_category_return_errors_without_changing_transactions(self):
        before = self.ledger.transactions()
        for path in (COMPARISON_PATH, DETAIL_PATH):
            for currency in ("", " \t "):
                with self.subTest(path=path, currency=currency):
                    status, error = self.request_json(path, category="食品", currency=currency)
                    self.assertEqual(status, 400, error)
                    self.assertIn("币种不能为空", error["error"])
        status, error = self.request_json(DETAIL_PATH, category=" ", currency="USD")
        self.assertEqual(status, 400, error)
        self.assertIn("分类不能为空", error["error"])
        self.assertEqual(self.ledger.transactions(), before)


if __name__ == "__main__":
    unittest.main()
