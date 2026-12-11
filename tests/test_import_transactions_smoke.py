"""用真实中文样例验证 CSV 导入、重复提示和网页月度统计。"""

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "examples" / "import_transactions.csv"


class CsvImportSmokeTest(unittest.TestCase):
    def test_cli_import_duplicate_hint_and_dashboard_refresh(self):
        original = SOURCE.read_bytes()
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            db = Path(folder) / "ledger.sqlite3"
            failed_rows = Path(folder) / "失败行.csv"
            env = os.environ.copy()
            env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
            command = [
                sys.executable, "-m", "pocket_ledger", "import", str(SOURCE),
                "--db", str(db), "--map-date", "账单日期", "--map-description", "收款方或商户",
                "--map-amount", "收支数额", "--map-category", "自定义分类", "--yes",
                "--failed-rows", str(failed_rows),
            ]
            first = subprocess.run(command, cwd=ROOT, env=env, text=True, capture_output=True, check=True)
            self.assertIn("巷口咖啡", first.stdout)
            self.assertIn("餐饮", first.stdout)
            self.assertIn("可导入 4 笔", first.stdout)
            self.assertIn("失败 1 行", first.stdout)
            self.assertIn("新增 4 笔", first.stdout)
            self.assertIn("示例错误行", failed_rows.read_text(encoding="utf-8-sig"))

            second = subprocess.run(command, cwd=ROOT, env=env, text=True, capture_output=True)
            self.assertIn("疑似重复 4 笔", second.stdout)
            self.assertIn("跳过重复记录 4 笔", second.stdout)

            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            server = subprocess.Popen(
                [sys.executable, "-m", "pocket_ledger", "serve", "--db", str(db), "--port", str(port)],
                cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            try:
                url = f"http://127.0.0.1:{port}/api/dashboard?month=2026-12"
                for _ in range(100):
                    if server.poll() is not None:
                        self.fail("本地网页服务提前退出")
                    try:
                        with urllib.request.urlopen(url, timeout=1) as response:
                            dashboard = json.load(response)
                        break
                    except OSError:
                        time.sleep(0.1)
                else:
                    self.fail("本地网页月度概览未能启动")
            finally:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)

            summary = dashboard["summary"]
            self.assertEqual(summary["income"], 8600.0)
            self.assertEqual(summary["expenses"], 162.9)
            self.assertEqual(len(dashboard["transactions"]), 4)
            categories = {item["category"] for item in summary["categories"]}
            self.assertTrue({"餐饮", "交通", "购物", "工资"}.issubset(categories))
        self.assertEqual(SOURCE.read_bytes(), original, "导入不能修改原始 CSV")


if __name__ == "__main__":
    unittest.main()
