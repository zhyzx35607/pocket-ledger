#!/usr/bin/env python3
"""通过真实网页服务验证银行流水核对、补记和刷新恢复。"""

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
CSV_TEXT = (
    "交易日期,交易金额,交易说明\n"
    "2026-12-02,-28.50,巷口咖啡\n"
    "2026-12-05,-6.00,地铁通勤\n"
    "2026-12-06,-35.60,邻里超市补记\n"
    "2026-12-04,-15.00,图书馆文具\n"
    "2026-12-07,-20.00,便利店待核\n"
)
MAPPING = {"date": "交易日期", "amount": "交易金额", "description": "交易说明"}


def request(url: str, payload: dict | None = None):
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"} if data is not None else {}
    with urlopen(Request(url, data=data, headers=headers), timeout=5) as response:
        body = response.read()
        if "application/json" in response.headers.get("Content-Type", ""):
            return json.loads(body.decode("utf-8"))
        return body.decode("utf-8")


def post_json(url: str, payload: dict):
    try:
        return request(url, payload)
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise AssertionError(f"{url} 返回 HTTP {error.code}: {detail}") from error


def start_server(db_path: Path, env: dict[str, str]) -> tuple[subprocess.Popen, str]:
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
    for _ in range(100):
        if server.poll() is not None:
            raise AssertionError(f"本地网页服务提前退出：{server.stderr.read().strip()}")
        try:
            request(base + "/statement-reconciliation")
            return server, base
        except HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            stop_server(server)
            raise AssertionError(
                f"本地网页服务已启动，但核对页面返回 HTTP {error.code}: {detail}"
            ) from error
        except (OSError, URLError):
            time.sleep(0.1)
    server.terminate()
    server.wait(timeout=5)
    raise AssertionError("本地流水核对页面未能启动")


def stop_server(server: subprocess.Popen) -> None:
    server.terminate()
    try:
        server.wait(timeout=5)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait(timeout=5)


def add_transaction(base: str, date: str, description: str, amount: str, category: str, account_id: int):
    return post_json(base + "/api/transactions", {
        "date": date,
        "description": description,
        "amount": amount,
        "category": category,
        "account_id": account_id,
    })["transaction"]


def main() -> int:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    with tempfile.TemporaryDirectory(prefix=".smoke-statement-reconciliation-", dir=ROOT) as folder:
        db_path = Path(folder) / "ledger.sqlite3"
        server, base = start_server(db_path, env)
        try:
            page = request(base + "/statement-reconciliation")
            assert "银行流水核对" in page
            account = post_json(base + "/api/accounts", {"name": "示例银行卡", "opening_balance": "0"})["account"]
            account_id = account["id"]

            coffee = add_transaction(base, "2026-12-02", "咖啡消费", "-28.50", "餐饮", account_id)
            metro = add_transaction(base, "2026-12-03", "地铁月卡", "-6.00", "交通", account_id)
            add_transaction(base, "2026-12-04", "图书馆文具", "-15.00", "学习", account_id)
            add_transaction(base, "2026-12-08", "本次账单未列出的书店", "-17.00", "学习", account_id)

            session = post_json(base + "/api/statement-reconciliation/preview", {
                "csv_text": CSV_TEXT,
                "filename": "示例银行流水.csv",
                "mapping": MAPPING,
                "account_id": account_id,
                "date_from": "2026-12-01",
                "date_to": "2026-12-10",
                "date_window_days": 2,
                "amount_direction": "signed",
                "encoding": "utf-8",
                "date_format": "yyyy-mm-dd",
                "decimal_separator": ".",
                "thousands_separator": ",",
            })
            session_id = session["session_id"]
            rows = session["items"]
            assert session["account_id"] == account_id
            assert session["summary"]["total"] == 5
            assert session["summary"]["ledger_only"] >= 1
            assert [row["amount_cents"] for row in rows] == [-2850, -600, -3560, -1500, -2000]

            normal, near_date, missing, duplicate, unchecked = rows
            assert normal["classification"] == "流水独有"
            assert any(candidate["transaction_id"] == coffee["id"] for candidate in normal["ledger_candidates"])
            assert near_date["classification"] == "流水独有"
            assert any(
                candidate["transaction_id"] == metro["id"] and candidate["days_apart"] == 2
                for candidate in near_date["ledger_candidates"]
            )
            assert missing["classification"] == "流水独有" and not missing["ledger_candidates"]
            assert duplicate["classification"] == "疑似重复" and duplicate["duplicate_suspected"]
            assert unchecked["classification"] == "流水独有"
            assert any(item["description"] == "本次账单未列出的书店" for item in session["ledger_only"])

            normal_path = f"/api/statement-reconciliation/{session_id}/items/{normal['id']}/link"
            linked = post_json(base + normal_path, {"transaction_id": coffee["id"]})
            assert next(row for row in linked["items"] if row["id"] == normal["id"])["classification"] == "已匹配"
            nearby_path = f"/api/statement-reconciliation/{session_id}/items/{near_date['id']}/link"
            linked = post_json(base + nearby_path, {"transaction_id": metro["id"]})
            assert next(row for row in linked["items"] if row["id"] == near_date["id"])["classification"] == "已匹配"

            confirmation = post_json(
                base + f"/api/statement-reconciliation/{session_id}/items/{missing['id']}/confirm",
                {"category": "购物"},
            )
            recorded = next(row for row in confirmation["items"] if row["id"] == missing["id"])
            assert recorded["classification"] == "已补记"
            assert recorded["confirmed_transaction_id"] == confirmation["recorded_transaction_id"]
        finally:
            stop_server(server)

        # 用同一数据库重新启动真实应用，验证会话和补记状态均已持久化。
        server, base = start_server(db_path, env)
        try:
            restored = request(base + f"/api/statement-reconciliation/{session_id}")
            rows_by_id = {row["id"]: row for row in restored["items"]}
            assert rows_by_id[normal["id"]]["classification"] == "已匹配"
            assert rows_by_id[near_date["id"]]["classification"] == "已匹配"
            assert rows_by_id[missing["id"]]["classification"] == "已补记"
            assert rows_by_id[duplicate["id"]]["classification"] == "疑似重复"
            assert rows_by_id[unchecked["id"]]["classification"] == "流水独有"

            dashboard = request(base + "/api/dashboard?month=2026-12")
            transactions = dashboard["transactions"]
            added = [item for item in transactions if item["description"] == "邻里超市补记"]
            assert len(added) == 1
            assert added[0]["amount_cents"] == -3560 and added[0]["account_id"] == account_id
            assert added[0]["category"] == "购物"
            assert not any(item["description"] == "便利店待核" for item in transactions)
            assert len(transactions) == 5
        finally:
            stop_server(server)

    print("银行流水核对冒烟通过：字段映射和收支金额解析正确，匹配候选支持日期差两天，账本独有和疑似重复提示正确；确认补记一笔后重启恢复成功，未选流水未写入账本。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
