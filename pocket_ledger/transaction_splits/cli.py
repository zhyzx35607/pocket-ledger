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


def _signed_money(cents: int) -> str:
    if cents == 0:
        return _money(0)
    return f"{'+' if cents > 0 else '-'}{_money(abs(cents))}"


def _input_money(cents: int) -> str:
    whole, remainder = divmod(cents, 100)
    return f"{whole}.{remainder:02d}"


def _linked_refund_note(conn, transaction_id: int) -> str | None:
    """描述原支出已有的关联退款及拆分时沿用的统计口径。"""
    rows = conn.execute(
        "SELECT r.id, r.amount_cents, r.kind FROM refund_links l "
        "JOIN transactions r ON r.id=l.refund_id "
        "WHERE l.expense_id=? AND r.kind IN ('refund','refund_pending') ORDER BY r.date,r.id",
        (transaction_id,),
    ).fetchall()
    if not rows:
        return None
    received = [row for row in rows if row["kind"] == "refund"]
    pending = [row for row in rows if row["kind"] == "refund_pending"]
    parts = []
    if received:
        parts.append(f"已到账 {len(received)} 笔，共 {_money(sum(int(row['amount_cents']) for row in received))}")
    if pending:
        parts.append(f"待退款 {len(pending)} 笔，共 {_money(sum(int(row['amount_cents']) for row in pending))}")
    return (
        "关联退款限制：本次只拆分原支出，不拆分或改写退款记录（"
        f"{'；'.join(parts)}）。"
        "退款继续按现有规则核算：已到账退款仍按实际到账日计入现金流，按原支出月份以拆分金额比例归回分类且只计一次；"
        "待退款仍单独展示，未到账前不冲减净消费。"
    )


def _item(value: str) -> dict[str, object]:
    category, separator, detail = value.partition("=")
    if not separator or not category.strip():
        raise ValueError("拆分项格式应为 分类=金额[:备注]")
    amount, has_note, note = detail.partition(":")
    amount_cents = money_to_cents(amount)
    if amount_cents <= 0:
        raise ValueError("每项拆分金额必须大于 0 元")
    return {
        "category": category.strip(),
        "amount_cents": amount_cents,
        "note": note if has_note else "",
    }


def add_split_commands(commands, add_db_argument) -> None:
    show = commands.add_parser("splits", help="查看交易拆分明细")
    show.add_argument("transaction_id", type=int, help="交易编号")
    add_db_argument(show)

    set_parser = commands.add_parser("split-set", help="新增或修改交易拆分")
    set_parser.add_argument("transaction_id", type=int, help="交易编号")
    set_parser.add_argument("--item", action="append", metavar="分类=金额[:备注]",
                            help="拆分明细，可重复填写（仅支出，至少两项，每项为正且合计须等于原支出）；金额单位为元，最多两位小数。省略时进入交互录入；非交互模式须提供 --item")
    set_parser.add_argument("--yes", action="store_true", help="确认保存预览；非交互模式须显式指定")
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
            transaction = service.get_transaction(conn, args.transaction_id)
            if not transaction["is_expense"]:
                raise ValueError("只有支出交易可以拆分")
            if args.item:
                items = [_item(item) for item in args.item]
            else:
                if args.yes:
                    raise ValueError("脚本模式须至少提供两个 --item 并指定 --yes；省略参数时请使用交互录入")
                if not sys.stdin.isatty():
                    raise ValueError("非交互模式须使用 --item 提供拆分明细")
                existing = service.get_splits(conn, args.transaction_id)
                items = _prompt_split_items(transaction, existing)
                if items is None:
                    return 0
            if len(items) < 2:
                raise ValueError("拆分至少需要两个分类")
            refund_note = _linked_refund_note(conn, args.transaction_id)
            difference = _show_split_preview(transaction, items)
            if difference:
                raise ValueError(
                    "拆分金额合计与原支出金额不符，"
                    f"差额（合计－原支出）：{_signed_money(difference)}；未写入账本"
                )
            if refund_note:
                print(refund_note)
            else:
                print("说明：本次仅调整原支出的分类归属；关联退款（如有）不拆分或改写，继续按现有规则核算。")
            if not args.yes:
                if not sys.stdin.isatty():
                    print("非交互预览未指定 --yes，账本未修改")
                    return 0
                if not _confirm_split():
                    print("已取消拆分，账本未修改")
                    return 0
            service.set_splits(conn, args.transaction_id, items)
            print(f"交易 {args.transaction_id} 的拆分已保存")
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


def _prompt_split_items(transaction, existing) -> list[dict[str, object]] | None:
    print(
        f"交易 {transaction['id']}：{transaction['date']} {transaction['merchant']}，"
        f"原分类 {transaction['category']}，金额 {_money(transaction['amount_cents'])}"
    )
    if existing:
        print("当前拆分（本次录入将整体替换）：")
        for row in existing:
            note = f":{row['note']}" if row["note"] else ""
            print(f"  {row['category']}={_input_money(row['amount_cents'])}{note}")
    print("逐项输入 分类=金额[:备注]（金额单位为元，最多两位小数，每项须为正）；空行结束，至少两项且合计须等于原支出。")
    items: list[dict[str, object]] = []
    while True:
        try:
            value = input(f"拆分项 {len(items) + 1}> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n已取消拆分，账本未修改")
            return None
        if not value:
            if not items:
                print("未输入拆分项，已取消；账本未修改")
                return None
            return items
        try:
            items.append(_item(value))
        except ValueError as error:
            print(f"输入无效：{error}")


def _show_split_preview(transaction, items: list[dict[str, object]]) -> int:
    total_cents = sum(int(item["amount_cents"]) for item in items)
    difference = total_cents - int(transaction["amount_cents"])
    print("拆分预览：")
    print(f"  交易编号：{transaction['id']}")
    print(f"  日期：{transaction['date']}")
    print(f"  商户：{transaction['merchant']}")
    print(f"  原分类：{transaction['category']}")
    print(f"  原金额：{_money(transaction['amount_cents'])}")
    print("  拆分明细：")
    for item in items:
        note = f"（{item['note']}）" if item["note"] else ""
        print(f"    {item['category']}  {_money(int(item['amount_cents']))}{note}")
    print(f"合计：{_money(total_cents)} / 原支出：{_money(transaction['amount_cents'])}")
    print(f"差额（合计－原支出）：{_signed_money(difference)}")
    return difference


def _confirm_split() -> bool:
    try:
        answer = input("确认保存这份拆分？请输入“确认”保存，其他输入取消：").strip()
    except (EOFError, KeyboardInterrupt):
        print("\n已取消拆分，账本未修改")
        return False
    return answer == "确认"
