#!/usr/bin/env python3
"""验证模板记账、关联退款、跨月统计和持久化。"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CLI = os.environ.get("POCKET_LEDGER_CLI")
EXPENSE_DATE = "2026-04-15"
SECOND_EXPENSE_DATE = "2026-06-21"
FIRST_REFUND_DATE = "2026-05-02"
SECOND_REFUND_DATE = "2026-05-29"
FULL_REFUND_DATE = "2026-07-03"
EXPENSE_MONTH = EXPENSE_DATE[:7]
SECOND_EXPENSE_MONTH = SECOND_EXPENSE_DATE[:7]
REFUND_MONTH = FIRST_REFUND_DATE[:7]
FULL_REFUND_MONTH = FULL_REFUND_DATE[:7]
TEMPLATE_NAME = "通勤咖啡"
DESCRIPTION = "拿铁"
CATEGORY = "饮品"
REFUND_DESCRIPTIONS = ("咖啡店首次退款", "咖啡店补退差价", "商品全额退款")


def command(*args: str) -> list[str]:
    if CLI:
        return [*shlex.split(CLI), *args]
    return [sys.executable, "-m", "pocket_ledger", *args]


def run_cli(db_path: Path, *args: str) -> str:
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
        check=True,
        text=True,
        capture_output=True,
        timeout=30,
    )
    return result.stdout


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="pocket-ledger-linked-refund-") as directory:
        db_path = Path(directory) / "ledger.sqlite3"

        saved = run_cli(
            db_path,
            "transaction", "template", "save", TEMPLATE_NAME,
            "--description", DESCRIPTION,
            "--amount", "-4.50",
            "--category", CATEGORY,
        )
        template_match = re.search(r"已保存交易模板 #(\d+)", saved)
        assert template_match, saved
        template_id = template_match.group(1)

        cancelled = run_cli(
            db_path,
            "transaction", "template", "use", template_id,
            "--date", EXPENSE_DATE,
        )
        assert "当前为非交互模式，未新增真实交易" in cancelled, cancelled
        assert DESCRIPTION not in run_cli(db_path, "transaction", "list")
        assert "总支出 0.00 元" in run_cli(
            db_path, "transaction", "summary", "--month", EXPENSE_MONTH
        )

        created = run_cli(
            db_path,
            "transaction", "template", "use", template_id,
            "--date", EXPENSE_DATE, "--yes",
        )
        expense_match = re.search(r"已记录真实交易 #(\d+)", created)
        assert expense_match, created
        expense_id = expense_match.group(1)

        first_refund_output = run_cli(
            db_path,
            "transaction", "refund", expense_id,
            "--amount", "1.25",
            "--date", FIRST_REFUND_DATE,
            "--description", REFUND_DESCRIPTIONS[0],
            "--yes",
        )
        first_refund_match = re.search(r"已登记已到账 #(\d+)", first_refund_output)
        assert first_refund_match, first_refund_output
        first_refund_id = first_refund_match.group(1)

        second_refund_output = run_cli(
            db_path,
            "transaction", "refund", expense_id,
            "--amount", "0.75",
            "--date", SECOND_REFUND_DATE,
            "--description", REFUND_DESCRIPTIONS[1],
            "--yes",
        )
        second_refund_match = re.search(r"已登记已到账 #(\d+)", second_refund_output)
        assert second_refund_match, second_refund_output
        second_refund_id = second_refund_match.group(1)

        second_expense_output = run_cli(
            db_path,
            "transaction", "template", "use", template_id,
            "--date", SECOND_EXPENSE_DATE, "--yes",
        )
        second_expense_match = re.search(r"已记录真实交易 #(\d+)", second_expense_output)
        assert second_expense_match, second_expense_output
        second_expense_id = second_expense_match.group(1)

        full_refund_output = run_cli(
            db_path,
            "transaction", "refund", second_expense_id,
            "--amount", "4.50",
            "--date", FULL_REFUND_DATE,
            "--description", REFUND_DESCRIPTIONS[2],
            "--yes",
        )
        full_refund_match = re.search(r"已登记已到账 #(\d+)", full_refund_output)
        assert full_refund_match, full_refund_output
        full_refund_id = full_refund_match.group(1)

        first_expense_detail = run_cli(db_path, "transaction", "detail", expense_id)
        assert f"原消费 #{expense_id}｜{EXPENSE_DATE}｜{DESCRIPTION}｜4.50 元｜{CATEGORY}" in first_expense_detail
        assert f"已到账退款 #{first_refund_id}｜{FIRST_REFUND_DATE}｜{REFUND_DESCRIPTIONS[0]}｜1.25 元" in first_expense_detail
        assert f"已到账退款 #{second_refund_id}｜{SECOND_REFUND_DATE}｜{REFUND_DESCRIPTIONS[1]}｜0.75 元" in first_expense_detail
        assert "原金额 4.50 元｜已到账 2.00 元｜待退款 0.00 元｜实际支出 2.50 元｜还可登记 2.50 元" in first_expense_detail

        second_expense_detail = run_cli(db_path, "transaction", "detail", full_refund_id)
        assert f"原消费 #{second_expense_id}｜{SECOND_EXPENSE_DATE}｜{DESCRIPTION}｜4.50 元｜{CATEGORY}" in second_expense_detail
        assert f"已到账退款 #{full_refund_id}｜{FULL_REFUND_DATE}｜{REFUND_DESCRIPTIONS[2]}｜4.50 元" in second_expense_detail
        assert "原金额 4.50 元｜已到账 4.50 元｜待退款 0.00 元｜实际支出 0.00 元｜还可登记 0.00 元" in second_expense_detail

        expense_month_summary = run_cli(
            db_path, "transaction", "summary", "--month", EXPENSE_MONTH
        )
        assert "到账退款 0.00 元｜总支出 4.50 元｜净现金流 -4.50 元" in expense_month_summary
        assert "消费总计（归原消费月份）｜原始支出 4.50 元｜已退款 2.00 元｜待退款 0.00 元｜实际支出 2.50 元" in expense_month_summary
        assert (
            f"{CATEGORY}｜收入 0.00 元｜支出 4.50 元｜已退款 2.00 元｜"
            "待退款 0.00 元｜实际支出 2.50 元"
            in expense_month_summary
        )

        refund_month_summary = run_cli(
            db_path, "transaction", "summary", "--month", REFUND_MONTH
        )
        assert "到账退款 2.00 元｜总支出 0.00 元｜净现金流 2.00 元" in refund_month_summary
        assert "消费总计（归原消费月份）｜原始支出 0.00 元｜已退款 0.00 元｜待退款 0.00 元｜实际支出 0.00 元" in refund_month_summary

        second_expense_month_summary = run_cli(
            db_path, "transaction", "summary", "--month", SECOND_EXPENSE_MONTH
        )
        assert "到账退款 0.00 元｜总支出 4.50 元｜净现金流 -4.50 元" in second_expense_month_summary
        assert "消费总计（归原消费月份）｜原始支出 4.50 元｜已退款 4.50 元｜待退款 0.00 元｜实际支出 0.00 元" in second_expense_month_summary
        assert (
            f"{CATEGORY}｜收入 0.00 元｜支出 4.50 元｜已退款 4.50 元｜"
            "待退款 0.00 元｜实际支出 0.00 元"
            in second_expense_month_summary
        )

        full_refund_month_summary = run_cli(
            db_path, "transaction", "summary", "--month", FULL_REFUND_MONTH
        )
        assert "到账退款 4.50 元｜总支出 0.00 元｜净现金流 4.50 元" in full_refund_month_summary
        assert "消费总计（归原消费月份）｜原始支出 0.00 元｜已退款 0.00 元｜待退款 0.00 元｜实际支出 0.00 元" in full_refund_month_summary

        listing = run_cli(db_path, "transaction", "list")
        for transaction_id, transaction_date in (
            (expense_id, EXPENSE_DATE),
            (second_expense_id, SECOND_EXPENSE_DATE),
        ):
            expense_row = f"#{transaction_id} {transaction_date}｜{DESCRIPTION}｜-4.50 元｜{CATEGORY}"
            assert listing.count(expense_row) == 1, listing

        template_list = run_cli(db_path, "transaction", "template", "list")
        assert TEMPLATE_NAME in template_list, template_list

    print("关联退款冒烟通过：模板消费、两笔部分退款、全额退款、跨月分类抵扣与新进程持久化均正确。")


if __name__ == "__main__":
    main()
