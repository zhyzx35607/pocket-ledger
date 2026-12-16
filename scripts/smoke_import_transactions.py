#!/usr/bin/env python3
"""用真实 HTTP 服务检查 CSV 预览、编辑、导入、重启和撤销。"""

from __future__ import annotations

import csv
import io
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
    "note": "自定义备注",
    "type": "交易类型",
    "account": "账户名称",
}
MONTH_URL = "/api/dashboard?month=2026-12"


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


def _start_server(db_path: Path, env: dict[str, str]) -> tuple[subprocess.Popen, str]:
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
                assert "导入银行账单" in page and "检查导入预览" in page
                return server, base
            except (OSError, URLError):
                time.sleep(0.2)
    except Exception:
        _stop_server(server)
        raise
    _stop_server(server)
    raise AssertionError("本地网页导入向导未能启动")


def _stop_server(server: subprocess.Popen) -> None:
    if server.poll() is not None:
        return
    server.terminate()
    try:
        server.wait(timeout=5)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait(timeout=5)


def _accounts(base: str) -> list[dict]:
    return _request(base + "/api/accounts")["accounts"]


def main() -> int:
    original = SOURCE.read_bytes()
    source_reader = csv.DictReader(io.StringIO(original.decode("utf-8"), newline=""))
    fieldnames = [*source_reader.fieldnames, "自定义备注"]
    rows = list(source_reader)
    for row, note in zip(
        rows, ("咖啡账单备注", "通勤账单备注", "工资账单备注", "采购账单备注", "退款账单备注"),
    ):
        row["自定义备注"] = note
    rows.append({
        "交易日期": "无效日期",
        "交易时间": "2026-12-15 12:00:00",
        "交易摘要": "扫码支付",
        "交易对方": "示例错误行",
        "交易金额（元）": "-12.34",
        "账户名称": "演示银行卡",
        "交易类型": "支出",
        "分类名称": "其他",
        "银行流水号": "20261215120000006",
        "自定义备注": "失败行备注",
    })
    csv_output = io.StringIO(newline="")
    writer = csv.DictWriter(csv_output, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    failed_csv_text = csv_output.getvalue()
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
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")

    with tempfile.TemporaryDirectory(prefix="smoke-import-") as folder:
        db_path = Path(folder) / "ledger.sqlite3"
        server, base = _start_server(db_path, env)
        try:
            page = _request(base + "/import-transactions")
            assert "保存这组字段映射" in page and "确认导入账本" in page
            assert 'id="skip-duplicates" type="checkbox" checked' in page
            assert 'id="map-note"' in page
            app = _request(base + "/import-static/app.js")
            assert "/api/import-transactions/preview" in app
            assert "rowOverrides" in app and "downloadFailures" in app and "note: $('map-note')" in app
            assert "skip_duplicates: skipDuplicates" in app and "updateDuplicateSelection" in app
            meta = _request(base + "/api/import-transactions/meta")
            assert meta["saved_mappings"] == []

            account_response = _post_json(base + "/api/accounts", {
                "name": "演示银行卡", "opening_balance": "0",
            })
            account_id = account_response["account"]["id"]
            assert next(item["id"] for item in _accounts(base) if item["name"] == "演示银行卡") == account_id
            seeded = _post_json(base + "/api/transactions", {
                "date": "2026-12-01", "description": "既有账本记录", "amount": "-5.00",
                "category": "既有分类", "account_id": account_id,
            })["transaction"]
            assert seeded["id"]

            before_preview = _request(base + MONTH_URL)
            balance_before = next(item["current_balance_cents"] for item in _accounts(base)
                                  if item["id"] == account_id)
            preview = _post_json(base + "/api/import-transactions/preview", payload)
            assert preview["summary"] == {"total": 6, "ready": 5, "duplicates": 0, "errors": 1}
            rows = preview["rows"]
            assert rows[0]["date"] == "2026-12-02"
            assert rows[0]["amount_cents"] == -2850 and rows[0]["category"] == "餐饮"
            assert rows[0]["description"] == "巷口咖啡"
            assert rows[0]["note"] == "咖啡账单备注"
            assert rows[0]["account_id"] == account_id and rows[0]["account_name"] == "演示银行卡"
            assert rows[2]["amount_cents"] == 860000 and rows[2]["category"] == "工资"
            assert rows[4]["amount_cents"] == 1800 and rows[4]["kind"] == "refund"
            assert rows[-1]["status"] == "error" and "日期" in rows[-1]["error"]

            # 放弃这次预览时无需回滚：服务端尚未收到提交请求，原账本应逐项不变。
            assert _request(base + MONTH_URL) == before_preview
            assert next(item["current_balance_cents"] for item in _accounts(base)
                        if item["id"] == account_id) == balance_before

            override = {"line_number": 5, "category": "家庭用品", "note": "冒烟分类备注"}
            commit = _post_json(base + "/api/import-transactions/commit", {
                **payload,
                "row_overrides": [override],
                "save_mapping": True,
                "mapping_name": "银行账单冒烟样例",
            })
            assert commit["imported"] == 5 and commit["duplicates"] == 0
            assert commit["failed"] == 1 and commit["batch_id"]
            assert "示例错误行" in commit["failed_csv"] and "导入失败" in commit["failed_csv"]
            # 服务端返回的失败行内容即页面下载按钮保存的 CSV 内容。
            failure_path = Path(folder) / "导入失败与重复行.csv"
            failure_path.write_text(commit["failed_csv"], encoding="utf-8-sig")
            assert "示例错误行" in failure_path.read_text(encoding="utf-8-sig")

            saved = _request(base + "/api/import-transactions/meta")["saved_mappings"]
            saved_mapping = next(item["mapping"] for item in saved if item["name"] == "银行账单冒烟样例")
            assert all(saved_mapping[field] == header for field, header in MAPPING.items())
            duplicate_preview = _post_json(base + "/api/import-transactions/preview", payload)
            assert duplicate_preview["summary"] == {"total": 6, "ready": 0, "duplicates": 5, "errors": 1}

            skipped = _post_json(base + "/api/import-transactions/commit", payload)
            assert skipped["imported"] == 0 and skipped["duplicates"] == 5
            assert skipped["failed"] == 1 and skipped["batch_id"] is None
            skipped_rows = list(csv.DictReader(io.StringIO(skipped["failed_csv"], newline="")))
            assert len(skipped_rows) == 6
            assert sum(row["导入状态"] == "重复，已跳过" for row in skipped_rows) == 5
            assert sum(row["导入状态"] == "导入失败" for row in skipped_rows) == 1

            included = _post_json(base + "/api/import-transactions/commit", {
                **payload,
                "row_overrides": [override],
                "skip_duplicates": False,
            })
            assert included["imported"] == 5 and included["duplicates"] == 0
            assert included["failed"] == 1 and included["batch_id"]
            included_failures = list(csv.DictReader(io.StringIO(included["failed_csv"], newline="")))
            assert len(included_failures) == 1
            assert included_failures[0]["交易对方"] == "示例错误行"
            assert included_failures[0]["导入状态"] == "导入失败"

            dashboard = _request(base + MONTH_URL)
            summary = dashboard["summary"]
            assert summary["income"] == 17200.0 and summary["expenses"] == 330.8
            assert summary["refunds"] == 36.0 and summary["net"] == 16905.2
            assert len(dashboard["transactions"]) == 11
            imported = next(item for item in dashboard["transactions"] if item["description"] == "邻里超市")
            assert imported["category"] == "家庭用品" and imported["note"] == override["note"]
            coffee = next(item for item in dashboard["transactions"] if item["description"] == "巷口咖啡")
            assert coffee["note"] == "咖啡账单备注"
            categories = {item["category"]: item for item in summary["categories"]}
            assert categories["家庭用品"]["net_expense_cents"] == 25680
            assert categories["既有分类"]["net_expense_cents"] == 500
            imported_balance = balance_before + 2 * sum(
                row["amount_cents"] for row in rows if row["status"] == "ready"
            )
            assert imported_balance == next(
                item["current_balance_cents"] for item in _accounts(base) if item["id"] == account_id
            )

            search = _request(base + "/api/dashboard?month=2026-12&q=%E5%B7%B7%E5%8F%A3%E5%92%96%E5%95%A1")
            assert len(search["transactions"]) == 2
            assert all(item["account_name"] == "演示银行卡" for item in search["transactions"])
        finally:
            _stop_server(server)

        # 使用同一 SQLite 文件重启服务，检查导入记录、备注、月汇總和账户余额均已持久化。
        server, base = _start_server(db_path, env)
        try:
            after_restart = _request(base + MONTH_URL)
            assert len(after_restart["transactions"]) == 11
            persisted = next(item for item in after_restart["transactions"]
                             if item["description"] == "邻里超市")
            assert persisted["category"] == "家庭用品" and persisted["note"] == "冒烟分类备注"
            assert after_restart["summary"]["income"] == 17200.0
            assert after_restart["summary"]["expenses"] == 330.8
            assert after_restart["summary"]["refunds"] == 36.0
            persisted_balance = next(item["current_balance_cents"] for item in _accounts(base)
                                     if item["id"] == account_id)
            assert persisted_balance == imported_balance

            included_undo = _post_json(base + "/api/import-transactions/undo", {
                "batch_id": included["batch_id"],
            })
            assert included_undo["removed"] == 5
            after_included_undo = _request(base + MONTH_URL)
            assert len(after_included_undo["transactions"]) == 6
            assert after_included_undo["summary"]["income"] == 8600.0
            assert after_included_undo["summary"]["expenses"] == 167.9
            assert after_included_undo["summary"]["refunds"] == 18.0
            assert next(item["current_balance_cents"] for item in _accounts(base)
                        if item["id"] == account_id) == balance_before + 845510

            undo = _post_json(base + "/api/import-transactions/undo", {"batch_id": commit["batch_id"]})
            assert undo["removed"] == 5
            after_undo = _request(base + MONTH_URL)
            assert len(after_undo["transactions"]) == 1
            assert after_undo["transactions"][0]["id"] == seeded["id"]
            assert after_undo["transactions"][0]["description"] == "既有账本记录"
            assert after_undo["summary"]["income"] == 0 and after_undo["summary"]["expenses"] == 5
            assert after_undo["summary"]["refunds"] == 0
            assert next(item["current_balance_cents"] for item in _accounts(base)
                        if item["id"] == account_id) == balance_before
        finally:
            _stop_server(server)

    assert SOURCE.read_bytes() == original, "网页导入不能修改原始 CSV"
    print("网页 CSV 导入冒烟通过：预览与取消未改动账本；修改分类和备注后导入 5 笔，失败行 CSV 可下载；同库重启后月度汇总与账户余额一致；撤销仅移除本批次，保留既有交易；原始 CSV 未变。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
