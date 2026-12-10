"""交易拆分命令的 CLI 注册与执行。"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from pocket_ledger import database
from pocket_ledger.store import Ledger
from pocket_ledger.transaction_splits import service


_MONEY = re.compile(r"^(\d+)(?:\.(\d{1,2}))?$")


def money_to_cents(value: str) -> int:
    match = _MONEY.fullmatch(value.strip())
    if not match:
        raise ValueError("金额须为非负数字，最多保留两位小数")
    return int(match.group(1)) * 100 + int((match.group(2) or "").ljust(2, "0"))


def _money(cents: int) -> str:
    whole, remainder = divmod(cents, 100)
    return f"¥{whole:,}.{remainder:02d}"


def _linked_refund_note(conn, transaction_id: int) -> str | None:
    """描述原支出已有的关联退款及当前统计口径。"""
    rows = conn.execute(
        "SELECT r.id, r.amount_cents FROM refund_links l "
        "JOIN transactions r ON r.id=l.refund_id "
        "WHERE l.expense_id=? AND r.kind='refund' ORDER BY r.date,r.id",
        (transaction_id,),
    ).fetchall()
    if not rows:
        return None
    amount = sum(int(row["amount_cents"]) for row in rows)
    return (
        f"关联退款：{len(rows)} 笔，共 {_money(amount)}。"
        "现金流仍按退款实际入账日统计；消费统计按原支出月份，退款按拆分金额比例归回分类且只计一次。"
    )


def _item(value: str) -> dict[str, object]:
    category, separator, detail = value.partition("=")
    if not separator or not category.strip():
        raise ValueError("拆分项格式应为 分类=金额[:备注]")
    amount, has_note, note = detail.partition(":")
    return {
        "category": category.strip(),
        "amount_cents": money_to_cents(amount),
        "note": note if has_note else "",
    }


def add_split_commands(commands, add_db_argument) -> None:
    show = commands.add_parser("splits", help="查看交易拆分明细")
    show.add_argument("transaction_id", type=int, help="交易编号")
    add_db_argument(show)

    set_parser = commands.add_parser("split-set", help="新增或修改交易拆分")
    set_parser.add_argument("transaction_id", type=int, help="交易编号")
    set_parser.add_argument("--item", action="append", required=True, metavar="分类=金额[:备注]",
                            help="拆分明细，可重复填写；金额单位为元")
    add_db_argument(set_parser)

    undo = commands.add_parser("split-undo", help="删除交易拆分并恢复原分类")
    undo.add_argument("transaction_id", type=int, help="交易编号")
    add_db_argument(undo)

    export = commands.add_parser("export-splits", help="导出拆分明细 CSV")
    export.add_argument("path", type=Path, help="CSV 输出路径")
    export.add_argument("--month", help="只导出指定月份，格式 YYYY-MM")
    add_db_argument(export)


def run_split_command(args, db_path: str | Path) -> int:
    """使用主账本数据库执行拆分命令。"""
    Ledger(db_path)  # 确保旧账本已完成向前兼容的表结构初始化。
    conn = database.connect(db_path)
    try:
        if args.command == "splits":
            transaction = service.get_transaction(conn, args.transaction_id)
            rows = service.get_splits(conn, args.transaction_id)
            if not rows:
                print(f"交易 {transaction['id']} 尚未拆分：{transaction['merchant']}，原分类 {transaction['category']}，金额 {_money(transaction['amount_cents'])}")
            else:
                for row in rows:
                    note = f"（{row['note']}）" if row["note"] else ""
                    print(f"{row['category']}  {_money(row['amount_cents'])}  {note}")
                print(f"合计：{_money(sum(row['amount_cents'] for row in rows))}")
            refund_note = _linked_refund_note(conn, args.transaction_id)
            if refund_note:
                print(refund_note)
        elif args.command == "split-set":
            service.set_splits(conn, args.transaction_id, [_item(item) for item in args.item])
            print(f"交易 {args.transaction_id} 的拆分已保存")
            refund_note = _linked_refund_note(conn, args.transaction_id)
            if refund_note:
                print(refund_note)
        elif args.command == "split-undo":
            service.undo_splits(conn, args.transaction_id)
            print(f"交易 {args.transaction_id} 已撤销拆分，报表恢复为原始分类")
            refund_note = _linked_refund_note(conn, args.transaction_id)
            if refund_note:
                print(refund_note)
        else:
            count = service.export_splits(conn, args.path, month=args.month)
            print(f"已导出 {count} 条拆分明细：{args.path}")
        return 0
    except (OSError, ValueError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 2
    finally:
        conn.close()
