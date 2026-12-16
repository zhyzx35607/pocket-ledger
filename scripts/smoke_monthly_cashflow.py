#!/usr/bin/env python3
"""通过临时账本和真实 CLI 验证连续月份现金流、退款及空月汇总。"""

from __future__ import annotations

import os
import json
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CLI = os.environ.get("POCKET_LEDGER_CLI") or ""


def command(*args: str) -> list[str]:
    return [*shlex.split(CLI), *args] if CLI else [sys.executable, "-m", "pocket_ledger", *args]


def run_cli(db_path: Path, *args: str) -> str:
    env = os.environ.copy()
    cwd = ROOT
    if CLI:
        env.pop("PYTHONPATH", None)
        cwd = db_path.parent
    else:
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    result = subprocess.run(
        command(*args, "--db", str(db_path)),
        cwd=cwd,
        env=env,
        check=True,
        text=True,
        capture_output=True,
        timeout=30,
    )
    return result.stdout


def add_transaction(
    db_path: Path, tx_date: str, description: str, amount: str, category: str
) -> str:
    output = run_cli(
        db_path,
        "transaction",
        "add",
        "--date",
        tx_date,
        "--description",
        description,
        "--amount",
        amount,
        "--category",
        category,
    )
    assert "已记录真实交易 #" in output, output
    return output


