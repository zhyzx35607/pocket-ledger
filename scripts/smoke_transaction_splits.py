#!/usr/bin/env python3
"""通过真实网页交易入口验证交易拆分与撤销。"""

from __future__ import annotations

import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
MONTH = "2026-12"
TRANSACTION_CENTS = 16850
SPLITS = [
    {"category": "食品", "amount_cents": 10020, "note": "蔬菜水果与牛奶"},
    {"category": "日用品", "amount_cents": 4830, "note": "清洁用品"},
    {"category": "个护用品", "amount_cents": 2000, "note": "洗护用品"},
]
EXPECTED_CATEGORIES = {item["category"]: item["amount_cents"] for item in SPLITS}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def request_json(base: str, path: str, payload: dict | None = None,
                 method: str | None = None) -> dict:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request = Request(
        base + path,
        data=body,
        method=method or ("POST" if payload is not None else "GET"),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=5) as response:
        return json.load(response)


def start_server(db_path: Path) -> tuple[subprocess.Popen, str]:
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        [sys.executable, "-m", "pocket_ledger", "serve", "--host", "127.0.0.1",
         "--port", str(port), "--db", str(db_path)],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if process.poll() is not None:
            detail = process.stderr.read() if process.stderr else ""
            raise AssertionError(f"账本服务未能启动：{detail}")
        try:
            with urlopen(base + "/", timeout=1):
                return process, base
        except (URLError, TimeoutError):
            time.sleep(0.1)
    stop_server(process)
    raise AssertionError("等待账本服务启动超时")


def stop_server(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3)


def report(base: str) -> dict:
    return request_json(base, f"/api/report?month={MONTH}")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="ledger-transaction-splits-") as folder:
        db_path = Path(folder) / "ledger.sqlite3"
        process, base = start_server(db_path)
        try:
            created = request_json(base, "/api/transactions", {
                "date": f"{MONTH}-12",
                "description": "混合消费拆分冒烟",
                "amount": "-168.50",
                "category": "未分类",
                "account_id": None,
            })
            transaction_id = int(created["transaction"]["id"])
            before = report(base)
            require(before["monthly_total_cents"] == TRANSACTION_CENTS,
                    "录入后的月支出总额不正确")
            require(before["category_totals"] == {"未分类": TRANSACTION_CENTS},
                    "录入后的原始分类统计不正确")

            detail = request_json(base, f"/api/transactions/{transaction_id}")
            require(detail["transaction"]["signed_amount_cents"] == -TRANSACTION_CENTS,
                    "真实交易入口创建的原始金额不正确")
            require(detail["splits"] == [], "新交易不应带有拆分明细")

            request_json(base, f"/api/transactions/{transaction_id}/splits", {
                "splits": SPLITS,
            })
            split_detail = request_json(base, f"/api/transactions/{transaction_id}")
            require(split_detail["remaining_cents"] == 0, "拆分后仍有未分配金额")
            require({item["category"]: item["amount_cents"] for item in split_detail["splits"]}
                    == EXPECTED_CATEGORIES, "交易拆分明细与预期不符")

            split_report = report(base)
            require(split_report["monthly_total_cents"] == TRANSACTION_CENTS,
                    "拆分改变了原始月支出总额")
            require(split_report["category_totals"] == EXPECTED_CATEGORIES,
                    "拆分后的分类统计不正确")
            require(sum(split_report["category_totals"].values()) == TRANSACTION_CENTS,
                    "拆分分类统计合计与原始交易金额不一致")

            request_json(base, f"/api/transactions/{transaction_id}/splits", method="DELETE")
            restored_detail = request_json(base, f"/api/transactions/{transaction_id}")
            require(restored_detail["splits"] == [], "撤销后仍存在拆分明细")
            require(restored_detail["remaining_cents"] == TRANSACTION_CENTS,
                    "撤销后原始交易金额没有恢复")
            restored = report(base)
            require(restored["monthly_total_cents"] == TRANSACTION_CENTS,
                    "撤销拆分改变了原始月支出总额")
            require(restored["category_totals"] == {"未分类": TRANSACTION_CENTS},
                    "撤销后原始分类统计没有恢复")
        finally:
            stop_server(process)

    print("通过：真实交易录入、分类拆分、原始总额核对及撤销恢复。")


if __name__ == "__main__":
    main()
