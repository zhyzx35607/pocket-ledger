#!/usr/bin/env python3
"""验证导入退款关联到普通购物支出后可跨进程恢复。"""

from __future__ import annotations

import csv
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
CLI = os.environ.get("POCKET_LEDGER_CLI")
EXPENSE_DATE = "2026-12-02"
REFUND_DATE = "2026-12-03"
DESCRIPTION = "无线鼠标"
REFUND_DESCRIPTION = "无线鼠标退货退款"
CATEGORY = "购物"
EXPENSE_AMOUNT = "68.40"
REFUND_AMOUNT = "18.40"


def command(*args: str) -> list[str]:
    if CLI:
        return [*shlex.split(CLI), *args]
    return [sys.executable, "-m", "pocket_ledger", *args]


def run_cli(log_path: Path, db_path: Path, *args: str) -> str:
    env = os.environ.copy()
    cwd = ROOT
    if CLI:
        env.pop("PYTHONPATH", None)
        cwd = db_path.parent
    else:
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")

    invocation = [*command(*args), "--db", str(db_path)]
    result = subprocess.run(
        invocation,
        cwd=cwd,
        env=env,
        check=False,
        text=True,
        capture_output=True,
        timeout=30,
    )
    with log_path.open("a", encoding="utf-8") as log:
        log.write(f"$ {shlex.join(invocation)}\n")
        log.write(f"cwd: {cwd}\n")
        log.write("[stdout]\n")
        log.write(result.stdout)
        if result.stdout and not result.stdout.endswith("\n"):
            log.write("\n")
        log.write("[stderr]\n")
        log.write(result.stderr)
        if result.stderr and not result.stderr.endswith("\n"):
            log.write("\n")
        log.write(f"[exit code] {result.returncode}\n\n")
        log.flush()

    if result.returncode:
        raise RuntimeError(
            f"CLI 命令退出码为 {result.returncode}；完整日志：{log_path}"
        )
    return result.stdout


def assert_details(
    expense_detail: str,
    refund_detail: str,
    expense_id: str,
    refund_id: str,
) -> None:
    original = (
        f"原消费 #{expense_id}｜{EXPENSE_DATE}｜{DESCRIPTION}｜"
        f"{EXPENSE_AMOUNT} 元｜{CATEGORY}"
    )
    refund = (
        f"到账退款 #{refund_id}｜{REFUND_DATE}｜{REFUND_DESCRIPTION}｜"
        f"{REFUND_AMOUNT} 元"
    )
    balance = (
        f"原金额 {EXPENSE_AMOUNT} 元｜已到账 {REFUND_AMOUNT} 元｜"
        "待退款 0.00 元｜实际支出 50.00 元｜还可登记 50.00 元"
    )
    for detail in (expense_detail, refund_detail):
        assert original in detail, detail
        assert refund in detail, detail
        assert balance in detail, detail


def web_request(log_path: Path, base: str, path: str) -> tuple[int, bytes]:
    request = Request(base + path)
    try:
        with urlopen(request, timeout=5) as response:
            status, body = response.status, response.read()
    except HTTPError as error:
        status, body = error.code, error.read()
    with log_path.open("a", encoding="utf-8") as log:
        log.write(f"GET {path} -> {status}\n{body.decode('utf-8', errors='replace')}\n\n")
    return status, body


def verify_web_after_restart(
    log_path: Path, db_path: Path, expense_id: str, refund_id: str
) -> None:
    for restart_number in (1, 2):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        env = os.environ.copy()
        cwd = ROOT
        if CLI:
            env.pop("PYTHONPATH", None)
            cwd = db_path.parent
        else:
            env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        invocation = command(
            "serve", "--db", str(db_path), "--host", "127.0.0.1", "--port", str(port)
        )
        with log_path.open("a", encoding="utf-8") as log:
            log.write(f"[web server restart {restart_number}] {shlex.join(invocation)}\n")
            log.flush()
            server = subprocess.Popen(
                invocation,
                cwd=cwd,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                text=True,
            )
            try:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    if server.poll() is not None:
                        raise RuntimeError("口袋账本网页服务提前退出")
                    try:
                        status, _ = web_request(log_path, base, "/")
                        if status == 200:
                            break
                    except OSError:
                        time.sleep(0.1)
                else:
                    raise RuntimeError("口袋账本网页服务未能启动")

                status, page = web_request(log_path, base, f"/transactions/{expense_id}")
                page_text = page.decode("utf-8")
                assert status == 200, page_text
                assert REFUND_DESCRIPTION in page_text, page_text
                assert "已到账退款" in page_text and "¥18.40" in page_text, page_text
                assert "实际支出" in page_text and "¥50.00" in page_text, page_text
                assert f'href="/transactions/{refund_id}"' in page_text, page_text

                status, body = web_request(log_path, base, f"/api/transactions/{refund_id}")
                detail = json.loads(body)
                assert status == 200, detail
                assert str(detail["refund_detail"]["linked_expense"]["id"]) == expense_id, detail
            finally:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)


def main() -> None:
    descriptor, log_name = tempfile.mkstemp(
        prefix="pocket-ledger-linked-purchase-refund-", suffix=".log"
    )
    os.close(descriptor)
    log_path = Path(log_name)

    try:
        with tempfile.TemporaryDirectory(
            prefix="pocket-ledger-linked-purchase-refund-"
        ) as directory:
            work_dir = Path(directory)
            db_path = work_dir / "ledger.sqlite3"
            csv_path = work_dir / "refund.csv"

            created = run_cli(
                log_path,
                db_path,
                "transaction", "add",
                "--date", EXPENSE_DATE,
                "--description", DESCRIPTION,
                "--amount", f"-{EXPENSE_AMOUNT}",
                "--category", CATEGORY,
            )
            expense_match = re.search(r"已记录真实交易 #(\d+)", created)
            assert expense_match, created
            expense_id = expense_match.group(1)

            with csv_path.open("w", encoding="utf-8", newline="") as source:
                writer = csv.writer(source)
                writer.writerow(("date", "description", "category", "kind", "amount"))
                writer.writerow(
                    (REFUND_DATE, REFUND_DESCRIPTION, CATEGORY, "refund", REFUND_AMOUNT)
                )

            imported = run_cli(
                log_path, db_path, "import", str(csv_path), "--yes"
            )
            assert "导入完成：新增 1 笔，跳过重复记录 0 笔" in imported, imported

            listing = run_cli(log_path, db_path, "transaction", "list")
            refund_match = re.search(
                rf"(?m)^#(\d+) {REFUND_DATE}｜{re.escape(REFUND_DESCRIPTION)}｜"
                rf"{REFUND_AMOUNT} 元｜{re.escape(CATEGORY)}｜",
                listing,
            )
            assert refund_match, listing
            refund_id = refund_match.group(1)

            linked = run_cli(
                log_path,
                db_path,
                "transaction", "refund-link", refund_id, expense_id,
            )
            assert f"已关联退款 #{refund_id} 与原消费 #{expense_id}" in linked, linked

            expense_detail = run_cli(
                log_path, db_path, "transaction", "detail", expense_id
            )
            refund_detail = run_cli(
                log_path, db_path, "transaction", "detail", refund_id
            )
            assert_details(expense_detail, refund_detail, expense_id, refund_id)
            verify_web_after_restart(log_path, db_path, expense_id, refund_id)
    except Exception:
        print(f"验证失败，完整 CLI 日志保留在：{log_path}", file=sys.stderr)
        raise

    print(f"导入退款关联与网页重启恢复冒烟通过；完整日志：{log_path}")


if __name__ == "__main__":
    main()
