"""商家汇总网页路由测试。"""

import http.client
import re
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


class MerchantWebTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.temp.name) / "账本.sqlite3")
        self.merchant = "青禾/超市 & 咖啡"
        ledger = Ledger(self.db)
        january_expense = ledger.add_transaction("2026-01-03", self.merchant, -1000, "食品")
        ledger.add_transaction("2026-02-03", self.merchant, -2000, "日用")
        ledger.register_refund(
            january_expense["id"], 250, tx_date="2026-02-05", description="青禾退款"
        )
        ledger.add_transaction("2026-02-04", "旁边店", -500, "餐饮")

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

    def test_list_and_encoded_detail_routes_render_filtered_merchant_data(self):
        query = urllib.parse.urlencode({
            "start_date": "2026-01-01",
            "end_date": "2026-01-31",
        })
        status, _, listing = self._get("/merchants?" + query)

        self.assertEqual(status, 200)
        self.assertIn("当前范围：2026-01-01 至 2026-01-31", listing)
        self.assertIn("青禾/超市 &amp; 咖啡", listing)
        self.assertIn("¥7.50", listing)
        self.assertNotIn("旁边店", listing)

        encoded_merchant = urllib.parse.quote(self.merchant, safe="")
        status, _, detail = self._get(f"/merchants/{encoded_merchant}?{query}")

        self.assertEqual(status, 200)
        self.assertIn(f"<h2>{self.merchant.replace('&', '&amp;')}</h2>", detail)
        self.assertIn("原始支出<b>¥10.00</b>", detail)
        self.assertIn("已到账关联退款<b>¥2.50</b>", detail)
        self.assertIn("净支出<b>¥7.50</b>", detail)
        self.assertIn("2026-02-05", detail)
        self.assertIn("青禾退款", detail)
        self.assertNotIn("2026-02-03</td><td>消费", detail)

    def test_detail_filter_form_can_replace_the_current_date_range(self):
        encoded_merchant = urllib.parse.quote(self.merchant, safe="")
        january_query = urllib.parse.urlencode({
            "start_date": "2026-01-01",
            "end_date": "2026-01-31",
        })
        status, _, detail = self._get(f"/merchants/{encoded_merchant}?{january_query}")

        self.assertEqual(status, 200)
        action = re.search(r'<form class="filters" action="([^"]+)" method="get">', detail)
        self.assertIsNotNone(action)
        self.assertEqual(urllib.parse.urlsplit(action.group(1)).query, "")

        february_query = urllib.parse.urlencode({
            "start_date": "2026-02-01",
            "end_date": "2026-02-28",
        })
        status, _, february_detail = self._get(f"{action.group(1)}?{february_query}")

        self.assertEqual(status, 200)
        self.assertIn("统计范围：2026-02-01 至 2026-02-28", february_detail)
        self.assertIn("2026-02-03</td><td>消费", february_detail)
        self.assertNotIn("2026-01-03</td><td>消费", february_detail)

    def test_routes_return_html_400_for_invalid_date_ranges(self):
        for path in (
            "/merchants?start_date=2026-02-01&end_date=2026-01-01",
            f"/merchants/{urllib.parse.quote('青禾', safe='')}?start_date=not-a-date",
        ):
            with self.subTest(path=path):
                status, content_type, body = self._get(path)
                self.assertEqual(status, 400)
                self.assertIn("text/html", content_type)
                self.assertIn("返回商家列表", body)


if __name__ == "__main__":
    unittest.main()
