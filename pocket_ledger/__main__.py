"""命令行入口：python -m pocket_ledger。"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__
from .argparse_zh import SimplifiedChineseArgumentParser
from .cli import add_recurring_commands, run_recurring_command
from .store import Ledger
from .transaction_splits.cli import add_split_commands, run_split_command


def default_db_path() -> Path:
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return data_home / "pocket-ledger" / "ledger.sqlite3"


def _add_db_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db", type=Path, default=None, help="本地 SQLite 数据库路径")


def _parser() -> argparse.ArgumentParser:
    parser = SimplifiedChineseArgumentParser(prog="python -m pocket_ledger", description="本地个人收支分析工具")
    parser.add_argument("--version", action="version", version=f"口袋账本 {__version__}", help="显示版本号并退出")
    commands = parser.add_subparsers(dest="command", required=True)

    import_parser = commands.add_parser("import", help="导入并校验 CSV 账单")
    import_parser.add_argument("csv", type=Path, help="账单 CSV 文件")
    _add_db_argument(import_parser)

    serve_parser = commands.add_parser("serve", help="启动本地网页界面")
    serve_parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认仅本机可访问")
    serve_parser.add_argument("--port", type=int, default=8000, help="网页端口")
    _add_db_argument(serve_parser)

    rules_parser = commands.add_parser("rules", help="管理自动分类规则")
    rule_commands = rules_parser.add_subparsers(dest="rules_command", required=True)
    rule_add = rule_commands.add_parser("add", help="添加或更新关键词规则")
    rule_add.add_argument("--keyword", required=True, help="交易摘要匹配关键词")
    rule_add.add_argument("--category", required=True, help="匹配后使用的分类")
    _add_db_argument(rule_add)

    budget_parser = commands.add_parser("budget", help="管理月度分类预算")
    budget_commands = budget_parser.add_subparsers(dest="budget_command", required=True)
    budget_set = budget_commands.add_parser("set", help="设置月度分类预算")
    budget_set.add_argument("--month", required=True, help="月份，格式 YYYY-MM")
    budget_set.add_argument("--category", required=True, help="预算分类")
    budget_set.add_argument("--amount", required=True, help="预算金额")
    _add_db_argument(budget_set)
    budget_list = budget_commands.add_parser("list", help="查看月度预算使用情况")
    budget_list.add_argument("--month", required=True, help="月份，格式 YYYY-MM")
    _add_db_argument(budget_list)

    demo_parser = commands.add_parser("demo", help="生成示例账单、导入数据并打印月度汇总")
    demo_parser.add_argument("--output", required=True, type=Path, help="演示文件输出目录")
    _add_db_argument(demo_parser)
    add_recurring_commands(commands)
    add_split_commands(commands, _add_db_argument)
    return parser


def _print_money(value: float) -> str:
    return f"¥{value:,.2f}"


def _demo(output: Path, db_path: Path) -> int:
    output.mkdir(parents=True, exist_ok=True)
    csv_path = output / "账单.csv"
    csv_path.write_text(
        "日期,摘要,金额,分类\n"
        "2026-05-01,月薪入账,12000.00,收入\n"
        "2026-05-02,社区超市,-186.40,日常购物\n"
        "2026-05-03,咖啡店,-32.00,餐饮\n"
        "2026-05-08,地铁充值,-100.00,交通\n"
        "2026-05-15,餐厅聚餐,-268.00,餐饮\n"
        "2026-06-01,月薪入账,12000.00,收入\n"
        "2026-06-02,社区超市,-215.80,日常购物\n"
        "2026-06-04,咖啡店,-28.00,餐饮\n"
        "2026-06-09,地铁充值,-120.00,交通\n"
        "2026-06-18,餐厅聚餐,-198.00,餐饮\n",
        encoding="utf-8-sig",
    )
    ledger = Ledger(db_path)
    report = ledger.import_csv(csv_path)
    if report["errors"]:
        for error in report["errors"]:
            print(error, file=sys.stderr)
        return 1
    months = sorted({transaction["date"][:7] for transaction in ledger.transactions()})
    summaries = [ledger.summary(month) for month in months]
    summary_path = output / "summary.json"
    summary_path.write_text(json.dumps(summaries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"演示账单：{csv_path}")
    print(f"本地数据库：{db_path}")
    print(f"月度汇总：{summary_path}")
    print(f"本次导入 {report['imported']} 笔，重复跳过 {report['duplicates']} 笔。")
    for summary in summaries:
        print(
            f"{summary['month']}  收入 {_print_money(summary['income'])}  "
            f"支出 {_print_money(summary['expenses'])}  结余 {_print_money(summary['net'])}"
        )
        for item in summary["categories"]:
            if item["expenses"]:
                print(f"  {item['category']}：支出 {_print_money(item['expenses'])}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command in ("transaction", "tx", "bill", "upcoming", "overview"):
        return run_recurring_command(args, args.db or default_db_path())
    if args.command in ("splits", "split-set", "split-undo", "export-splits"):
        return run_split_command(args, args.db or default_db_path())
    if args.command == "demo":
        db_path = args.db or (args.output / "ledger.sqlite3")
        return _demo(args.output, db_path)

    db_path = args.db or default_db_path()
    if args.command == "import":
        report = Ledger(db_path).import_csv(args.csv)
        print(f"已导入 {report['imported']} 笔，重复跳过 {report['duplicates']} 笔。")
        for error in report["errors"]:
            print(f"错误：{error}", file=sys.stderr)
        return 1 if report["errors"] else 0
    if args.command == "serve":
        from .web import serve

        print(f"本地网页已启动：http://{args.host}:{args.port}", flush=True)
        serve(str(db_path), args.host, args.port)
        return 0
    if args.command == "rules":
        try:
            Ledger(db_path).add_rule(args.keyword, args.category)
        except ValueError as error:
            print(f"错误：{error}", file=sys.stderr)
            return 1
        print(f"已保存规则：包含“{args.keyword}”的摘要归为“{args.category}”。")
        return 0
    if args.command == "budget":
        ledger = Ledger(db_path)
        try:
            if args.budget_command == "set":
                ledger.set_budget(args.month, args.category, args.amount)
                print(f"已设置 {args.month}「{args.category}」预算 {_print_money(float(args.amount))}。")
            else:
                budgets = ledger.budgets(args.month)
                if not budgets:
                    print(f"{args.month} 尚未设置预算。")
                for budget in budgets:
                    print(
                        f"{args.month}「{budget['category']}」已用 {_print_money(budget['spent'])} / "
                        f"{_print_money(budget['amount'])}（{budget['progress']:.0%}）"
                    )
        except ValueError as error:
            print(f"错误：{error}", file=sys.stderr)
            return 1
        return 0
    return 2


if __name__ == "__main__":
    if len(sys.argv) == 1:
        from .server import serve

        serve()
    else:
        raise SystemExit(main())
