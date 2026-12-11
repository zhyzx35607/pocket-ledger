"""真实账本与 HTTP 服务的凭证端到端冒烟测试。"""

import datetime as dt
import http.client
import json
import os
from pathlib import Path
import sqlite3
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zlib

from pocket_ledger.receipt_attachments import get_attachment, list_for_transaction


ROOT = Path(__file__).resolve().parents[1]


def _png(red, green, blue):
    """生成一个可由浏览器读取的 1×1 PNG 测试图片。"""
    def chunk(kind, data):
        payload = kind + data
        return struct.pack(">I", len(data)) + payload + struct.pack(">I", zlib.crc32(payload))

    header = struct.pack(">2I5B", 1, 1, 8, 6, 0, 0, 0)
    pixels = zlib.compress(bytes((0, red, green, blue, 255)))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")


class ReceiptAttachmentSmokeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.db = Path(self.temp.name) / "ledger.sqlite3"
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"
        self.images = [
            Path(self.temp.name) / "小票-便利店.png",
            Path(self.temp.name) / "付款截图.png",
        ]
        self.images[0].write_bytes(_png(220, 40, 30))
        self.images[1].write_bytes(_png(20, 90, 210))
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

    def upload(self, transaction_id, image, *, attachment_id=None):
        filename = image.name
        data = image.read_bytes()
        boundary = "receipt-attachment-smoke-boundary"
        mime_type = "image/png"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="attachment"; filename="{filename}"\r\n'
            f"Content-Type: {mime_type}\r\n\r\n"
        ).encode("utf-8") + data + f"\r\n--{boundary}--\r\n".encode("ascii")
        route = f"/api/transactions/{transaction_id}/attachment"
        method = "POST"
        if attachment_id is not None:
            method = "PUT"
            route += f"/{attachment_id}"
        return self.request(method, route, body, f"multipart/form-data; boundary={boundary}")

    def test_real_server_receipt_upload_view_delete_and_transaction_cascade(self):
        today = dt.date.today().isoformat()
        description = "附件冒烟消费"
        import_payload = {
            "csv_text": (
                "交易日期,交易对方,交易金额（元）,交易类型,分类名称\n"
                f"{today},{description},-18.60,支出,餐饮\n"
            ),
            "filename": "receipt-attachment-smoke.csv",
            "mapping": {
                "date": "交易日期",
                "description": "交易对方",
                "amount": "交易金额（元）",
                "type": "交易类型",
                "category": "分类名称",
            },
            "amount_direction": "signed",
            "encoding": "utf-8",
            "date_format": "yyyy-mm-dd",
            "decimal_separator": ".",
            "thousands_separator": "",
        }
        status, _, response = self.request(
            "POST", "/api/import-transactions/commit",
            json.dumps(import_payload, ensure_ascii=False).encode("utf-8"), "application/json",
        )
        self.assertEqual(status, 200, response.decode("utf-8", errors="replace"))
        imported = json.loads(response)
        self.assertEqual(imported["imported"], 1)
        self.assertTrue(imported["batch_id"])
        status, _, response = self.request("GET", f"/api/dashboard?month={today[:7]}")
        self.assertEqual(status, 200, response.decode("utf-8", errors="replace"))
        transactions = json.loads(response)["transactions"]
        self.assertEqual(len(transactions), 1)
        self.assertEqual(transactions[0]["description"], description)
        transaction_id = transactions[0]["id"]
        attachments_url = f"/transactions/{transaction_id}/attachments"

        status, _, response = self.upload(transaction_id, self.images[0])
        self.assertEqual(status, 201, response.decode("utf-8", errors="replace"))
        first = json.loads(response)["attachment"]
        status, _, response = self.upload(transaction_id, self.images[1])
        self.assertEqual(status, 201, response.decode("utf-8", errors="replace"))
        second = json.loads(response)["attachment"]
        first_content = f"/transactions/{transaction_id}/attachments/{first['id']}/content"
        second_content = f"/transactions/{transaction_id}/attachments/{second['id']}/content"

        status, _, detail = self.request("GET", f"/transactions/{transaction_id}")
        self.assertEqual(status, 200)
        self.assertIn("交易凭证".encode(), detail)
        self.assertIn(self.images[0].name.encode(), detail)
        self.assertIn(self.images[1].name.encode(), detail)
        self.assertIn(f'<a class="attachment-preview" href="{first_content}" target="_blank"'.encode(), detail)
        self.assertIn(f'<img src="{first_content}" alt="{self.images[0].name}"'.encode(), detail)
        self.assertIn(f'<a class="attachment-preview" href="{second_content}" target="_blank"'.encode(), detail)
        self.assertIn(b'accept="image/*,application/pdf"', detail)
        status, _, voucher_page = self.request("GET", attachments_url)
        self.assertEqual(status, 200)
        self.assertIn(self.images[0].name.encode(), voucher_page)
        self.assertIn(self.images[1].name.encode(), voucher_page)
        self.assertIn(f"/transactions/{transaction_id}/attachments/{first['id']}".encode(), voucher_page)
        status, headers, content = self.request("GET", first_content)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type", "").split(";", 1)[0], "image/png")
        self.assertEqual(content, self.images[0].read_bytes())
        status, headers, content = self.request("GET", second_content)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type", "").split(";", 1)[0], "image/png")
        self.assertEqual(content, self.images[1].read_bytes())

        status, _, response = self.request(
            "DELETE", f"/api/transactions/{transaction_id}/attachment/{first['id']}"
        )
        self.assertEqual(status, 200, response.decode("utf-8", errors="replace"))
        status, _, _ = self.request("GET", first_content)
        self.assertEqual(status, 404)
        status, _, detail = self.request("GET", f"/transactions/{transaction_id}")
        self.assertEqual(status, 200)
        self.assertNotIn(self.images[0].name.encode(), detail)
        self.assertIn(self.images[1].name.encode(), detail)
        status, headers, content = self.request("GET", second_content)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type", "").split(";", 1)[0], "image/png")
        self.assertEqual(content, self.images[1].read_bytes())
        self.assertEqual(len(list_for_transaction(self.db, transaction_id)), 1)
        self.assertIsNone(get_attachment(self.db, first["id"]))

        status, _, response = self.request(
            "POST", "/api/import-transactions/undo",
            json.dumps({"batch_id": imported["batch_id"]}).encode("utf-8"), "application/json",
        )
        self.assertEqual(status, 200, response.decode("utf-8", errors="replace"))
        self.assertEqual(json.loads(response)["removed"], 1)
        status, _, _ = self.request("GET", f"/transactions/{transaction_id}")
        self.assertEqual(status, 404)
        status, _, _ = self.request("GET", second_content)
        self.assertEqual(status, 404)
        self.assertIsNone(get_attachment(self.db, second["id"]))
        self.assertEqual(list_for_transaction(self.db, transaction_id), [])

        with sqlite3.connect(self.db) as db:
            self.assertIsNone(db.execute(
                "SELECT id FROM transactions WHERE id = ?", (transaction_id,)
            ).fetchone())
            self.assertIsNone(db.execute(
                "SELECT id, data FROM receipt_attachments WHERE id = ?", (second["id"],)
            ).fetchone())


if __name__ == "__main__":
    unittest.main()
