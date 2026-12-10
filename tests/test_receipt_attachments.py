"""真实账本与 HTTP 服务的凭证端到端冒烟测试。"""

import datetime as dt
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.parse import urlencode


ROOT = Path(__file__).resolve().parents[1]
PNG = b"\x89PNG\r\n\x1a\nreceipt-image"
PDF = b"%PDF-1.4\nreceipt-document\n%%EOF\n"


class ReceiptAttachmentSmokeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.db = Path(self.temp.name) / "ledger.sqlite3"
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            self.port = listener.getsockname()[1]
        self.start_server()

    def tearDown(self):
        self.stop_server()
        self.temp.cleanup()

    def start_server(self):
        self.server = subprocess.Popen(
            [
                sys.executable, "-m", "pocket_ledger", "serve", "--db", str(self.db),
                "--host", "127.0.0.1", "--port", str(self.port),
            ],
            cwd=ROOT,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if self.server.poll() is not None:
                self.fail(f"网页服务意外退出：{self.server.stderr.read()}")
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.2):
                    return
            except OSError:
                time.sleep(0.1)
        self.fail("网页服务未能在限定时间内启动")

    def stop_server(self):
        server = getattr(self, "server", None)
        if server is None:
            return
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
        if server.stderr:
            server.stderr.close()
        self.server = None

    def request(self, method, path, body=None, content_type=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": content_type} if content_type else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        result = response.status, dict(response.getheaders()), response.read()
        connection.close()
        return result

    def upload(self, transaction_id, filename, data, *, attachment_id=None):
        boundary = "receipt-attachment-smoke-boundary"
        mime_type = "application/pdf" if filename.endswith(".pdf") else "image/png"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="attachment"; filename="{filename}"\r\n'
            f"Content-Type: {mime_type}\r\n\r\n"
        ).encode("ascii") + data + f"\r\n--{boundary}--\r\n".encode("ascii")
        route = f"/api/transactions/{transaction_id}/attachment"
        method = "POST"
        if attachment_id is not None:
            method = "PUT"
            route += f"/{attachment_id}"
        return self.request(method, route, body, f"multipart/form-data; boundary={boundary}")

    def test_upload_view_replace_and_delete_through_web_pages(self):
        today = dt.date.today().isoformat()
        description = "附件冒烟消费"
        payload = json.dumps({
            "date": today,
            "description": description,
            "amount": "-18.60",
            "category": "餐饮",
        }, ensure_ascii=False).encode("utf-8")
        status, _, response = self.request("POST", "/api/transactions", payload, "application/json")
        self.assertEqual(status, 201, response.decode("utf-8", errors="replace"))
        transaction_id = json.loads(response)["transaction"]["id"]
        attachments_url = f"/transactions/{transaction_id}/attachments"

        status, _, response = self.upload(transaction_id, "receipt.png", PNG)
        self.assertEqual(status, 201, response.decode("utf-8", errors="replace"))
        uploaded = json.loads(response)
        attachment_id = uploaded.get("attachment", uploaded)["id"]
        content_url = f"/transactions/{transaction_id}/attachments/{attachment_id}/content"

        status, _, search = self.request(
            "GET", "/api/dashboard?" + urlencode({"month": today[:7], "q": description})
        )
        self.assertEqual(status, 200)
        result = next(row for row in json.loads(search)["transactions"] if row["id"] == transaction_id)
        self.assertEqual(result["attachment_count"], 1)
        self.assertEqual(result["receipt_url"], attachments_url)
        status, _, home = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b'const receiptLink=t.receipt_url?', home)
        self.assertIn(b'href="${esc(t.receipt_url)}"', home)

        status, _, detail = self.request("GET", f"/transactions/{transaction_id}")
        self.assertEqual(status, 200)
        self.assertIn("交易凭证".encode(), detail)
        self.assertIn(b"receipt.png", detail)
        status, _, voucher_page = self.request("GET", result["receipt_url"])
        self.assertEqual(status, 200)
        self.assertIn(b"receipt.png", voucher_page)
        self.assertIn(f"/transactions/{transaction_id}/attachments/{attachment_id}".encode(), voucher_page)
        status, headers, content = self.request("GET", content_url)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type", "").split(";", 1)[0], "image/png")
        self.assertEqual(content, PNG)

        status, _, response = self.upload(
            transaction_id, "invoice.pdf", PDF, attachment_id=attachment_id
        )
        self.assertEqual(status, 200, response.decode("utf-8", errors="replace"))
        status, _, voucher_page = self.request("GET", attachments_url)
        self.assertEqual(status, 200)
        self.assertIn(b"invoice.pdf", voucher_page)
        self.assertNotIn(b"receipt.png", voucher_page)
        status, headers, content = self.request("GET", content_url)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type", "").split(";", 1)[0], "application/pdf")
        self.assertEqual(content, PDF)

        status, _, response = self.request(
            "DELETE", f"/api/transactions/{transaction_id}/attachment/{attachment_id}"
        )
        self.assertEqual(status, 200, response.decode("utf-8", errors="replace"))
        status, _, _ = self.request("GET", content_url)
        self.assertEqual(status, 404)
        status, _, remaining = self.request(
            "GET", "/api/dashboard?" + urlencode({"month": today[:7], "q": description})
        )
        self.assertEqual(status, 200)
        result = next(row for row in json.loads(remaining)["transactions"] if row["id"] == transaction_id)
        self.assertEqual(result["attachment_count"], 0)
        self.assertFalse(result["receipt_url"])


if __name__ == "__main__":
    unittest.main()
