#!/usr/bin/env python3
"""用真实 CSV 样例检查网页导入、统计刷新、重复提示和撤销。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "examples" / "import_transactions.csv"
MAPPING = {
    "date": "账单日期",
    "amount": "收支数额",
    "description": "收款方或商户",
    "category": "自定义分类",
}


def _request(url: str, payload: dict | None = None):
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
    with urlopen(request, timeout=3) as response:
        body = response.read()
        content_type = response.headers.get("Content-Type", "")
    if "application/json" in content_type:
        return json.loads(body.decode("utf-8"))
    return body.decode("utf-8")


def _post_json(url: str, payload: dict):
    try:
        return _request(url, payload)
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise AssertionError(f"{url} 返回 HTTP {error.code}: {detail}") from error


def main() -> int:
    original = SOURCE.read_bytes()
    csv_text = original.decode("utf-8")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    with tempfile.TemporaryDirectory(prefix=".smoke-import-", dir=ROOT) as folder:
        db_path = Path(folder) / "ledger.sqlite3"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        server = subprocess.Popen(
            [sys.executable, "-m", "pocket_ledger", "serve", "--db", str(db_path), "--port", str(port)],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        base = f"http://127.0.0.1:{port}"
        try:
            for _ in range(150):
                if server.poll() is not None:
                    raise AssertionError(f"本地网页服务提前退出：{server.stderr.read().strip()}")
                try:
                    page = _request(base + "/import-transactions")
                    break
                except (OSError, URLError):
                    time.sleep(0.2)
            else:
                raise AssertionError("本地网页导入向导未能启动")

            assert "导入银行账单" in page and "检查导入预览" in page
            assert "保存这组字段映射" in page and "确认导入账本" in page
            app = _request(base + "/import-static/app.js")
            assert "/api/import-transactions/preview" in app
            assert _request(base + "/api/import-transactions/meta")["saved_mappings"] == []

            payload = {
                "csv_text": csv_text,
                "filename": SOURCE.name,
                "mapping": MAPPING,
                "amount_direction": "signed",
                "encoding": "utf-8",
            }
            preview = _post_json(base + "/api/import-transactions/preview", payload)
            assert preview["summary"] == {"total": 5, "ready": 4, "duplicates": 0, "errors": 1}
            rows = preview["rows"]
            assert rows[0]["date"] == "2026-12-02"
            assert rows[0]["amount_cents"] == -2850 and rows[0]["category"] == "餐饮"
            assert rows[2]["amount_cents"] == 860000 and rows[2]["category"] == "工资"
            assert rows[-1]["status"] == "error" and "日期" in rows[-1]["error"]

            commit = _post_json(base + "/api/import-transactions/commit", {
                **payload, "save_mapping": True, "mapping_name": "导入冒烟样例",
            })
            assert commit["imported"] == 4 and commit["duplicates"] == 0
            assert commit["failed"] == 1 and "示例错误行" in commit["failed_csv"]
            assert commit["batch_id"]
            saved = _request(base + "/api/import-transactions/meta")["saved_mappings"]
            saved_mapping = next(item["mapping"] for item in saved if item["name"] == "导入冒烟样例")
            assert all(saved_mapping[field] == header for field, header in MAPPING.items())

            duplicate_preview = _post_json(base + "/api/import-transactions/preview", payload)
            assert duplicate_preview["summary"] == {"total": 5, "ready": 0, "duplicates": 4, "errors": 1}
            dashboard = _request(base + "/api/dashboard?month=2026-12")
            summary = dashboard["summary"]
            assert summary["income"] == 8600.0 and summary["expenses"] == 162.9
            assert len(dashboard["transactions"]) == 4
            categories = {item["category"] for item in summary["categories"]}
            assert {"餐饮", "交通", "购物", "工资"}.issubset(categories)

            undo = _post_json(base + "/api/import-transactions/undo", {"batch_id": commit["batch_id"]})
            assert undo["removed"] == 4
            after_undo = _request(base + "/api/dashboard?month=2026-12")
            assert after_undo["transactions"] == []
            assert after_undo["summary"]["income"] == 0 and after_undo["summary"]["expenses"] == 0
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)

    assert SOURCE.read_bytes() == original, "网页导入不能修改原始 CSV"
    print("网页 CSV 导入冒烟通过：预览 4 笔可导入、1 行需修正；成功导入 4 笔，月度收入 8600.00 元、支出 162.90 元；重导提示 4 笔重复；撤销移除 4 笔；原始 CSV 未变。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
