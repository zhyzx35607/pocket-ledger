#!/usr/bin/env python3
"""用 CLI 验证固定收支预览、控制、入账及指定月份补记。"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CLI_OVERRIDE = shlex.split(os.environ.get("POCKET_LEDGER_CLI", ""))
CLI = CLI_OVERRIDE or [sys.executable, "-m", "pocket_ledger"]
DUE_DATE = "2099-02-15"
EXPENSE_TRANSACTION_DATE = "2099-02-16"
INCOME_DUE_DATE = "2099-02-20"
MONTH = DUE_DATE[:7]
BILL_NAME = "房租"
CATEGORY = "住房"
BILL_AMOUNT = "128.50"
INCOME_NAME = "工资"
INCOME_CATEGORY = "工资"
INCOME_AMOUNT = "3200.00"
BUDGET_AMOUNT = "200.00"
BACKFILL_MONTH = "2025-02"
BACKFILL_DUE_DATE = "2025-02-15"
BACKFILL_FIRST_DUE_DATE = "2025-01-15"
BACKFILL_BILL_NAME = "月度储蓄"
BACKFILL_CATEGORY = "储蓄"
BACKFILL_AMOUNT = "75.25"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def contains(output: str, expected: str, context: str) -> None:
    require(expected in output, f"{context}：缺少 {expected!r}\n实际输出：\n{output}")


def run_cli(db_path: Path, *args: str, expected_returncode: int = 0) -> subprocess.CompletedProcess[str]:
    command = [*CLI, *args, "--db", str(db_path)]
    child_env = os.environ.copy()
    if CLI_OVERRIDE:
        child_env.pop("PYTHONPATH", None)
        child_env.pop("PYTHONHOME", None)
        cwd = db_path.parent
    else:
        cwd = ROOT
    print(f"\n$ {shlex.join(command)}", flush=True)
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=45,
        cwd=cwd,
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
    contains(
        month_view,
        f"{INCOME_DUE_DATE}｜{INCOME_NAME}｜{INCOME_CATEGORY}｜每月｜收入 3,200.00 元｜待支付",
        "月度账单预览缺少待支付固定收入账期",
    )
    overview = run_cli(db_path, "overview", "--month", MONTH).stdout
    contains(overview, "预计支出 128.50 元，预计收入 3,200.00 元", "周期预览未汇总固定收支")

    upcoming = run_cli(
        db_path, "upcoming", "--from-date", DUE_DATE, "--days", "1"
    ).stdout
    contains(
        upcoming,
        f"{DUE_DATE}｜{BILL_NAME}｜预计支出 {BILL_AMOUNT} 元｜待支付",
        "即将付款预览缺少待支付账单",
    )
    upcoming_income = run_cli(
        db_path, "upcoming", "--from-date", INCOME_DUE_DATE, "--days", "1"
    ).stdout
    contains(
        upcoming_income,
        f"{INCOME_DUE_DATE}｜{INCOME_NAME}｜预计收入 3,200.00 元｜待支付",
        "即将付款预览缺少待支付固定收入",
    )

    transactions = run_cli(db_path, "transaction", "list").stdout
    require(not any(line.startswith("#") for line in transactions.splitlines()),
            f"只预览时不应新增真实交易：\n{transactions}")

    summary = run_cli(db_path, "transaction", "summary", "--month", MONTH).stdout
    contains(summary, "普通收入 0.00 元", "只预览时不应记录真实收入")
    contains(summary, "总支出 0.00 元", "只预览时月度真实支出应为零")

    budget = run_cli(db_path, "budget", "--month", MONTH).stdout
    contains(
        budget,
        f"{CATEGORY}｜预算 {BUDGET_AMOUNT} 元｜已用 0.00 元｜剩余 {BUDGET_AMOUNT} 元",
        "只预览时账单不应占用分类预算",
    )


def check_pause_resume(db_path: Path, income_bill_id: str) -> None:
    run_cli(db_path, "bill", "pause", income_bill_id)
    listing = run_cli(db_path, "bill", "list").stdout
    contains(listing, f"#{income_bill_id} {INCOME_NAME}｜收入 3,200.00 元｜每月｜下次 {INCOME_DUE_DATE}｜已暂停",
             "暂停状态未持久化到固定账单列表")

    month_view = run_cli(db_path, "bill", "month", "--month", MONTH).stdout
    require(INCOME_NAME not in month_view, f"暂停的固定收入不应出现在账期预览：\n{month_view}")
    contains(month_view, "待支付预计支出 128.50 元", "暂停收入不应影响固定支出预览")
    upcoming = run_cli(
        db_path, "upcoming", "--from-date", INCOME_DUE_DATE, "--days", "1"
    ).stdout
    require(INCOME_NAME not in upcoming, f"暂停的固定收入不应出现在即将付款列表：\n{upcoming}")

    overview = run_cli(db_path, "overview", "--month", MONTH).stdout
    contains(overview, "预计支出 128.50 元，预计收入 0.00 元", "暂停后周期预览仍计入固定收入")
    paused_generation = run_cli(
        db_path, "bill", "generate", income_bill_id, expected_returncode=2
    )
    contains(paused_generation.stderr, "固定账单已暂停，无法生成交易", "暂停账单不应允许生成真实交易")
    transactions = run_cli(db_path, "transaction", "list").stdout
    require(not any(line.startswith("#") for line in transactions.splitlines()),
            f"暂停状态下拒绝生成后不应新增真实交易：\n{transactions}")

    run_cli(db_path, "bill", "resume", income_bill_id)
    listing = run_cli(db_path, "bill", "list").stdout
    contains(listing, f"#{income_bill_id} {INCOME_NAME}｜收入 3,200.00 元｜每月｜下次 {INCOME_DUE_DATE}｜进行中",
             "恢复状态未持久化到固定账单列表")
    check_preview(db_path)


def check_paid_state(db_path: Path, expense_transaction_id: str, income_transaction_id: str) -> None:
    listing = run_cli(db_path, "transaction", "list").stdout
    rows = [line for line in listing.splitlines() if line.startswith("#")]
    require(len(rows) == 2, f"固定支出与收入应各新增一笔真实交易：\n{listing}")
    contains(listing, f"#{expense_transaction_id} {EXPENSE_TRANSACTION_DATE}｜{BILL_NAME}｜-{BILL_AMOUNT} 元｜{CATEGORY}",
             "固定支出真实交易的日期、名称、金额或分类错误")
    contains(listing,
             f"#{income_transaction_id} {INCOME_DUE_DATE}｜{INCOME_NAME}｜3,200.00 元｜{INCOME_CATEGORY}",
             "固定收入真实交易的日期、名称、金额或分类错误")

    summary = run_cli(db_path, "transaction", "summary", "--month", MONTH).stdout
    contains(summary, "普通收入 3,200.00 元", "月度真实收入没有反映固定收入")
    contains(summary, f"总支出 {BILL_AMOUNT} 元", "月度真实支出没有反映账单付款")

    month_view = run_cli(db_path, "bill", "month", "--month", MONTH).stdout
    contains(month_view, "待支付预计支出 0.00 元", "已付款账期不应继续计入待支付预计")
    contains(month_view, f"已支付实际支出 {BILL_AMOUNT} 元", "账单月度视图缺少实际付款")
    contains(
        month_view,
        f"{DUE_DATE}｜{BILL_NAME}｜{CATEGORY}｜每月｜支出 {BILL_AMOUNT} 元｜已支付",
        "月度账单视图未显示已支付状态",
    )
    contains(
        month_view,
        f"{INCOME_DUE_DATE}｜{INCOME_NAME}｜{INCOME_CATEGORY}｜每月｜收入 3,200.00 元｜已支付",
        "月度账单视图未显示已确认收入状态",
    )

    history = run_cli(db_path, "bill", "history").stdout
    history_rows = [line for line in history.splitlines() if line.strip()]
    expected_history_rows = {
        f"{EXPENSE_TRANSACTION_DATE}｜{BILL_NAME}｜已支付 {BILL_AMOUNT} 元｜真实交易 #{expense_transaction_id}",
        f"{INCOME_DUE_DATE}｜{INCOME_NAME}｜已支付 3,200.00 元｜真实交易 #{income_transaction_id}",
    }
    require(
        len(history_rows) == len(expected_history_rows) and set(history_rows) == expected_history_rows,
        f"账单历史应持久化对应真实收支：\n{history}",
    )

    budget = run_cli(db_path, "budget", "--month", MONTH).stdout
    contains(
        budget,
        f"{CATEGORY}｜预算 {BUDGET_AMOUNT} 元｜已用 {BILL_AMOUNT} 元｜剩余 71.50 元",
        "真实支出未正确计入分类预算",
    )


def check_duplicate_rejected(db_path: Path, expense_bill_id: str, expense_transaction_id: str) -> None:
    run_cli(db_path, "bill", "edit", expense_bill_id, "--next-due", DUE_DATE)
    duplicate = run_cli(db_path, "bill", "generate", expense_bill_id, expected_returncode=2)
    contains(
        duplicate.stderr,
        "这期账单已经生成或关联了实际交易",
        "重复确认同一账期应被拒绝",
    )
    listing = run_cli(db_path, "transaction", "list").stdout
    rows = [line for line in listing.splitlines() if line.startswith("#")]
    require(len(rows) == 2, f"重复确认后不应新增真实交易：\n{listing}")
    contains(listing, f"#{expense_transaction_id} {EXPENSE_TRANSACTION_DATE}｜{BILL_NAME}｜-{BILL_AMOUNT} 元｜{CATEGORY}",
             "重复确认不应改变原真实支出")
    summary = run_cli(db_path, "transaction", "summary", "--month", MONTH).stdout
    contains(summary, "普通收入 3,200.00 元", "重复确认后真实收入应保持唯一")
    contains(summary, f"总支出 {BILL_AMOUNT} 元", "重复确认不应重复计入月度支出")
    budget = run_cli(db_path, "budget", "--month", MONTH).stdout
    contains(budget, f"{CATEGORY}｜预算 {BUDGET_AMOUNT} 元｜已用 {BILL_AMOUNT} 元｜剩余 71.50 元",
             "重复确认不应重复占用分类预算")


def check_delete_bill(db_path: Path, bill_id: str, transaction_id: str) -> None:
    run_cli(db_path, "bill", "delete", bill_id)
    listing = run_cli(db_path, "bill", "list").stdout
    require(
        f"#{bill_id} {BILL_NAME}" not in listing,
        f"删除后固定账单仍出现在列表中：\n{listing}",
    )

    transactions = run_cli(db_path, "transaction", "list").stdout
    contains(
        transactions,
        f"#{transaction_id} {EXPENSE_TRANSACTION_DATE}｜{BILL_NAME}｜-{BILL_AMOUNT} 元｜{CATEGORY}",
        "删除固定账单不应删除已经生成的真实交易",
    )


def check_month_backfill(db_path: Path) -> None:
    created = run_cli(
        db_path,
        "bill", "add",
        "--name", BACKFILL_BILL_NAME,
        "--amount", BACKFILL_AMOUNT,
        "--cadence", "monthly",
        "--next-due", BACKFILL_FIRST_DUE_DATE,
        "--category", BACKFILL_CATEGORY,
    ).stdout
    contains(created, f"已创建固定支出 #1：{BACKFILL_BILL_NAME}", "应创建用于月份补记的固定计划")

    legacy_preview = run_cli(db_path, "bill", "backfill", "--month", BACKFILL_MONTH).stdout
    contains(
        legacy_preview,
        f"{BACKFILL_DUE_DATE}｜{BACKFILL_BILL_NAME}｜{BACKFILL_CATEGORY}｜支出 {BACKFILL_AMOUNT} 元｜待补记",
        "backfill 兼容命令应继续预览待补账期",
    )

    preview = run_cli(db_path, "bill", "generate-month", "--month", BACKFILL_MONTH).stdout
    contains(
        preview,
        f"{BACKFILL_DUE_DATE}｜{BACKFILL_BILL_NAME}｜{BACKFILL_CATEGORY}｜支出 {BACKFILL_AMOUNT} 元｜待生成",
        "按月生成预览应列出指定月份的待生成账期",
    )
    contains(preview, f"待生成合计 {BACKFILL_AMOUNT} 元", "按月生成预览应汇总待生成金额")
    transactions = run_cli(db_path, "transaction", "list").stdout
    require(not any(line.startswith("#") for line in transactions.splitlines()),
            f"仅预览指定月份时不应新增真实交易：\n{transactions}")

    confirmed = run_cli(
        db_path, "bill", "generate-month", "--month", BACKFILL_MONTH, "--confirm"
    ).stdout
    contains(confirmed, "已按月生成 1 笔真实交易", "确认应为指定月份创建真实交易")
    contains(
        confirmed,
        f"已生成真实交易 #1｜{BACKFILL_DUE_DATE}｜{BACKFILL_BILL_NAME}",
        "确认结果应显示新建交易",
    )

    summary = run_cli(
        db_path, "transaction", "summary", "--month", BACKFILL_MONTH
    ).stdout
    contains(summary, "普通收入 0.00 元", "月份补记不应增加普通收入")
    contains(summary, f"总支出 {BACKFILL_AMOUNT} 元", "月份补记未计入真实月度支出")
    contains(summary, f"实际支出 {BACKFILL_AMOUNT} 元", "月份补记未计入月度实际消费")

    repeated = run_cli(
        db_path, "bill", "generate-month", "--month", BACKFILL_MONTH, "--confirm"
    ).stdout
    contains(repeated, "已按月生成 0 笔真实交易", "重复确认同一月份不应重复记账")
    contains(repeated, "重复跳过", "重复确认应识别并跳过已生成账期")

    repeated_summary = run_cli(
        db_path, "transaction", "summary", "--month", BACKFILL_MONTH
    ).stdout
    contains(
        repeated_summary,
        f"总支出 {BACKFILL_AMOUNT} 元",
        "重复确认后月度真实支出应保持唯一",
    )
    contains(
        repeated_summary,
        f"实际支出 {BACKFILL_AMOUNT} 元",
        "重复确认后月度实际消费应保持唯一",
    )

    transactions = run_cli(db_path, "transaction", "list").stdout
    expected_transaction = (
        f"#1 {BACKFILL_DUE_DATE}｜{BACKFILL_BILL_NAME}｜-{BACKFILL_AMOUNT} 元｜"
        f"{BACKFILL_CATEGORY}｜未归属"
    )
    require(
        transactions.splitlines() == [expected_transaction],
        f"真实交易查询结果不符：\n{transactions}",
    )


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="pocket-ledger-recurring-transactions-") as directory:
        db_path = Path(directory) / "ledger.sqlite3"
        backfill_db_path = Path(directory) / "backfill.sqlite3"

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

        income_created = run_cli(
            db_path,
            "bill", "add",
            "--name", INCOME_NAME,
            "--amount", INCOME_AMOUNT,
            "--kind", "income",
            "--cadence", "monthly",
            "--next-due", INCOME_DUE_DATE,
            "--category", INCOME_CATEGORY,
        ).stdout
        income_bill_match = re.search(r"已创建固定收入 #(\d+)", income_created)
        require(income_bill_match is not None, f"无法读取固定收入编号：\n{income_created}")
        income_bill_id = income_bill_match.group(1)

        listing = run_cli(db_path, "bill", "list").stdout
        contains(listing, f"#{bill_id} {BILL_NAME}｜支出 {BILL_AMOUNT} 元｜每月｜下次 {DUE_DATE}｜进行中",
                 "固定支出设置未持久化或无法查看")
        contains(listing, f"#{income_bill_id} {INCOME_NAME}｜收入 3,200.00 元｜每月｜下次 {INCOME_DUE_DATE}｜进行中",
                 "固定收入设置未持久化或无法查看")

        run_cli(
            db_path,
            "budget", "set",
            "--month", MONTH,
            "--category", CATEGORY,
            "--amount", BUDGET_AMOUNT,
        )
        check_preview(db_path)
        check_pause_resume(db_path, income_bill_id)

        generated = run_cli(
            db_path, "bill", "generate", bill_id, "--date", EXPENSE_TRANSACTION_DATE
        ).stdout
        expense_transaction_match = re.search(r"已生成账单 #\d+ 的真实交易 #(\d+)", generated)
        require(expense_transaction_match is not None, f"无法读取生成的真实支出编号：\n{generated}")
        expense_transaction_id = expense_transaction_match.group(1)
        income_generated = run_cli(db_path, "bill", "generate", income_bill_id).stdout
        income_transaction_match = re.search(r"已生成账单 #\d+ 的真实交易 #(\d+)", income_generated)
        require(income_transaction_match is not None, f"无法读取生成的真实收入编号：\n{income_generated}")
        income_transaction_id = income_transaction_match.group(1)

        check_paid_state(db_path, expense_transaction_id, income_transaction_id)
        check_duplicate_rejected(db_path, bill_id, expense_transaction_id)
        check_delete_bill(db_path, bill_id, expense_transaction_id)
        check_month_backfill(backfill_db_path)

    print(
        "固定收支交易冒烟通过：模板创建/查看/删除、指定日期确认入账、预算、"
        "持久化、重复防护，以及指定月份补记预览/确认和真实交易查询均正常。"
    )


if __name__ == "__main__":
    main()
