"""已安装 pocket-ledger CLI 与网页账户转账端到端冒烟。"""

from __future__ import annotations

import json
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import date
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

CLI = shutil.which("pocket-ledger") or ""


def cli(*args: str) -> str:
    result = subprocess.run(
        [CLI, *args], check=True, text=True, capture_output=True, timeout=45
    )
    return result.stdout


def request(base: str, path: str, payload: dict | None = None, method: str | None = None) -> dict | str:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    with urlopen(Request(base + path, data=data, headers=headers, method=method), timeout=15) as response:
        body = response.read().decode("utf-8")
    return json.loads(body) if "json" in response.headers.get("Content-Type", "") else body


def wait_for_server(process: subprocess.Popen, base: str) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if process.poll() is not None:
            output = process.stdout.read() if process.stdout else ""
            raise RuntimeError(f"已安装网页入口提前退出（{process.returncode}）：{output}")
        try:
            request(base, "/transfers")
            return
        except (OSError, URLError):
            time.sleep(0.1)
    raise RuntimeError("已安装网页入口在 10 秒内未能启动")


def start_server(db: Path) -> tuple[subprocess.Popen, str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process = subprocess.Popen(
        [CLI, "serve", "--db", str(db), "--host", "127.0.0.1", "--port", str(port)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    base = f"http://127.0.0.1:{port}"
    wait_for_server(process, base)
    return process, base


def stop_server(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def verify_legacy_database(db: Path, month: str) -> None:
    """用旧版无账户字段的账本验证迁移后账目、退款与拆分仍可读取。"""
    with sqlite3.connect(db) as conn:
        conn.executescript("""
            CREATE TABLE transactions (
                id INTEGER PRIMARY KEY, date TEXT NOT NULL, description TEXT NOT NULL,
                amount_cents INTEGER NOT NULL, category TEXT NOT NULL, source_hash TEXT NOT NULL UNIQUE
            );
            CREATE TABLE splits (
                id INTEGER PRIMARY KEY, transaction_id INTEGER NOT NULL, category TEXT NOT NULL,
                amount_cents INTEGER NOT NULL, note TEXT NOT NULL DEFAULT '', position INTEGER NOT NULL
            );
        """)
        day = date.today().isoformat()
        conn.executemany(
            "INSERT INTO transactions(id,date,description,amount_cents,category,source_hash) VALUES(?,?,?,?,?,?)",
            [
                (1, day, "历史未归属支出", -5000, "未分类", "legacy-expense"),
                (2, day, "历史退款", 2000, "退款", "legacy-refund"),
                (3, day, "历史拆分消费", -10000, "其他", "legacy-split"),
            ],
        )
        conn.executemany(
            "INSERT INTO splits(id,transaction_id,category,amount_cents,note,position) VALUES(?,?,?,?,?,?)",
            [(1, 3, "食品", 4000, "历史食品", 0), (2, 3, "交通", 6000, "历史交通", 1)],
        )

    db_arg = ("--db", str(db))
    cli("transfer", "list", *db_arg)  # 真实 CLI 执行旧库升级。
    process, base = start_server(db)
    try:
        dashboard = request(base, f"/api/dashboard?month={month}")
        rows = dashboard["transactions"]
        if {row["description"] for row in rows} != {"历史未归属支出", "历史退款", "历史拆分消费"}:
            raise AssertionError(f"旧库交易或退款在网页账本中缺失：{rows}")
        if any(row["account_id"] is not None for row in rows):
            raise AssertionError("旧库未归属交易迁移后被错误归到某个账户")
        if dashboard["summary"]["income"] != 20.0 or dashboard["summary"]["expenses"] != 150.0:
            raise AssertionError(f"旧库收支统计错误：{dashboard['summary']}")
        detail = request(base, "/api/transactions/3")
        if [row["category"] for row in detail["splits"]] != ["食品", "交通"] or detail["remaining_cents"] != 0:
            raise AssertionError(f"旧库分类拆分未能查看：{detail}")
        page = request(base, "/transactions/3")
        if "食品" not in page or "交通" not in page:
            raise AssertionError("旧库交易详情页未显示分类拆分")
    finally:
        stop_server(process)


def main() -> None:
    if not CLI or Path(CLI).resolve().parent != Path(sys.prefix, "bin").resolve():
        raise RuntimeError("冒烟必须使用当前虚拟环境中已安装的 pocket-ledger 命令")

    month = date.today().strftime("%Y-%m")
    transfer_date = date.today().isoformat()
    with tempfile.TemporaryDirectory(prefix="pocket-ledger-transfer-smoke-") as folder:
        db = Path(folder) / "ledger.sqlite3"
        db_arg = ("--db", str(db))
        source = cli("account", "add", "--name", "演示零钱", "--opening-balance", "1000.00", *db_arg)
        target = cli("account", "add", "--name", "演示银行卡", "--opening-balance", "100.00", *db_arg)
        source_id = int(re.search(r"#(\d+)", source).group(1))
        target_id = int(re.search(r"#(\d+)", target).group(1))
        created = cli(
            "transfer", "add", "--from-account", str(source_id), "--to-account", str(target_id),
            "--amount", "200.00", "--date", transfer_date, "--note", "CLI 初始转账", *db_arg,
        )
        transfer_id = int(re.search(r"#(\d+)", created).group(1))
        listing = cli("transfer", "list", "--month", month, *db_arg)
        if "CLI 初始转账" not in listing or "200.00" not in listing:
            raise AssertionError(f"已安装 CLI 未能查看它创建的转账：{listing}")

        def cli_balances(expected_source: int, expected_target: int) -> None:
            accounts = cli("account", "list", *db_arg)
            actual = []
            for account_id, name in ((source_id, "演示零钱"), (target_id, "演示银行卡")):
                match = re.search(rf"#{account_id} {name}｜余额 ([\d,]+)\.(\d{{2}}) 元", accounts)
                if not match:
                    raise AssertionError(f"CLI 未能读取账户 #{account_id} 的余额：{accounts}")
                actual.append(int(match.group(1).replace(",", "")) * 100 + int(match.group(2)))
            if actual != [expected_source, expected_target]:
                raise AssertionError(f"CLI 账户余额错误，应为 {[expected_source, expected_target]} 分，实际为 {actual}")

        cli_balances(80000, 30000)
        pending = cli(
            "transfer", "add", "--from-account", str(source_id), "--to-account", str(target_id),
            "--amount", "10.00", "--date", transfer_date, "--note", "CLI 待修改", *db_arg,
        )
        pending_id = int(re.search(r"#(\d+)", pending).group(1))
        cli("transfer", "edit", str(pending_id), "--amount", "20.00", "--note", "CLI 已修改", *db_arg)
        listing = cli("transfer", "list", "--month", month, *db_arg)
        if "CLI 已修改" not in listing or "20.00" not in listing:
            raise AssertionError(f"已安装 CLI 未能修改并查看转账：{listing}")
        cli_balances(78000, 32000)
        cli("transfer", "delete", str(pending_id), *db_arg)
        listing = cli("transfer", "list", "--month", month, *db_arg)
        if "CLI 已修改" in listing:
            raise AssertionError(f"已安装 CLI 删除后仍显示转账：{listing}")
        cli_balances(80000, 30000)

        process, base = start_server(db)
        try:
            page = request(base, "/transfers")
            script = request(base, "/transfer-static/app.js")
            if "账户与转账" not in page or "transferForm" not in script:
                raise AssertionError("已安装网页入口未提供转账页面或表单脚本")

            def balances(expected_source: int, expected_target: int, expected_total: int) -> None:
                accounts = request(base, "/api/accounts")["accounts"]
                by_id = {item["id"]: item["current_balance_cents"] for item in accounts}
                actual = (by_id[source_id], by_id[target_id], sum(by_id.values()))
                if actual != (expected_source, expected_target, expected_total):
                    raise AssertionError(f"账户余额错误，应为 {(expected_source, expected_target, expected_total)}，实际为 {actual}")

            request(base, "/api/budgets", {"month": month, "category": "餐饮", "amount": 100})

            def spending(expected: float, expected_budget_cents: int) -> None:
                dashboard = request(base, f"/api/dashboard?month={month}")
                summary = dashboard["summary"]
                if summary["income"] != 0.0 or summary["expenses"] != expected:
                    raise AssertionError(f"转账混入月度收支统计：{summary}")
                budgets = request(base, f"/api/budget?month={month}")["budgets"]
                budget = next(item for item in budgets if item["category"] == "餐饮")
                if budget["spent_cents"] != expected_budget_cents:
                    raise AssertionError(f"预算支出错误：{budget}")

            # 主 CLI 记录 200 元转账后，两户合计仍为 1100 元，转账不算收入、支出或预算消费。
            balances(80000, 30000, 110000)
            spending(0.0, 0)
            visible_transfers = request(base, f"/api/transfers?month={month}")["transfers"]
            if not any(item["id"] == transfer_id and item["note"] == "CLI 初始转账" for item in visible_transfers):
                raise AssertionError("网页未能查看 CLI 创建的转账")

            web_created = request(base, "/api/transfers", {
                "from_account_id": source_id, "to_account_id": target_id,
                "amount": "25.00", "date": transfer_date, "note": "网页创建转账",
            })["transfer"]
            web_transfer_id = web_created["id"]
            cli_transfers = cli("transfer", "list", "--month", month, *db_arg)
            if f"#{web_transfer_id}" not in cli_transfers or "网页创建转账" not in cli_transfers or "25.00" not in cli_transfers:
                raise AssertionError(f"CLI 未能查看网页创建的转账：{cli_transfers}")
            balances(77500, 32500, 110000)

            if (
                "function accountUrl(id) { return '/transfers?account_id=' + encodeURIComponent(id); }" not in script
                or "accountUrl(t.from_account_id)" not in script
                or "accountUrl(t.to_account_id)" not in script
            ):
                raise AssertionError("转账详情未提供跳回转出和转入账户的入口")
            for account_id in (source_id, target_id):
                account_transfers = request(
                    base, f"/api/transfers?month={month}&account_id={account_id}"
                )["transfers"]
                if not any(item["id"] == transfer_id for item in account_transfers):
                    raise AssertionError(f"账户 {account_id} 的转账筛选未显示相关转账")

            # 网页新建并删除转账后，余额恢复为 CLI 记录转账时的状态。
            request(base, f"/api/transfers/{web_transfer_id}", method="DELETE")
            remaining = request(base, f"/api/transfers?month={month}")["transfers"]
            if [item["id"] for item in remaining] != [transfer_id]:
                raise AssertionError(f"网页删除新建转账后，转账列表错误：{remaining}")
            balances(80000, 30000, 110000)
            spending(0.0, 0)

            request(base, "/api/transactions", {
                "date": transfer_date, "description": "银行卡消费", "amount": "-50.00",
                "category": "餐饮", "account_id": target_id,
            })
            balances(80000, 25000, 105000)
            spending(50.0, 5000)

            updated = request(base, f"/api/transfers/{transfer_id}", {
                "from_account_id": source_id, "to_account_id": target_id,
                "amount": "250.00", "date": transfer_date, "note": "网页修改转账",
            }, method="POST")["transfer"]
            if updated["note"] != "网页修改转账":
                raise AssertionError(f"网页未能修改转账：{updated}")
            balances(75000, 30000, 105000)
            spending(50.0, 5000)

            request(base, f"/api/transfers/{transfer_id}", method="DELETE")
            if request(base, f"/api/transfers?month={month}")["transfers"]:
                raise AssertionError("网页删除转账后，转账记录仍可见")
            balances(100000, 5000, 105000)
            spending(50.0, 5000)
            if "CLI 初始转账" not in listing:
                raise AssertionError("CLI 转账验证意外丢失")
        finally:
            stop_server(process)

    with tempfile.TemporaryDirectory(prefix="pocket-ledger-legacy-smoke-") as folder:
        verify_legacy_database(Path(folder) / "legacy.sqlite3", month)

    print("已安装 CLI、网页账户转账与历史账本兼容冒烟通过")


if __name__ == "__main__":
    main()
