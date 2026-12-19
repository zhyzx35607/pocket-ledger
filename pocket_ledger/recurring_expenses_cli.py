"""每月固定支出的简体中文命令行入口。"""

from __future__ import annotations

import argparse
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from pocket_ledger.recurring_expenses import RecurringExpenseStore


def _positive_cents(value: str) -> int:
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError("金额请输入数字，例如 3000 或 128.50") from exc
    if not amount.is_finite() or amount <= 0:
        raise argparse.ArgumentTypeError("金额须为大于零的数字")
    if amount * 100 != (amount * 100).to_integral_value():
        raise argparse.ArgumentTypeError("金额最多保留两位小数")
    return int(amount * 100)


def _date_argument(value: str) -> str:
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("开始日期须采用有效的 YYYY-MM-DD 格式") from exc
    if parsed.isoformat() != value:
        raise argparse.ArgumentTypeError("开始日期须采用 YYYY-MM-DD 格式")
    return value


def _month_argument(value: str) -> str:
    if len(value) != 7 or value[4] != "-" or not value[:4].isascii() or not value[:4].isdigit():
        raise argparse.ArgumentTypeError("月份须采用 YYYY-MM 格式")
    if not value[5:].isascii() or not value[5:].isdigit():
        raise argparse.ArgumentTypeError("月份须采用 YYYY-MM 格式")
    try:
        date(int(value[:4]), int(value[5:]), 1)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("月份须为有效的 YYYY-MM 日期") from exc
    return value


def _money(amount_cents: int) -> str:
    whole, remainder = divmod(int(amount_cents), 100)
    return f"{whole:,}.{remainder:02d} 元"


def add_recurring_expense_commands(commands, add_db_argument) -> None:
    """向统一 CLI 注册每月固定支出命令。"""
    recurring = commands.add_parser("recurring", help="管理每月固定支出")
    actions = recurring.add_subparsers(dest="recurring_action", required=True)

    add = actions.add_parser("add", help="新增每月固定支出")
    add.add_argument("--name", required=True, metavar="名称", help="固定支出名称，例如 房租")
    add.add_argument("--amount", required=True, type=_positive_cents, metavar="金额", help="每月金额，单位为元")
    add.add_argument("--category", required=True, metavar="分类", help="支出分类，例如 住房")
    add.add_argument("--monthly", action="store_true", required=True, help="按月生成固定支出")
    add.add_argument(
        "--start", required=True, type=_date_argument, metavar="日期",
        help="首次发生日期，格式 YYYY-MM-DD",
    )
    add_db_argument(add)

    for action, help_text in (
        ("preview", "预览指定月份的固定支出，不修改账本"),
        ("confirm", "确认指定月份的固定支出并生成真实交易"),
        ("undo", "撤销指定月份共享账单自动生成的每月固定支出；有关联数据则整批拒绝，可再次确认生成"),
    ):
        command = actions.add_parser(action, help=help_text)
        command.add_argument("--month", required=True, type=_month_argument, metavar="月份", help="目标月份，格式 YYYY-MM")
        add_db_argument(command)


def run_recurring_expense_command(args, db_path: str | Path) -> int:
    """执行固定支出新增、只读预览、账期确认或撤销。"""
    store = RecurringExpenseStore(db_path)
    if args.recurring_action == "add":
        expense = store.create_expense(
            args.name,
            args.amount,
            args.category,
            args.start,
        )
        print(
            f"已新增每月固定支出 #{expense['id']}：{expense['name']}｜"
            f"{_money(expense['amount_cents'])}｜{expense['category']}｜开始 {expense['start_date']}"
        )
        return 0

    if args.recurring_action == "preview":
        preview = store.preview_month(args.month)
        print(f"{preview['month']} 固定支出预览")
        for occurrence in preview["occurrences"]:
            if occurrence["duplicate"]:
                status = f"已存在交易 #{occurrence['transaction_id']}，跳过"
            elif occurrence.get("skipped"):
                status = "已标记跳过"
            else:
                status = "待生成"
            print(
                f"{occurrence['date']}｜{occurrence['name']}｜"
                f"{_money(occurrence['amount_cents'])}｜{occurrence['category']}｜{status}"
            )
        if not preview["occurrences"]:
            print("本月没有已开始的固定支出")
        print(f"预计总额 {_money(preview['projected_total_cents'])}")
        print(f"待生成合计 {_money(preview['generation_total_cents'])}")
        print(f"已存在并跳过 {preview['duplicate_count']} 笔")
        if preview.get("skipped_count", 0):
            print(f"已标记跳过 {preview['skipped_count']} 笔")
        print("此预览只读，不会写入真实交易")
        return 0

    if args.recurring_action == "undo":
        result = store.undo_month(args.month)
        print(f"{result['month']} 固定支出撤销结果")
        print(f"已撤销 {result['removed_count']} 笔真实交易")
        print("仅撤销共享账单自动生成的每月固定支出；手动录入或手动关联的交易不会受影响")
        print("任一待撤销交易被其他数据引用时将整批拒绝，不会删除任何交易")
        print(f"可运行 recurring confirm --month {result['month']} 重新生成")
        return 0

    result = store.confirm_month(args.month)
    generated_transaction_ids = {
        occurrence.get("transaction_id")
        for occurrence in result.get("created", [])
        if occurrence.get("transaction_id") is not None
    }
    duplicate_count = 0
    skipped_count = 0
    print(f"{result['month']} 固定支出确认结果")
    for occurrence in result["occurrences"]:
        transaction_id = occurrence.get("transaction_id")
        if transaction_id in generated_transaction_ids:
            status = f"已生成交易 #{transaction_id}"
        elif occurrence.get("skipped"):
            status = "已标记跳过"
            skipped_count += 1
        elif occurrence["duplicate"]:
            status = f"已存在交易 #{occurrence['transaction_id']}，跳过"
            duplicate_count += 1
        else:
            status = "未生成"
        print(
            f"{occurrence['date']}｜{occurrence['name']}｜"
            f"{_money(occurrence['amount_cents'])}｜{occurrence['category']}｜{status}"
        )
    print(f"本次生成 {result['generated_count']} 笔，合计 {_money(result['generated_total_cents'])}")
    print(f"已存在并跳过 {duplicate_count} 笔")
    if skipped_count:
        print(f"已标记跳过 {skipped_count} 笔")
    return 0
