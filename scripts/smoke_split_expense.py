#!/usr/bin/env python3
"""通过正式 CLI 验证支出拆分的预览、金额校验和报表结果。"""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CLI_EXECUTABLE = os.environ.get("POCKET_LEDGER_CLI") or shutil.which("pocket-ledger")
USE_MODULE_CLI = CLI_EXECUTABLE is None
CLI_COMMAND = (
    [sys.executable, "-m", "pocket_ledger"]
    if USE_MODULE_CLI
    else [CLI_EXECUTABLE]
)

AMOUNT = "128.60"
ORIGINAL_CATEGORY = "超市购物"
ACCOUNT_NAME = "拆分支出验收账户"
FOOD_BUDGET = "100.00"
HOUSEHOLD_BUDGET = "60.00"
SPLITS = (
    "食品=80.00:食品采购",
    "日用品=48.60:日用品采购",
)
EDITED_SPLITS = (
    "食品=70.00:调整食品采购",
    "日用品=58.60:调整日用品采购",
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def contains(output: str, expected: str, context: str) -> None:
    require(expected in output, f"{context}：缺少 {expected!r}\n实际输出：\n{output}")


def run_cli(
    db_path: Path,
    *args: str,
    stdin: str | None = None,
    expected_returncode: int = 0,
) -> subprocess.CompletedProcess[str]:
    command = [*CLI_COMMAND, *args, "--db", str(db_path)]
    child_env = os.environ.copy()
    if USE_MODULE_CLI:
        current_pythonpath = child_env.get("PYTHONPATH")
        child_env["PYTHONPATH"] = os.pathsep.join(
            part for part in (str(PROJECT_ROOT), current_pythonpath) if part
        )
    else:
        child_env.pop("PYTHONPATH", None)

    print(f"\n$ {shlex.join(command)}", flush=True)
    if stdin is not None:
        print("stdin:")
        print(stdin, end="" if stdin.endswith("\n") else "\n")

    result = subprocess.run(
        command,
        input=stdin,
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
    print(f"exit code: {result.returncode}")

    require(
        result.returncode == expected_returncode,
        f"CLI 命令退出码应为 {expected_returncode}，实际为 {result.returncode}："
        f"{shlex.join(command)}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}",
    )
    return result


def check_transaction_and_account(
    db_path: Path,
    transaction_id: int,
    account_id: int,
    day: str,
) -> None:
    transactions = run_cli(db_path, "transaction", "list").stdout
    rows = [line for line in transactions.splitlines() if line.startswith("#")]
    require(len(rows) == 1, f"拆分不应新增交易记录：\n{transactions}")
    expected_transaction = (
        f"#{transaction_id} {day}｜超市购物｜-128.60 元｜"
        f"{ORIGINAL_CATEGORY}｜{ACCOUNT_NAME}"
    )
    require(
        rows[0] == expected_transaction,
        f"原交易的身份、金额、分类或账户发生变化：\n{rows[0]}",
    )

    accounts = run_cli(db_path, "account", "list").stdout
    account_rows = [line for line in accounts.splitlines() if line.startswith("#")]
    require(len(account_rows) == 1, f"预期只有一个验收账户：\n{accounts}")
    expected_account = f"#{account_id} {ACCOUNT_NAME}｜余额 371.40 元"
    require(account_rows[0] == expected_account, f"账户余额发生变化：\n{account_rows[0]}")


def check_unsplit_state(
    db_path: Path,
    transaction_id: int,
    account_id: int,
    day: str,
    month: str,
) -> None:
    detail = run_cli(db_path, "splits", str(transaction_id)).stdout
    contains(detail, "尚未拆分", "预览取消或金额不符后交易应保持未拆分")
    contains(detail, f"原分类 {ORIGINAL_CATEGORY}", "原交易分类没有保留")

    summary = run_cli(db_path, "transaction", "summary", "--month", month).stdout
    contains(summary, "总支出 128.60 元", "未拆分交易的月支出金额错误")
    contains(
        summary,
        f"{ORIGINAL_CATEGORY}｜收入 0.00 元｜支出 128.60 元｜已退款 0.00 元｜待退款 0.00 元｜实际支出 128.60 元",
        "未拆分时原分类支出金额错误",
    )
    check_budget_state(db_path, month, "0.00", "0.00")
    check_cashflow_state(db_path, month)
    check_transaction_and_account(db_path, transaction_id, account_id, day)


def check_split_state(
    db_path: Path,
    transaction_id: int,
    account_id: int,
    day: str,
    month: str,
    splits: tuple[tuple[str, str, str], ...],
) -> None:
    detail = run_cli(db_path, "splits", str(transaction_id)).stdout
    for category, amount, note in splits:
        contains(
            detail,
            f"{category}  ¥{amount}  （{note}）",
            f"拆分明细中的{category}金额或备注错误",
        )
    contains(detail, "合计：¥128.60", "拆分明细合计应等于原支出")

    summary = run_cli(db_path, "transaction", "summary", "--month", month).stdout
    contains(summary, "总支出 128.60 元", "拆分不应重复计入月度总支出")
    for category, amount, _note in splits:
        contains(
            summary,
            f"{category}｜收入 0.00 元｜支出 {amount} 元｜已退款 0.00 元｜待退款 0.00 元｜实际支出 {amount} 元",
            f"{category}月度支出金额错误",
        )
    require(
        f"{ORIGINAL_CATEGORY}｜收入" not in summary,
        f"拆分后原分类不应继续承担分类支出：\n{summary}",
    )
    check_budget_state(
        db_path,
        month,
        splits[0][1],
        splits[1][1],
    )
    check_cashflow_state(db_path, month)
    check_transaction_and_account(db_path, transaction_id, account_id, day)


def check_budget_state(
    db_path: Path,
    month: str,
    food_spent: str,
    household_spent: str,
) -> None:
    food_remaining = f"{Decimal(FOOD_BUDGET) - Decimal(food_spent):.2f}"
    household_remaining = f"{Decimal(HOUSEHOLD_BUDGET) - Decimal(household_spent):.2f}"
    expected_progress = (
        f"食品｜预算 {FOOD_BUDGET} 元｜已用 {food_spent} 元｜剩余 {food_remaining} 元",
        f"日用品｜预算 {HOUSEHOLD_BUDGET} 元｜已用 {household_spent} 元｜剩余 {household_remaining} 元",
    )
    summary = run_cli(db_path, "transaction", "summary", "--month", month).stdout
    for expected in expected_progress:
        contains(summary, expected, "月度摘要中的预算进度错误")

    budgets = run_cli(db_path, "budget", "list", "--month", month).stdout
    for expected in expected_progress:
        contains(budgets, expected, "预算列表中的预算进度错误")


def check_cashflow_state(db_path: Path, month: str) -> None:
    cashflow = run_cli(
        db_path,
        "transaction",
        "cashflow",
        "--month",
        month,
        "--months",
        "1",
    ).stdout
    expected_lines = (
        f"月度现金流汇总｜{month} 至 {month}",
        f"{month}｜普通收入 0.00 元｜到账退款 0.00 元｜总支出 128.60 元｜净现金流 -128.60 元",
        "合计（1 个月）｜普通收入 0.00 元｜到账退款 0.00 元｜总支出 128.60 元｜净现金流 -128.60 元",
        "口径：普通收入与支出按交易发生日期统计；退款按实际到账日期计入。",
    )
    require(
        cashflow.strip().splitlines() == list(expected_lines),
        f"拆分不应改变原交易现金流：\n{cashflow}",
    )


def main() -> None:
    day = date.today().isoformat()
    month = day[:7]
    with tempfile.TemporaryDirectory(prefix="pocket-ledger-split-expense-") as folder:
        db_path = Path(folder) / "ledger.sqlite3"

        account_output = run_cli(
            db_path,
            "account",
            "add",
            "--name",
            ACCOUNT_NAME,
            "--opening-balance",
            "500.00",
        ).stdout
        account_match = re.search(r"已创建账户 #(\d+)", account_output)
        require(account_match is not None, f"无法读取账户编号：\n{account_output}")
        account_id = int(account_match.group(1))

        transaction_output = run_cli(
            db_path,
            "transaction",
            "add",
            "--date",
            day,
            "--description",
            "超市购物",
            "--amount",
            f"-{AMOUNT}",
            "--category",
            ORIGINAL_CATEGORY,
            "--account",
            str(account_id),
        ).stdout
        transaction_match = re.search(r"已记录真实交易 #(\d+)", transaction_output)
        require(transaction_match is not None, f"无法读取交易编号：\n{transaction_output}")
        transaction_id = int(transaction_match.group(1))

        for category, amount in (
            ("食品", FOOD_BUDGET),
            ("日用品", HOUSEHOLD_BUDGET),
        ):
            run_cli(
                db_path,
                "budget",
                "set",
                "--month",
                month,
                "--category",
                category,
                "--amount",
                amount,
            )

        check_unsplit_state(db_path, transaction_id, account_id, day, month)

        missing_items = run_cli(
            db_path,
            "split-set",
            str(transaction_id),
            expected_returncode=2,
        )
        contains(
            missing_items.stderr,
            "非交互模式须使用 --item 提供拆分明细",
            "非交互模式缺少 --item 时应返回错误",
        )
        require("拆分预览" not in missing_items.stdout, "缺少拆分项时不应显示预览")
        check_unsplit_state(db_path, transaction_id, account_id, day, month)

        preview = run_cli(
            db_path,
            "split-set",
            str(transaction_id),
            "--item",
            SPLITS[0],
            "--item",
            SPLITS[1],
        ).stdout
        contains(preview, "拆分预览：", "保存前未显示拆分预览")
        contains(preview, "原金额：¥128.60", "预览中的原交易金额错误")
        contains(preview, "食品  ¥80.00（食品采购）", "预览中的食品拆分项错误")
        contains(preview, "日用品  ¥48.60（日用品采购）", "预览中的日用品拆分项错误")
        contains(preview, "合计：¥128.60 / 原支出：¥128.60", "预览中的拆分合计错误")
        contains(
            preview,
            "非交互预览未指定 --yes，账本未修改",
            "未指定 --yes 时应仅预览且不修改账本",
        )
        check_unsplit_state(db_path, transaction_id, account_id, day, month)

        mismatch = run_cli(
            db_path,
            "split-set",
            str(transaction_id),
            "--item",
            SPLITS[0],
            "--item",
            "日用品=48.59:日用品采购",
            "--yes",
            expected_returncode=2,
        )
        contains(
            mismatch.stdout + mismatch.stderr,
            "差额（合计－原支出）：-¥0.01",
            "金额合计不符时应显示实际差额",
        )
        contains(
            mismatch.stdout + mismatch.stderr,
            "未写入账本",
            "金额合计不符时应拒绝保存",
        )
        check_unsplit_state(db_path, transaction_id, account_id, day, month)

        saved = run_cli(
            db_path,
            "split-set",
            str(transaction_id),
            "--item",
            SPLITS[0],
            "--item",
            SPLITS[1],
            "--yes",
        ).stdout
        contains(saved, "拆分预览：", "保存前未显示拆分预览")
        contains(saved, "拆分已保存", "金额匹配的拆分没有保存")
        require(
            "确认保存这份拆分？" not in saved,
            f"--yes 保存不应再次请求交互确认：\n{saved}",
        )
        check_split_state(
            db_path,
            transaction_id,
            account_id,
            day,
            month,
            (("食品", "80.00", "食品采购"), ("日用品", "48.60", "日用品采购")),
        )

        edited = run_cli(
            db_path,
            "split-set",
            str(transaction_id),
            "--item",
            EDITED_SPLITS[0],
            "--item",
            EDITED_SPLITS[1],
            "--yes",
        ).stdout
        contains(edited, "食品  ¥70.00（调整食品采购）", "修改预览中的食品拆分项错误")
        contains(edited, "日用品  ¥58.60（调整日用品采购）", "修改预览中的日用品拆分项错误")
        contains(edited, "拆分已保存", "修改拆分没有保存")
        require(
            "确认保存这份拆分？" not in edited,
            f"--yes 修改拆分不应再次请求交互确认：\n{edited}",
        )
        check_split_state(
            db_path,
            transaction_id,
            account_id,
            day,
            month,
            (("食品", "70.00", "调整食品采购"), ("日用品", "58.60", "调整日用品采购")),
        )

        undone = run_cli(db_path, "split-undo", str(transaction_id)).stdout
        contains(undone, "已撤销拆分，报表恢复为原始分类", "撤销拆分没有恢复原分类")
        check_unsplit_state(db_path, transaction_id, account_id, day, month)

    print("CLI 支出拆分冒烟通过：缺少参数、只读预览和金额不符均未写入；显式确认后可拆分、修改、撤销并正确更新分类、预算、现金流和余额。")


if __name__ == "__main__":
    main()
