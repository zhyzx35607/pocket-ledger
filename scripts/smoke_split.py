#!/usr/bin/env python3
"""用真实 CLI 和 web.py 路由验证账单交易拆分。"""

from __future__ import annotations

import csv
import io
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
SPLITS = [
    ("食品", "100.20", "蔬菜水果与牛奶"),
    ("日用品", "48.30", "清洁用品"),
    ("个护用品", "20.00", "洗护用品"),
]
EXPECTED = {"食品": 10020, "日用品": 4830, "个护用品": 2000}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def cli(*args: str) -> str:
    result = subprocess.run(
        [sys.executable, "-m", "pocket_ledger", *args], cwd=ROOT,
        check=True, capture_output=True, text=True,
    )
    return result.stdout


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def get_json(base: str, path: str) -> dict:
    with urlopen(base + path, timeout=4) as response:
        return json.load(response)


def send_json(base: str, path: str, payload: dict | None = None,
              method: str = "POST") -> dict:
    body = None if payload is None else json.dumps(payload).encode()
    request = Request(base + path, data=body, method=method,
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=4) as response:
        return json.load(response)


def start_app(db_path: Path) -> tuple[subprocess.Popen, str]:
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        [sys.executable, "-m", "pocket_ledger", "serve", "--host", "127.0.0.1",
         "--port", str(port), "--db", str(db_path)], cwd=ROOT,
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if process.poll() is not None:
            detail = process.stderr.read() if process.stderr else ""
            raise AssertionError(f"网页应用未能启动：{detail}")
        try:
            with urlopen(base + "/", timeout=1):
                return process, base
        except (URLError, TimeoutError):
            time.sleep(0.1)
    stop_app(process)
    raise AssertionError("等待网页应用启动超时")


def stop_app(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3)


def assert_split_report(base: str) -> None:
    report = get_json(base, f"/api/report?month={MONTH}")
    require(report["monthly_total_cents"] == 16850, "拆分前后月度支出应保持 168.50 元")
    require(report["category_totals"] == EXPECTED, "三个分类的拆分金额不正确")
    budget_rows = get_json(base, f"/api/budget?month={MONTH}")["budgets"]
    budgets = {row["category"]: row for row in budget_rows}
    require({category: budgets[category]["budget_cents"] for category in EXPECTED} ==
            {"食品": 12000, "日用品": 5000, "个护用品": 2500}, "预算金额不正确")
    require({category: budgets[category]["spent_cents"] for category in EXPECTED} == EXPECTED,
            "预算支出未按拆分明细刷新")


def cli_items_args(transaction_id: int) -> list[str]:
    args = ["split-set", str(transaction_id)]
    for category, amount, note in SPLITS:
        args.extend(("--item", f"{category}={amount}:{note}"))
    args.append("--yes")
    return args


def main() -> None:
    with tempfile.TemporaryDirectory(prefix=".smoke-split-", dir=ROOT) as temp:
        temp_path = Path(temp)
        db_path = temp_path / "ledger.sqlite3"
        cli("import", "examples/market-receipt.csv", "--yes", "--db", str(db_path))
        for category, amount in (("食品", "120"), ("日用品", "50"), ("个护用品", "25")):
            cli("budget", "set", "--month", MONTH, "--category", category,
                "--amount", amount, "--db", str(db_path))

        # 示例库只有一笔新交易，因此编号为 1；检查真实导入来源信息后再拆分。
        transaction_id = 1
        app, base = start_app(db_path)
        try:
            detail = get_json(base, f"/api/transactions/{transaction_id}")
            tx = detail["transaction"]
            require(tx["merchant"] == "邻里优选超市", "原商户信息未保留")
            require(tx["date"] == "2026-12-12", "原交易日期未保留")
            source_name = tx.get("source_name", tx.get("source", ""))
            require(Path(source_name).name == "market-receipt.csv", "导入来源名称未保留")
            require(detail["remaining_cents"] == 16850, "初始剩余金额提示不正确")
            before = get_json(base, f"/api/report?month={MONTH}")
            require(before["monthly_total_cents"] == 16850, "导入后的月度支出应为 168.50 元")

            send_json(base, f"/api/transactions/{transaction_id}/splits", {
                "splits": [
                    {"category": category, "amount": amount, "note": note}
                    for category, amount, note in SPLITS
                ],
            })
            split_detail = get_json(base, f"/api/transactions/{transaction_id}")
            require(split_detail["remaining_cents"] == 0, "保存后剩余金额应为零")
            assert_split_report(base)

            page = urlopen(base + f"/transactions/{transaction_id}", timeout=4).read().decode()
            require("邻里优选超市" in page and "2026-12-12" in page and
                    "market-receipt.csv" in page, "交易详情页未显示原始商户、日期和来源")

            # 检查网页下载入口的 CSV 也带原交易关联编号。
            with urlopen(base + f"/export-splits.csv?month={MONTH}", timeout=4) as response:
                browser_csv = list(csv.DictReader(io.StringIO(response.read().decode("utf-8-sig"))))
            require(len(browser_csv) == 3 and
                    {row["transaction_id"] for row in browser_csv} == {str(transaction_id)},
                    "网页 CSV 导出缺少拆分明细或原交易编号")

            # 真实 CLI 查看和导出同一数据库中的明细。
            split_output = cli("splits", str(transaction_id), "--db", str(db_path))
            require(all(category in split_output for category in EXPECTED), "CLI 未显示三个拆分分类")
            cli_export = temp_path / "cli-splits.csv"
            cli("export-splits", str(cli_export), "--month", MONTH, "--db", str(db_path))
            with cli_export.open(encoding="utf-8-sig", newline="") as handle:
                cli_rows = list(csv.DictReader(handle))
            require(len(cli_rows) == 3 and
                    {row["transaction_id"] for row in cli_rows} == {str(transaction_id)},
                    "CLI CSV 导出缺少原交易编号")
        finally:
            stop_app(app)

        # 与 README 完全相同的 serve 命令重启同一账本，再撤销并核对报表恢复。
        app, base = start_app(db_path)
        try:
            persisted = get_json(base, f"/api/transactions/{transaction_id}")
            require(len(persisted["splits"]) == 3, "重启后拆分没有持久化")
            send_json(base, f"/api/transactions/{transaction_id}/splits", method="DELETE")
            restored = get_json(base, f"/api/report?month={MONTH}")
            require(restored["monthly_total_cents"] == 16850 and
                    restored["category_totals"] == {"未分类": 16850},
                    "网页撤销后报表没有恢复原分类")
            cli(*cli_items_args(transaction_id), "--db", str(db_path))
            cli("splits", str(transaction_id), "--db", str(db_path))
            cli("split-undo", str(transaction_id), "--db", str(db_path))
            final = get_json(base, f"/api/report?month={MONTH}")
            require(final["category_totals"] == {"未分类": 16850}, "CLI 撤销后报表没有恢复")
        finally:
            stop_app(app)

    print("通过：CSV 导入、网页拆分、预算刷新、双入口导出、重启持久化、撤销及 CLI 均正常。")


if __name__ == "__main__":
    main()
