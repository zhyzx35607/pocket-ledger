#!/usr/bin/env python3
"""通过真实网页服务演练跨月退款、待退款、修改和重启持久化。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def request(base: str, path: str, method: str = "GET", payload: object | None = None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=4) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


def api(base: str, path: str, method: str = "GET", payload: object | None = None) -> dict:
    status, body = request(base, path, method, payload)
    result = json.loads(body) if body else {}
    if status >= 400:
        raise AssertionError(f"{method} {path} 返回 {status}：{result}")
    return result


def webpage(base: str, path: str) -> str:
    status, body = request(base, path)
    if status != 200:
        raise AssertionError(f"网页 {path} 返回 {status}")
    return body.decode("utf-8")


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def start_server(db_path: Path, port: int) -> subprocess.Popen:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.Popen(
        [sys.executable, "-m", "pocket_ledger", "serve", "--db", str(db_path),
         "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def wait_ready(process: subprocess.Popen, base: str) -> None:
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError("口袋账本网页服务提前退出")
        try:
            status, _ = request(base, "/")
            if status == 200:
                return
        except OSError:
            pass
        time.sleep(0.1)
    raise AssertionError("口袋账本网页服务未能启动")


def stop_server(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def month_summary(base: str, month: str) -> dict:
    return api(base, f"/api/dashboard?month={month}")["summary"]


def main() -> None:
    scratch = ROOT / ".tmp"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="refund-ledger-smoke-", dir=scratch) as directory:
        db_path = Path(directory) / "ledger.sqlite3"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{port}"

        process = start_server(db_path, port)
        try:
            wait_ready(process, base)
            home_page = webpage(base, "/")
            check("口袋账本" in home_page, "真实账本首页没有加载")
            check(all(label in home_page for label in (
                "实际消费（归原消费月）", "本月到账退款", "原消费关联待退款", "待退款不计入已到账现金",
            )), "首页没有展示净消费、到账退款和待退款说明")

            expense = api(base, "/api/transactions", "POST", {
                "date": "2026-11-30", "description": "跨月消费示例", "category": "家电", "amount": "-300.00",
            })["transaction"]
            check(expense["kind"] == "expense" and expense["amount_cents"] == -30000,
                  "300 元消费没有通过真实交易录入流程保存")

            first = api(base, f"/api/transactions/{expense['id']}/refunds", "POST", {
                "date": "2026-12-02", "amount": "80.00", "description": "第一次到账退款", "status": "received",
            })["refund"]
            second = api(base, f"/api/transactions/{expense['id']}/refunds", "POST", {
                "date": "2026-12-05", "amount": "40.00", "description": "第二次到账退款", "status": "received",
            })["refund"]
            pending = api(base, f"/api/transactions/{expense['id']}/refunds", "POST", {
                "date": "2026-12-07", "amount": "25.00", "description": "商家承诺退款", "status": "pending",
            })["refund"]

            november = month_summary(base, "2026-11")
            december = month_summary(base, "2026-12")
            check(november["consumption"] == {
                "gross_expense_cents": 30000, "refund_cents": 12000,
                "pending_refund_cents": 2500, "net_expense_cents": 18000,
            }, "11 月消费没有扣除已到账的两笔退款或单独列出待退款")
            check(november["cashflow"]["expense_cents"] == 30000
                  and november["cashflow"]["refund_cents"] == 0,
                  "11 月现金流未按实际发生日期记录")
            check(december["cashflow"] == {
                "income_cents": 0, "refund_cents": 12000,
                "expense_cents": 0, "net_cents": 12000,
            }, "12 月现金流应只计入两笔已到账退款")
            check(december["consumption"]["gross_expense_cents"] == 0
                  and december["consumption"]["refund_cents"] == 0,
                  "跨月退款错误地抵扣了 12 月消费")

            expense_detail = api(base, f"/api/transactions/{expense['id']}")
            refund_detail = api(base, f"/api/transactions/{first['id']}")
            detail = expense_detail["refund_detail"]
            check(len(detail["linked_refunds"]) == 2 and len(detail["pending_refunds"]) == 1,
                  "原消费详情没有回显两笔到账退款和一笔待退款")
            check(refund_detail["refund_detail"]["linked_expense"]["id"] == expense["id"],
                  "退款详情没有链接回原消费")

            expense_page = webpage(base, f"/transactions/{expense['id']}")
            check(all(label in expense_page for label in (
                "退款与实际支出", "原消费</dt><dd>¥300.00", "已到账退款</dt><dd>¥120.00",
                "实际支出</dt><dd>¥180.00", "待退款</dt><dd>¥25.00", "登记退款",
            )), "消费详情没有展示退款金额、净支出或登记入口")
            check(f'href="/transactions/{first["id"]}">到账日期：2026-12-02 · 第一次到账退款 · ¥80.00</a>' in expense_page
                  and f'href="/transactions/{second["id"]}">到账日期：2026-12-05 · 第二次到账退款 · ¥40.00</a>' in expense_page,
                  "消费详情没有提供逐笔到账记录回看链接")
            check(f'href="/transactions/{pending["id"]}">登记日期：2026-12-07 · 商家承诺退款 · ¥25.00</a>' in expense_page,
                  "消费详情没有提供待退款登记日期和回看链接")
            refund_page = webpage(base, f"/transactions/{first['id']}")
            check(f'href="/transactions/{expense["id"]}"' in refund_page
                  and "跨月消费示例" in refund_page and "¥300.00" in refund_page,
                  "到账退款页面没有显示返回原消费的链接")
        finally:
            stop_server(process)

        process = start_server(db_path, port)
        try:
            wait_ready(process, base)
            persisted_detail = api(base, f"/api/transactions/{expense['id']}")["refund_detail"]
            check(len(persisted_detail["linked_refunds"]) == 2
                  and len(persisted_detail["pending_refunds"]) == 1,
                  "重启后退款关联或待退款状态丢失")
            pending_item = next(item for item in persisted_detail["pending_refunds"] if item["id"] == pending["id"])
            check(pending_item["kind"] == "refund_pending", "重启后待退款状态没有保留")

            api(base, f"/api/transactions/{second['id']}", "PATCH", {"amount": "50.00"})
            november = month_summary(base, "2026-11")
            december = month_summary(base, "2026-12")
            check(november["consumption"]["net_expense_cents"] == 17000,
                  "修改退款后原消费月净支出应为 170 元")
            check(november["consumption"]["pending_refund_cents"] == 2500,
                  "修改已到账退款不应改变待退款金额")
            check(december["cashflow"]["refund_cents"] == 13000
                  and december["cashflow"]["net_cents"] == 13000,
                  "修改退款后 12 月实际到账现金流应为 130 元")
        finally:
            stop_server(process)

    print("退款冒烟通过：300 元跨月消费，80 元和 40 元分次到账，25 元待退款；重启后关联保留，修改后净支出为 170 元。")


if __name__ == "__main__":
    main()
