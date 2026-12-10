"""真实网页进程的交易凭证上传、替换、重启和删除冒烟测试。"""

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
import zlib


ROOT = Path(__file__).resolve().parents[1]


def _png_file(path: Path) -> None:
    """写入一个可被图片查看器解码的 1×1 PNG。"""
    import struct

    def chunk(kind: bytes, data: bytes) -> bytes:
        payload = kind + data
        return struct.pack(">I", len(data)) + payload + struct.pack(">I", zlib.crc32(payload) & 0xFFFFFFFF)

    image = b"\x89PNG\r\n\x1a\n"
    image += chunk(b"IHDR", struct.pack(">2I5B", 1, 1, 8, 2, 0, 0, 0))
    image += chunk(b"IDAT", zlib.compress(b"\x00\x30\x90\x60"))
    image += chunk(b"IEND", b"")
    path.write_bytes(image)


def _pdf_file(path: Path) -> None:
    """写入包含一页文本内容的有效 PDF 文件。"""
    objects = [
        b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n",
        b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n",
        b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 100]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj\n",
        b"4 0 obj<</Length 42>>stream\nBT /F1 12 Tf 20 50 Td (Receipt) Tj ET\nendstream\nendobj\n",
        b"5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\n",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(pdf))
        pdf.extend(obj)
    xref_offset = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    pdf.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010} 00000 n \n".encode("ascii"))
    pdf.extend(
        f"trailer<</Size {len(offsets)}/Root 1 0 R>>\nstartxref\n{xref_offset}\n%%EOF\n".encode("ascii")
    )
    path.write_bytes(pdf)


class ReceiptAttachmentSmokeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.root = Path(self.temp.name)
        self.db = self.root / "ledger.sqlite3"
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

    def upload(self, transaction_id, path, content_type, *, attachment_id=None):
        boundary = "receipt-attachment-smoke-boundary"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("ascii") + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode("ascii")
        method = "POST"
        route = f"/api/transactions/{transaction_id}/attachment"
        if attachment_id is not None:
            method = "PUT"
            route += f"/{attachment_id}"
        return self.request(
            method,
            route,
            body,
            f"multipart/form-data; boundary={boundary}",
        )

    def test_image_and_pdf_persist_across_restart_and_can_be_deleted(self):
        today = dt.date.today().isoformat()
        status, _, home = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("凭证".encode(), home)
        self.assertIn(b'name="attachment"', home)

        payload = json.dumps({
            "date": today,
            "description": "小票冒烟消费",
            "amount": "-18.60",
            "category": "餐饮",
        }, ensure_ascii=False).encode("utf-8")
        status, _, response = self.request("POST", "/api/transactions", payload, "application/json")
        self.assertEqual(status, 201, response.decode("utf-8", errors="replace"))
        transaction_id = json.loads(response)["transaction"]["id"]

        image_path = self.root / "receipt.png"
        pdf_path = self.root / "invoice.pdf"
        _png_file(image_path)
        _pdf_file(pdf_path)
        self.assertEqual(image_path.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        self.assertTrue(pdf_path.read_bytes().startswith(b"%PDF-"))

        status, _, response = self.upload(transaction_id, image_path, "image/png")
        self.assertEqual(status, 200, response.decode("utf-8", errors="replace"))
        uploaded = json.loads(response)
        attachment_id = uploaded.get("attachment", uploaded).get("id")
        self.assertIsNotNone(attachment_id, response.decode("utf-8", errors="replace"))

        status, headers, response = self.request("GET", f"/transactions/{transaction_id}/attachment")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type", "").split(";", 1)[0], "image/png")
        self.assertEqual(response, image_path.read_bytes())

        month = today[:7]
        status, _, result = self.request("GET", f"/api/dashboard?month={month}")
        self.assertEqual(status, 200)
        listed = next(row for row in json.loads(result)["transactions"] if row["id"] == transaction_id)
        self.assertEqual(listed["attachment_count"], 1)
        receipt_url = listed["receipt_url"]
        self.assertTrue(receipt_url)

        status, _, result = self.request(
            "GET", f"/api/dashboard?month={month}&q=%E5%B0%8F%E7%A5%A8%E5%86%92%E7%83%9F%E6%B6%88%E8%B4%B9"
        )
        self.assertEqual(status, 200)
        searched = next(row for row in json.loads(result)["transactions"] if row["id"] == transaction_id)
        self.assertEqual(searched["attachment_count"], 1)
        self.assertEqual(searched["receipt_url"], receipt_url)
        status, _, home = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"receipt_url", home)

        status, _, receipt_page = self.request("GET", receipt_url)
        self.assertEqual(status, 200)
        content_url = f"/transactions/{transaction_id}/attachments/{attachment_id}/content"
        self.assertIn(content_url.encode(), receipt_page)
        status, headers, response = self.request("GET", content_url)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type", "").split(";", 1)[0], "image/png")
        self.assertEqual(response, image_path.read_bytes())

        detail_path = f"/transactions/{transaction_id}"
        status, _, detail = self.request("GET", detail_path)
        self.assertEqual(status, 200)
        self.assertIn("凭证".encode(), detail)
        self.assertIn(receipt_url.encode(), detail)
        self.assertIn(b"name=\"attachment\"", detail)

        status, _, response = self.upload(
            transaction_id, pdf_path, "application/pdf", attachment_id=attachment_id
        )
        self.assertEqual(status, 200, response.decode("utf-8", errors="replace"))
        status, headers, response = self.request("GET", f"/transactions/{transaction_id}/attachment")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type", "").split(";", 1)[0], "application/pdf")
        self.assertEqual(response, pdf_path.read_bytes())
        status, _, result = self.request("GET", f"/api/dashboard?month={month}")
        self.assertEqual(status, 200)
        replaced = next(row for row in json.loads(result)["transactions"] if row["id"] == transaction_id)
        self.assertEqual(replaced["attachment_count"], 1)
        self.assertEqual(replaced["receipt_url"], receipt_url)

        self.stop_server()
        self.start_server()
        status, headers, response = self.request("GET", content_url)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type", "").split(";", 1)[0], "application/pdf")
        self.assertEqual(response, pdf_path.read_bytes())

        status, _, response = self.request(
            "DELETE", f"/api/transactions/{transaction_id}/attachment/{attachment_id}"
        )
        self.assertEqual(status, 200, response.decode("utf-8", errors="replace"))
        status, _, _ = self.request("GET", f"/transactions/{transaction_id}/attachment")
        self.assertEqual(status, 404)
        status, _, result = self.request("GET", f"/api/dashboard?month={month}")
        self.assertEqual(status, 200)
        remaining = next(row for row in json.loads(result)["transactions"] if row["id"] == transaction_id)
        self.assertEqual(remaining["attachment_count"], 0)
        self.assertFalse(remaining["receipt_url"])


if __name__ == "__main__":
    unittest.main()