def run_cli_expect_failure(db_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    cwd = ROOT
    if CLI:
        env.pop("PYTHONPATH", None)
        cwd = db_path.parent
    else:
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    result = subprocess.run(
        command(*args, "--db", str(db_path)),
        cwd=cwd,
        env=env,
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 2, result
    assert "月度现金流汇总" not in result.stdout, result.stdout
    assert "月份范围超出有效日期范围" in result.stderr, result.stderr
    return result


def request(url: str) -> tuple[int, bytes]:
    with urllib.request.urlopen(url, timeout=5) as response:
        return response.status, response.read()


def verify_web(db_path: Path, directory: Path) -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    env = os.environ.copy()
    cwd = ROOT
    if CLI:
        env.pop("PYTHONPATH", None)
        cwd = db_path.parent
    else:
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    log_path = directory / "web.log"
    with log_path.open("wb") as log_file:
        process = subprocess.Popen(
            command(
                "serve", "--db", str(db_path), "--host", "127.0.0.1", "--port", str(port)
            ),
            cwd=cwd,
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 10
        while True:
            if process.poll() is not None:
                raise AssertionError(f"网页服务提前退出：{log_path.read_text(errors='replace')}")
            try:
                home_status, home = request(base_url + "/")
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise AssertionError(f"网页服务启动超时：{log_path.read_text(errors='replace')}")
                time.sleep(0.1)
        assert home_status == 200
        home_text = home.decode("utf-8")
        assert 'id="transactions"' in home_text
        assert 'id="transactionRows"' in home_text
        assert "暂无交易记录" in home_text
        assert "有记录，暂无已到账现金流" in home_text

        dashboard_status, dashboard_body = request(
            base_url + "/api/dashboard?month=2026-10"
        )
        assert dashboard_status == 200
        dashboard = json.loads(dashboard_body)
        trend = {item["month"]: item for item in dashboard["trend"]}
        assert trend["2026-08"]["cashflow"]["refund_cents"] == 2000, trend["2026-08"]
        assert trend["2026-09"]["has_transactions"] is False, trend["2026-09"]
        assert trend["2026-10"]["has_transactions"] is True, trend["2026-10"]
        assert trend["2026-10"]["cashflow"]["net_cents"] == 0, trend["2026-10"]
        print("真实网页 HTTP 冒烟：GET / 与 /api/dashboard 均返回 200；退款月、空月和仅待退款月状态正确。")
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def main() -> None:
    with tempfile.TemporaryDirectory(
        prefix="monthly-cashflow-", dir=os.environ.get("TMPDIR")
    ) as directory:
        db_path = Path(directory) / "ledger.sqlite3"
        add_transaction(db_path, "2026-07-01", "七月工资", "5000.00", "薪资")
        grocery_output = add_transaction(
            db_path, "2026-07-10", "超市采购", "-120.50", "食品"
        )
        add_transaction(db_path, "2026-07-11", "午餐", "-15.25", "餐饮")
        add_transaction(db_path, "2026-08-08", "公交", "-40.00", "交通")

        expense_match = re.search(r"已记录真实交易 #(\d+)", grocery_output)
        assert expense_match, grocery_output
        expense_id = expense_match.group(1)
        refund_output = run_cli(
            db_path,
            "transaction",
            "refund",
            expense_id,
            "--amount",
            "20.00",
            "--date",
            "2026-08-12",
            "--description",
            "超市部分退款",
            "--yes",
        )
        assert "已登记已到账 #" in refund_output, refund_output
        pending_refund_output = run_cli(
            db_path,
            "transaction",
            "refund",
            expense_id,
            "--amount",
            "10.00",
            "--date",
            "2026-08-13",
            "--description",
            "超市待到账退款",
            "--pending",
            "--yes",
        )
        assert "已登记待退款 #" in pending_refund_output, pending_refund_output
        pending_only_refund_output = run_cli(
            db_path,
            "transaction",
            "refund",
            expense_id,
            "--amount",
            "5.00",
            "--date",
            "2026-10-13",
            "--description",
            "十月待到账退款",
            "--pending",
            "--yes",
        )
        assert "已登记待退款 #" in pending_only_refund_output, pending_only_refund_output

        cashflow = run_cli(
            db_path,
            "transaction",
            "cashflow",
            "--month",
            "2026-09",
            "--months",
            "3",
        )
        expected_lines = [
            "月度现金流汇总｜2026-07 至 2026-09",
            "2026-07｜普通收入 5,000.00 元｜到账退款 0.00 元｜总支出 135.75 元｜净现金流 4,864.25 元",
            "2026-08｜普通收入 0.00 元｜到账退款 20.00 元｜总支出 40.00 元｜净现金流 -20.00 元",
            "2026-09｜普通收入 0.00 元｜到账退款 0.00 元｜总支出 0.00 元｜净现金流 0.00 元｜暂无交易记录",
            "合计（3 个月）｜普通收入 5,000.00 元｜到账退款 20.00 元｜总支出 175.75 元｜净现金流 4,844.25 元",
            "口径：普通收入与支出按交易发生日期统计；退款按实际到账日期计入。",
        ]
        assert cashflow.strip().splitlines() == expected_lines, cashflow
        run_cli_expect_failure(db_path, "transaction", "cashflow", "--month", "0999-12")

        pending_only_cashflow = run_cli(
            db_path,
            "transaction",
            "cashflow",
            "--month",
            "2026-10",
        )
        assert pending_only_cashflow.strip().splitlines()[1] == (
            "2026-10｜普通收入 0.00 元｜到账退款 0.00 元｜总支出 0.00 元｜净现金流 0.00 元"
        ), pending_only_cashflow
        assert "暂无交易记录" not in pending_only_cashflow, pending_only_cashflow

        year_end_cashflow = run_cli(
            db_path,
            "transaction",
            "cashflow",
            "--month",
            "2027-01",
            "--months",
            "2",
        )
        expected_year_end_lines = [
            "月度现金流汇总｜2026-12 至 2027-01",
            "2026-12｜普通收入 0.00 元｜到账退款 0.00 元｜总支出 0.00 元｜净现金流 0.00 元｜暂无交易记录",
            "2027-01｜普通收入 0.00 元｜到账退款 0.00 元｜总支出 0.00 元｜净现金流 0.00 元｜暂无交易记录",
        ]
        assert year_end_cashflow.strip().splitlines()[:3] == expected_year_end_lines

        print("现金流实际输出：")
        print(cashflow, end="" if cashflow.endswith("\n") else "\n")
        print("月度现金流冒烟通过：真实 CLI 与临时 SQLite 账本。")
        print("transaction cashflow：到账与待到账退款、空月排除、跨年和日期下界正确。")
        verify_web(db_path, Path(directory))


if __name__ == "__main__":
    main()
