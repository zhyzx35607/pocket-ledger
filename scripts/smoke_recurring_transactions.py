#!/usr/bin/env python3
"""用已安装的 pocket-ledger CLI 验证固定账单生成真实交易及预算进度。"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path


CLI = shlex.split(os.environ.get("POCKET_LEDGER_CLI", "")) or (
    [shutil.which("pocket-ledger")] if shutil.which("pocket-ledger") else []
)
DUE_DATE = "2099-02-15"
MONTH = DUE_DATE[:7]
BILL_NAME = "房租"
CATEGORY = "住房"
BILL_AMOUNT = "128.50"
BUDGET_AMOUNT = "200.00"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def contains(output: str, expected: str, context: str) -> None:
    require(expected in output, f"{context}：缺少 {expected!r}\n实际输出：\n{output}")


def run_cli(db_path: Path, *args: str, expected_returncode: int = 0) -> subprocess.CompletedProcess[str]:
    command = [*CLI, *args, "--db", str(db_path)]
    child_env = os.environ.copy()
    child_env.pop("PYTHONPATH", None)
    child_env.pop("PYTHONHOME", None)
    print(f"\n$ {shlex.join(command)}", flush=True)
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=45,
        cwd=db_path.parent,
        env=child_env,
    )
    print("stdout:")
    print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
    if not result.stdout:
        print("(empty)")
    print("stderr:")
    print(result.stderr, end="" if result.stderr.endswith("\n") else "\n")
    if not result.stderr:
        print("(empty)")
    require(
        result.returncode == expected_returncode,
        f"CLI 命令退出码为 {result.returncode}，预期 {expected_returncode}："
        f"{shlex.join(command)}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}",
    )
    return result


def check_preview(db_path: Path) -> None:
    month_view = run_cli(db_path, "bill", "month", "--month", MONTH).stdout
    contains(month_view, "待支付预计支出 128.50 元", "待支付账单应计入预计支出")
    contains(
        month_view,
        f"{DUE_DATE}｜{BILL_NAME}｜{CATEGORY}｜每月｜支出 {BILL_AMOUNT} 元｜待支付",
        "月度账单预览缺少待支付账期",
    )

    upcoming = run_cli(
        db_path, "upcoming", "--from-date", DUE_DATE, "--days", "1"
    ).stdout
    contains(
        upcoming,
        f"{DUE_DATE}｜{BILL_NAME}｜预计支出 {BILL_AMOUNT} 元｜待支付",
        "即将付款预览缺少待支付账单",
    )

    transactions = run_cli(db_path, "transaction", "list").stdout
    require(not any(line.startswith("#") for line in transactions.splitlines()),
            f"只预览时不应新增真实交易：\n{transactions}")

    summary = run_cli(db_path, "transaction", "summary", "--month", MONTH).stdout
    contains(summary, "总支出 0.00 元", "只预览时月度真实支出应为零")

    budget = run_cli(db_path, "budget", "--month", MONTH).stdout
    contains(
        budget,
        f"{CATEGORY}｜预算 {BUDGET_AMOUNT} 元｜已用 0.00 元｜剩余 {BUDGET_AMOUNT} 元",
        "只预览时账单不应占用分类预算",
    )


def check_paid_state(db_path: Path, transaction_id: str) -> None:
    listing = run_cli(db_path, "transaction", "list").stdout
    rows = [line for line in listing.splitlines() if line.startswith("#")]
    require(len(rows) == 1, f"固定账单付款应只新增一笔真实交易：\n{listing}")
    contains(
        rows[0],
        f"#{transaction_id} {DUE_DATE}｜{BILL_NAME}｜-{BILL_AMOUNT} 元｜{CATEGORY}",
        "真实交易的日期、名称、金额或分类错误",
    )

    summary = run_cli(db_path, "transaction", "summary", "--month", MONTH).stdout
    contains(summary, f"总支出 {BILL_AMOUNT} 元", "月度真实支出没有反映账单付款")

    month_view = run_cli(db_path, "bill", "month", "--month", MONTH).stdout
    contains(month_view, "待支付预计支出 0.00 元", "已付款账期不应继续计入待支付预计")
    contains(month_view, f"已支付实际支出 {BILL_AMOUNT} 元", "账单月度视图缺少实际付款")
    contains(
        month_view,
        f"{DUE_DATE}｜{BILL_NAME}｜{CATEGORY}｜每月｜支出 {BILL_AMOUNT} 元｜已支付",
        "月度账单视图未显示已支付状态",
    )

    history = run_cli(db_path, "bill", "history").stdout
    history_rows = [line for line in history.splitlines() if line.strip()]
    require(
        history_rows == [
            f"{DUE_DATE}｜{BILL_NAME}｜已支付 {BILL_AMOUNT} 元｜真实交易 #{transaction_id}"
        ],
        f"账单历史应持久化唯一一笔真实付款：\n{history}",
    )

    budget = run_cli(db_path, "budget", "--month", MONTH).stdout
    contains(
        budget,
        f"{CATEGORY}｜预算 {BUDGET_AMOUNT} 元｜已用 {BILL_AMOUNT} 元｜剩余 71.50 元",
        "真实付款未正确计入分类预算",
    )


def main() -> None:
    if not CLI:
        raise SystemExit(
            "前置条件未满足：找不到已安装的 pocket-ledger CLI。请先安装项目，"
            "并将其加入 PATH，或通过 POCKET_LEDGER_CLI 指定可执行文件。"
        )

    with tempfile.TemporaryDirectory(prefix="pocket-ledger-recurring-transactions-") as directory:
        db_path = Path(directory) / "ledger.sqlite3"

        created = run_cli(
            db_path,
            "bill", "add",
            "--name", BILL_NAME,
            "--amount", BILL_AMOUNT,
            "--cadence", "monthly",
            "--next-due", DUE_DATE,
            "--category", CATEGORY,
        ).stdout
        bill_match = re.search(r"已创建固定支出 #(\d+)", created)
        require(bill_match is not None, f"无法读取固定账单编号：\n{created}")
        bill_id = bill_match.group(1)

        run_cli(
            db_path,
            "budget", "set",
            "--month", MONTH,
            "--category", CATEGORY,
            "--amount", BUDGET_AMOUNT,
        )
        check_preview(db_path)

        generated = run_cli(db_path, "bill", "generate", bill_id).stdout
        transaction_match = re.search(r"已生成账单 #\d+ 的真实交易 #(\d+)", generated)
        require(transaction_match is not None, f"无法读取生成的真实交易编号：\n{generated}")
        transaction_id = transaction_match.group(1)
        check_paid_state(db_path, transaction_id)

        run_cli(db_path, "bill", "edit", bill_id, "--next-due", DUE_DATE)
        duplicate = run_cli(
            db_path,
            "bill", "generate", bill_id,
            expected_returncode=2,
        )
        contains(
            duplicate.stderr,
            "这期账单已经生成或关联了实际交易",
            "重复生成同一账期应被拒绝",
        )
        check_paid_state(db_path, transaction_id)

    print("固定账单交易冒烟通过：账期预览不入账、确认后计入预算、重启后重复生成不重复记账。")


if __name__ == "__main__":
    main()
