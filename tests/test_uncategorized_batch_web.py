"""未分类交易批量归类网页接口测试。"""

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

from pocket_ledger import database
from pocket_ledger.store import Ledger
from pocket_ledger.transaction_splits import service as split_service


ROOT = Path(__file__).resolve().parents[1]


class UncategorizedBatchWebTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = str(Path(self.temp.name) / "账本.sqlite3")
        self.ledger = Ledger(self.db)
        self.old_category = self.ledger.add_transaction("2026-01-03", "分类样本", -400, "咖啡")
        self.first = self.ledger.add_transaction("2026-12-01", "COFFEE 店 A", -1000, "未分类")
        self.second = self.ledger.add_transaction(
            "2026-12-04", "Coffee 店 B", -250, "未分类", currency="USD"
        )
        self.third = self.ledger.add_transaction("2026-12-31", "coffee 返还", 200, "未分类")
        self.ledger.add_transaction("2026-11-30", "coffee 上月消费", -300, "未分类")
        self.ledger.add_transaction("2026-12-06", "COFFEE 已分类", -600, "日用")
        self.ledger.add_transaction("2026-12-08", "其他商店", -500, "未分类")
        self.filters = {
            "keyword": "coffee", "from_date": "2026-12-01", "to_date": "2026-12-31",
        }
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            self.port = listener.getsockname()[1]
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(ROOT) + os.pathsep + environment.get("PYTHONPATH", "")
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        self.server = subprocess.Popen(
            [
                sys.executable, "-m", "pocket_ledger", "serve", "--db", self.db,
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

    def request_json(self, method, path, payload=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            self.assertIn("application/json", response.getheader("Content-Type"))
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def preview(self):
        status, preview = self.request_json(
            "POST", "/api/uncategorized-category/preview", self.filters
        )
        self.assertEqual(status, 200, preview)
        return preview

    def confirm(self, preview, **changes):
        payload = {**self.filters, "token": preview["token"], "category": "咖啡", **changes}
        return self.request_json("POST", "/api/uncategorized-category/confirm", payload)

    def test_preview_is_read_only_and_returns_cross_month_categories_and_signed_totals(self):
        before = self.ledger.transactions()

        preview = self.preview()

        self.assertEqual(preview["count"], 3)
        self.assertEqual(
            {item["id"] for item in preview["transactions"]},
            {self.first["id"], self.second["id"], self.third["id"]},
        )
        self.assertEqual(preview["totals_by_currency_cents"], {"CNY": -800, "USD": -250})
        self.assertEqual(preview["totals_by_currency"], {"CNY": -8.0, "USD": -2.5})
        self.assertEqual(preview["categories"], ["咖啡", "日用"])
        self.assertTrue(preview["token"])
        self.assertEqual(self.ledger.transactions(), before)

    def test_preview_returns_exact_amount_text_for_large_values(self):
        self.ledger.add_transaction(
            "2026-12-10", "coffee 大额", -9_007_199_254_740_001, "未分类"
        )

        preview = self.preview()

        large = next(item for item in preview["transactions"] if item["description"] == "coffee 大额")
        self.assertEqual(large["amount_cents"], -9_007_199_254_740_001)
        self.assertEqual(large["amount_text"], "-90071992547400.01")
        self.assertEqual(preview["totals_by_currency_text"]["CNY"], "-90071992547408.01")

    def test_preview_includes_categories_used_only_in_splits_budgets_or_rules(self):
        with database.connect(self.db) as connection:
            split_service.set_splits(connection, self.old_category["id"], [
                {"category": "拆分专用", "amount_cents": 200},
                {"category": "日用", "amount_cents": 200},
            ])
        self.ledger.set_budget("2026-01", "预算专用", 100)
        self.ledger.add_rule("不匹配的关键词", "规则专用")

        preview = self.preview()

        self.assertEqual(preview["categories"], sorted([
            "咖啡", "日用", "拆分专用", "预算专用", "规则专用",
        ]))
        status, result = self.confirm(preview, category="预算专用")
        self.assertEqual(status, 200, result)
        self.assertEqual(result, {"updated": 3})

    def test_confirm_updates_only_previewed_rows_and_dashboard_reflects_changes(self):
        before = {item["id"]: item for item in self.ledger.transactions()}
        preview = self.preview()

        status, result = self.confirm(preview)

        self.assertEqual(status, 200, result)
        self.assertEqual(result, {"updated": 3})
        updated_ids = {self.first["id"], self.second["id"], self.third["id"]}
        for transaction in self.ledger.transactions():
            original = before[transaction["id"]]
            expected = {**original, "category": "咖啡"} if transaction["id"] in updated_ids else original
            self.assertEqual(transaction, expected)
        status, dashboard = self.request_json("GET", "/api/dashboard?month=2026-12")
        self.assertEqual(status, 200, dashboard)
        categories = {item["id"]: item["category"] for item in dashboard["transactions"]}
        for transaction_id in updated_ids:
            self.assertEqual(categories[transaction_id], "咖啡")
        status, error = self.confirm(preview)
        self.assertEqual(status, 400)
        self.assertIn("预览已失效", error["error"])

    def test_changed_filters_and_new_matches_require_a_fresh_preview(self):
        preview = self.preview()
        before = self.ledger.transactions()
        for changed_filters in ({"keyword": "Coffee 店"}, {"to_date": "2026-12-30"}):
            with self.subTest(filters=changed_filters):
                status, error = self.confirm(preview, **changed_filters)
                self.assertEqual(status, 400)
                self.assertIn("预览已失效", error["error"])
                self.assertEqual(self.ledger.transactions(), before)
        self.ledger.add_transaction("2026-12-10", "coffee 新增", -700, "未分类")
        before = self.ledger.transactions()

        status, error = self.confirm(preview)

        self.assertEqual(status, 400)
        self.assertIn("预览已失效", error["error"])
        self.assertEqual(self.ledger.transactions(), before)
        status, result = self.confirm(self.preview())
        self.assertEqual(status, 200, result)
        self.assertEqual(result, {"updated": 4})

    def test_invalid_requests_return_json_errors_without_writes(self):
        preview = self.preview()
        before = self.ledger.transactions()
        for changes in (
            {"keyword": " "}, {"from_date": "2026-02-30"},
            {"from_date": "2026-12-31", "to_date": "2026-12-01"},
        ):
            with self.subTest(preview=changes):
                status, error = self.request_json(
                    "POST", "/api/uncategorized-category/preview", {**self.filters, **changes}
                )
                self.assertEqual(status, 400)
                self.assertTrue(error["error"])
        for changes in (
            {"category": ""}, {"category": "未分类"},
            {"category": "新分类"}, {"token": ""},
        ):
            with self.subTest(confirm=changes):
                status, error = self.confirm(preview, **changes)
                self.assertEqual(status, 400)
                self.assertTrue(error["error"])
        self.assertEqual(self.ledger.transactions(), before)


if __name__ == "__main__":
    unittest.main()
