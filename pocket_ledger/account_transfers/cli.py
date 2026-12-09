"""账户与转账命令行入口。"""

from __future__ import annotations

import argparse
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from pocket_ledger.account_transfers import Ledger


def _cents(value: str) -> int:
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError("金额请输入数字，例如 128.50") from exc
    if not amount.is_finite() or amount * 100 != (amount * 100).to_integral_value():
        raise argparse.ArgumentTypeError("金额最多保留两位小数")
    return int(amount * 100)


def _positive_cents(value: str) -> int:
    cents = _cents(value)
    if cents <= 0:
        raise argparse.ArgumentTypeError("转账金额须大于 0")
    return cents


def _money(cents: int) -> str:
    return f"{Decimal(cents) / 100:,.2f} 元"


def _add_db(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db", type=Path, help="账本 SQLite 文件；默认使用口袋账本数据库")


def add_account_transfer_commands(commands) -> None:
    """向主 CLI 注册账户与转账命令。"""
    account = commands.add_parser("account", aliases=["accounts"], help="管理现金与银行卡账户")
    actions = account.add_subparsers(dest="account_action", required=True)
    create = actions.add_parser("add", help="新建账户并填写期初余额")
    create.add_argument("--name", required=True, help="账户名称，例如 现金或工资卡")
    create.add_argument("--opening-balance", required=True, type=_cents, help="期初余额，单位为元")
    _add_db(create)
    show = actions.add_parser("list", help="查看账户余额")
    _add_db(show)
    edit = actions.add_parser("edit", help="修改账户名称或期初余额")
    edit.add_argument("id", type=int, help="账户编号")
    edit.add_argument("--name", help="新的账户名称")
    edit.add_argument("--opening-balance", type=_cents, help="新的期初余额，单位为元")
    _add_db(edit)
    remove = actions.add_parser("delete", help="删除账户")
    remove.add_argument("id", type=int, help="账户编号")
    _add_db(remove)

    transfer = commands.add_parser("transfer", aliases=["transfers"], help="管理账户间转账")
    transfer_actions = transfer.add_subparsers(dest="transfer_action", required=True)
    create = transfer_actions.add_parser("add", help="记录一笔账户转账")
    create.add_argument("--from-account", required=True, type=int, help="转出账户编号")
    create.add_argument("--to-account", required=True, type=int, help="转入账户编号")
    create.add_argument("--amount", required=True, type=_positive_cents, help="转账金额，单位为元")
    create.add_argument("--date", required=True, help="转账日期，例如 2026-12-08")
    create.add_argument("--note", default="", help="转账备注")
    _add_db(create)
    show = transfer_actions.add_parser("list", help="查看转账记录")
    show.add_argument("--month", help="仅查看指定月份，格式 YYYY-MM")
    _add_db(show)
    detail = transfer_actions.add_parser("show", help="查看一笔转账详情")
    detail.add_argument("id", type=int, help="转账编号")
    _add_db(detail)
    edit = transfer_actions.add_parser("edit", help="修改转账记录")
    edit.add_argument("id", type=int, help="转账编号")
    edit.add_argument("--from-account", type=int, help="新的转出账户编号")
    edit.add_argument("--to-account", type=int, help="新的转入账户编号")
    edit.add_argument("--amount", type=_positive_cents, help="新的转账金额，单位为元")
    edit.add_argument("--date", help="新的转账日期，例如 2026-12-08")
    edit.add_argument("--note", help="新的转账备注；可用空字符串清空")
    _add_db(edit)
    remove = transfer_actions.add_parser("delete", help="删除转账记录并恢复余额")
    remove.add_argument("id", type=int, help="转账编号")
    _add_db(remove)


def run_account_transfer_command(args, db_path: str | Path) -> int:
    """使用账户转账服务运行主 CLI 命令。"""
    ledger = Ledger(db_path)
    if args.command in ("account", "accounts"):
        if args.account_action == "add":
            account = ledger.create_account(args.name, args.opening_balance)
            print(f"已创建账户 #{account['id']}：{account['name']}，余额 {_money(account['balance_cents'])}")
        elif args.account_action == "list":
            for account in ledger.list_accounts():
                print(f"#{account['id']} {account['name']}｜余额 {_money(account['balance_cents'])}")
        elif args.account_action == "edit":
            changes = {}
            if args.name is not None:
                changes["name"] = args.name
            if args.opening_balance is not None:
                changes["opening_balance_cents"] = args.opening_balance
            if not changes:
                raise ValueError("请至少填写 --name 或 --opening-balance")
            account = ledger.update_account(args.id, **changes)
            print(f"已更新账户 #{account['id']}：{account['name']}，余额 {_money(account['balance_cents'])}")
        else:
            ledger.delete_account(args.id)
            print(f"已删除账户 #{args.id}")
        return 0

    if args.transfer_action == "add":
        transfer_date = date.fromisoformat(args.date)
        item = ledger.create_transfer(
            args.from_account, args.to_account, args.amount, transfer_date, args.note
        )
        print(f"已记录转账 #{item['id']}：{item['from_account_name']} → {item['to_account_name']}，{_money(item['amount_cents'])}")
    elif args.transfer_action == "list":
        for item in ledger.list_transfers(month=args.month):
            print(f"#{item['id']} {item['date']}｜{item['from_account_name']} → {item['to_account_name']}｜"
                  f"{_money(item['amount_cents'])}｜{item['note']}")
    elif args.transfer_action == "show":
        item = next((row for row in ledger.list_transfers() if row["id"] == args.id), None)
        if item is None:
            raise ValueError(f"找不到转账：{args.id}")
        print(f"转账 #{item['id']}\n日期：{item['date']}\n转出账户：{item['from_account_name']}"
              f"\n转入账户：{item['to_account_name']}\n金额：{_money(item['amount_cents'])}"
              f"\n备注：{item['note'] or '（无）'}")
    elif args.transfer_action == "edit":
        changes = {
            key: value for key, value in {
                "from_account_id": args.from_account,
                "to_account_id": args.to_account,
                "amount_cents": args.amount,
                "date": date.fromisoformat(args.date) if args.date else None,
                "note": args.note,
            }.items() if value is not None
        }
        if not changes:
            raise ValueError("请至少填写一个要修改的字段")
        item = ledger.update_transfer(args.id, **changes)
        print(f"已更新转账 #{item['id']}：{item['from_account_name']} → {item['to_account_name']}，{_money(item['amount_cents'])}")
    else:
        ledger.delete_transfer(args.id)
        print(f"已删除转账 #{args.id}，账户余额已恢复")
    return 0
