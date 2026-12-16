#!/usr/bin/env python3
"""通过运行中的本地 HTTP 服务验收退款导入、关联、统计、解除和持久化。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pocket_ledger.refund_links import link_refund  # noqa: E402

ARTIFACTS = ROOT / "acceptance"
SAMPLE = ROOT / "examples" / "refund_example.csv"


def request(base: str, path: str, method: str = "GET", data: bytes | None = None, content_type: str = "application/json"):
    req = Request(base + path, data=data, method=method, headers={"Content-Type": content_type})
    try:
        with urlopen(req, timeout=3) as response:
            return response.status, response.read(), response.headers
    except HTTPError as error:
        return error.code, error.read(), error.headers


def json_request(base: str, path: str, method: str = "GET", value: dict | None = None):
    payload = json.dumps(value, ensure_ascii=False).encode("utf-8") if value is not None else None
    status, body, _ = request(base, path, method, payload)
    parsed = json.loads(body) if body else {}
    if status >= 400:
        raise AssertionError(f"{method} {path} 返回 {status}: {parsed}")
    return parsed


def start_server(port: int, db_path: Path) -> subprocess.Popen:
    env = os.environ.copy()
    env.update({"POCKET_LEDGER_DB": str(db_path), "POCKET_LEDGER_PORT": str(port)})
    return subprocess.Popen(
        [sys.executable, "-m", "pocket_ledger"], cwd=ROOT, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def wait_ready(process: subprocess.Popen, base: str) -> None:
    deadline = time.time() + 10
    while time.time() < deadline:
        if process.poll() is not None:
            raise AssertionError("Pocket Ledger 服务提前退出")
        try:
            status, _, _ = request(base, "/")
            if status == 200:
                return
        except OSError:
            pass
        time.sleep(0.1)
    raise AssertionError("Pocket Ledger 服务未能启动")


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def verify_refund_limit() -> None:
    transactions = [
        {"id": "expense", "kind": "expense", "amount_cents": 10000},
        {"id": "refund-one", "kind": "refund", "amount_cents": 6000},
        {"id": "refund-two", "kind": "refund", "amount_cents": 4001},
    ]
    try:
        link_refund(transactions, [{"refund_id": "refund-one", "expense_id": "expense"}], "refund-two", "expense")
    except ValueError:
        return
    raise AssertionError("累计退款超过原支出时仍允许关联")


def main() -> None:
    verify_refund_limit()
    ARTIFACTS.mkdir(exist_ok=True)
    db_path = ARTIFACTS / "smoke-ledger.sqlite3"
    db_path.unlink(missing_ok=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    process = start_server(port, db_path)
    try:
        wait_ready(process, base)
        status, page, _ = request(base, "/refund-links")
        page_text = page.decode("utf-8")
        check(status == 200 and "口袋账本" in page_text, "首页没有返回实际账本页面")
        (ARTIFACTS / "page.html").write_bytes(page)
        check("退款关联原支出" in page_text, "退款关联首页不可用")
        for asset in ("refund-links-ui.js", "refund-links-ui.css"):
            status, content, _ = request(base, f"/static/{asset}")
            check(status == 200 and content, f"页面资源 {asset} 未能加载")

        csv_content = SAMPLE.read_bytes()
        status, body, _ = request(
            base, "/api/import", "POST", json.dumps({"csv": csv_content.decode("utf-8")}).encode("utf-8")
        )
        imported = json.loads(body)
        check(status == 201 and imported["imported"] == 7, "示例账单未完整导入")

        transactions = json_request(base, "/api/transactions")["transactions"]
        by_description = {item["description"]: item for item in transactions}
        source = by_description["咖啡机"]
        first_refund = by_description["咖啡机部分退款"]
        second_refund = by_description["咖啡机第二次退款"]

        before = json_request(base, "/api/summary?month=2026-01")
        check(before["consumption"] == {
            "gross_expense_cents": 150000, "refund_cents": 0,
            "pending_refund_cents": 0, "net_expense_cents": 150000,
        }, "关联前一月消费统计不正确")
        check(before["cashflow"] == {
            "income_cents": 500000, "refund_cents": 20000,
            "expense_cents": 150000, "net_cents": 370000,
        }, "一月现金流没有独立计算收入、退款和支出")
        (ARTIFACTS / "summary-before-january.json").write_text(
            json.dumps(before, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        for refund in (first_refund, second_refund):
            json_request(base, "/api/refund-links", "POST", {
                "refund_id": refund["id"], "expense_id": source["id"],
            })

        jan = json_request(base, "/api/summary?month=2026-01")
        feb = json_request(base, "/api/summary?month=2026-02")
        check(jan["consumption"] == {
            "gross_expense_cents": 150000, "refund_cents": 50000,
            "pending_refund_cents": 0, "net_expense_cents": 100000,
        }, "两次退款没有归回一月原消费")
        check(jan["categories"] == [
            {"category": "家电", "gross_expense_cents": 120000, "refund_cents": 50000,
             "pending_refund_cents": 0, "net_expense_cents": 70000},
            {"category": "食品", "gross_expense_cents": 30000, "refund_cents": 0,
             "pending_refund_cents": 0, "net_expense_cents": 30000},
        ], "一月分类净支出不正确")
        check(jan["cashflow"] == before["cashflow"], "关联操作改变了实际到账月份现金流")
        check(feb["cashflow"] == {
            "income_cents": 400000, "refund_cents": 30000,
            "expense_cents": 50000, "net_cents": 380000,
        }, "二月现金流未按退款到账日计算")
        check(feb["consumption"] == {
            "gross_expense_cents": 50000, "refund_cents": 0,
            "pending_refund_cents": 0, "net_expense_cents": 50000,
        }, "跨月退款被错误扣减二月消费")
        (ARTIFACTS / "summary-linked-january.json").write_text(
            json.dumps(jan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (ARTIFACTS / "summary-linked-february.json").write_text(
            json.dumps(feb, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        linked = json_request(base, "/api/transactions")["transactions"]
        by_id = {item["id"]: item for item in linked}
        check(by_id[first_refund["id"]]["linked_expense_id"] == source["id"], "退款详情未显示原支出")
        check(by_id[second_refund["id"]]["linked_expense_id"] == source["id"], "同一支出的第二次退款未关联")
        check(source["amount_cents"] - first_refund["amount_cents"] - second_refund["amount_cents"] == 70000,
              "原始金额减去两次部分退款后净支出不正确")
        candidates = json_request(base, f"/api/candidates?refund_id={first_refund['id']}&q=%E5%92%96%E5%95%A1%E6%9C%BA")["candidates"]
        coffee = next(item for item in candidates if item["id"] == source["id"])
        check(coffee["linked_refund_cents"] == 50000 and coffee["remaining_cents"] == 70000,
              "候选支出的累计退款和实际剩余金额不正确")

        json_request(base, f"/api/refund-links?refund_id={first_refund['id']}", "DELETE")
        unlinked = json_request(base, "/api/summary?month=2026-01")
        check(unlinked["consumption"]["net_expense_cents"] == 120000, "解除关联没有恢复原支出净额")
        unlinked_rows = json_request(base, "/api/transactions")["transactions"]
        check(next(item for item in unlinked_rows if item["id"] == first_refund["id"])["linked_expense_id"] is None,
              "解除关联后退款详情仍保留原支出")
        json_request(base, "/api/refund-links", "POST", {
            "refund_id": first_refund["id"], "expense_id": source["id"],
        })
    finally:
        process.terminate()
        process.wait(timeout=5)

    process = start_server(port, db_path)
    try:
        wait_ready(process, base)
        persisted = json_request(base, "/api/transactions")["transactions"]
        by_id = {item["id"]: item for item in persisted}
        check(by_id[first_refund["id"]]["linked_expense_id"] == source["id"], "重启后第一次退款关联未保留")
        check(by_id[second_refund["id"]]["linked_expense_id"] == source["id"], "重启后第二次退款关联未保留")
        final_summary = json_request(base, "/api/summary?month=2026-01")
        check(final_summary["consumption"]["net_expense_cents"] == 100000, "重启后净支出发生变化")
        status, export, _ = request(base, "/api/export.csv")
        check(status == 200 and "关联原支出" in export.decode("utf-8-sig"), "CSV 导出缺少退款关联信息")
        (ARTIFACTS / "export.csv").write_bytes(export)
        (ARTIFACTS / "summary-after-restart-january.json").write_text(
            json.dumps(final_summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    finally:
        process.terminate()
        process.wait(timeout=5)

    for suffix in ("", "-shm", "-wal"):
        Path(str(db_path) + suffix).unlink(missing_ok=True)

    print("退款冒烟通过：导入 7 笔，关联两次部分退款，核对一月/二月口径，执行解除并重连，重启后数据保留。")
    print(f"验收材料：{ARTIFACTS.relative_to(ROOT)}/")


if __name__ == "__main__":
    main()
