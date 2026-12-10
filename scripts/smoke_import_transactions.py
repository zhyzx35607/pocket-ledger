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
SOURCE = ROOT / "examples" / "bank_statement_sample.csv"
MAPPING = {
    "date": "交易日期",
    "amount": "交易金额（元）",
    "description": "交易对方",
    "category": "分类名称",
    "type": "交易类型",
    "account": "账户名称",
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
    # 附加一行同格式的坏日期，验证提交统计和失败行下载，不改动样例文件。
    failed_csv_text = csv_text.rstrip("\r\n") + "\n" + (
        "无效日期,2026-12-15,扫码支付,示例错误行,-12.34,演示银行卡,支出,其他,"
        "20261215120000006\n"
    )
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
            meta = _request(base + "/api/import-transactions/meta")
            assert meta["saved_mappings"] == []
            account_response = _post_json(base + "/api/accounts", {
                "name": "演示银行卡", "opening_balance": "0",
            })
            account_id = account_response["account"]["id"]
            assert next(item["id"] for item in _request(base + "/api/accounts")["accounts"]
                        if item["name"] == "演示银行卡") == account_id

            payload = {
                "csv_text": failed_csv_text,
                "filename": SOURCE.name,
                "mapping": MAPPING,
                "amount_direction": "signed",
                "encoding": "utf-8",
                "date_format": "yyyy-mm-dd",
                "decimal_separator": ".",
                "thousands_separator": "",
            }
            preview = _post_json(base + "/api/import-transactions/preview", payload)
            assert preview["summary"] == {"total": 6, "ready": 5, "duplicates": 0, "errors": 1}
            rows = preview["rows"]
            assert rows[0]["date"] == "2026-12-02"
            assert rows[0]["amount_cents"] == -2850 and rows[0]["category"] == "餐饮"
            assert rows[0]["description"] == "巷口咖啡"
            assert rows[0]["account_id"] == account_id and rows[0]["account_name"] == "演示银行卡"
            assert rows[2]["amount_cents"] == 860000 and rows[2]["category"] == "工资"
            assert rows[4]["amount_cents"] == 1800 and rows[4]["kind"] == "refund"
            assert rows[-1]["status"] == "error" and "日期" in rows[-1]["error"]

            commit = _post_json(base + "/api/import-transactions/commit", {
                **payload, "save_mapping": True, "mapping_name": "银行账单冒烟样例",
            })
            assert commit["imported"] == 5 and commit["duplicates"] == 0
            assert commit["failed"] == 1 and "示例错误行" in commit["failed_csv"]
            assert commit["batch_id"]
            saved = _request(base + "/api/import-transactions/meta")["saved_mappings"]
            saved_mapping = next(item["mapping"] for item in saved if item["name"] == "银行账单冒烟样例")
            assert all(saved_mapping[field] == header for field, header in MAPPING.items())

            duplicate_preview = _post_json(base + "/api/import-transactions/preview", payload)
            assert duplicate_preview["summary"] == {"total": 6, "ready": 0, "duplicates": 5, "errors": 1}
            dashboard = _request(base + "/api/dashboard?month=2026-12")
            summary = dashboard["summary"]
            assert summary["income"] == 8600.0 and summary["expenses"] == 162.9
            assert summary["refunds"] == 18.0 and summary["net"] == 8455.1
            assert len(dashboard["transactions"]) == 5
            refund = next(item for item in dashboard["transactions"] if item["kind"] == "refund")
            assert refund["description"] == "网购平台" and refund["amount_cents"] == 1800
            assert refund["account_id"] == account_id and refund["category"] == "购物"
            categories = {item["category"] for item in summary["categories"]}
            assert {"餐饮", "交通", "购物", "工资"}.issubset(categories)
            search = _request(base + "/api/dashboard?month=2026-12&q=%E5%B7%B7%E5%8F%A3%E5%92%96%E5%95%A1")
            assert len(search["transactions"]) == 1
            assert search["transactions"][0]["description"] == "巷口咖啡"
            assert search["transactions"][0]["account_name"] == "演示银行卡"

            undo = _post_json(base + "/api/import-transactions/undo", {"batch_id": commit["batch_id"]})
            assert undo["removed"] == 5
            after_undo = _request(base + "/api/dashboard?month=2026-12")
            assert after_undo["transactions"] == []
            assert after_undo["summary"]["income"] == 0 and after_undo["summary"]["expenses"] == 0
            assert after_undo["summary"]["refunds"] == 0
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)

    assert SOURCE.read_bytes() == original, "网页导入不能修改原始 CSV"
    print("网页 CSV 导入冒烟通过：银行账单预览 5 笔可导入、1 行需修正；成功导入 5 笔并关联演示银行卡，月度收入 8600.00 元、支出 162.90 元、退款 18.00 元；中文商户搜索有效，重导提示 5 笔重复；撤销移除 5 笔；原始 CSV 未变。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
