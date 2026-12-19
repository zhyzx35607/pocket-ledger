"""口袋账本统一命令行入口。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from pocket_ledger import database
from pocket_ledger.account_transfers.cli import add_account_transfer_commands, run_account_transfer_command
from pocket_ledger.argparse_zh import SimplifiedChineseArgumentParser
from pocket_ledger.cli import (
    add_annual_summary_command,
    add_budget_commands,
    add_import_command,
    add_recurring_commands,
    run_budget_command,
    run_annual_summary_command,
    run_import_command,
    run_recurring_command,
)
from pocket_ledger.recurring_expenses_cli import (
    add_recurring_expense_commands,
    run_recurring_expense_command,
)
from pocket_ledger.transaction_splits.cli import add_split_commands, run_split_command
from pocket_ledger.web import serve


def _add_db_argument(parser) -> None:
    parser.add_argument("--db", type=Path, help="账本 SQLite 文件；默认使用口袋账本数据库")


def _database_path(value: Path | None) -> Path:
    return value or Path(os.environ.get("POCKET_LEDGER_DB") or database.default_db_path())


def main(argv: list[str] | None = None) -> int:
    parser = SimplifiedChineseArgumentParser(prog="pocket-ledger", description="本地优先的个人收支账本")
    commands = parser.add_subparsers(dest="command")
    add_account_transfer_commands(commands)
    add_recurring_expense_commands(commands, _add_db_argument)
    add_recurring_commands(commands)
    add_annual_summary_command(commands)
    add_budget_commands(commands)
    add_import_command(commands, _add_db_argument)
    add_split_commands(commands, _add_db_argument)

    run_web = commands.add_parser("serve", help="启动账本网页")
    _add_db_argument(run_web)
    run_web.add_argument("--host", default=os.environ.get("POCKET_LEDGER_HOST", "127.0.0.1"), help="监听地址")
    run_web.add_argument("--port", type=int, default=int(os.environ.get("POCKET_LEDGER_PORT", "8000")), help="监听端口")

    args = parser.parse_args(argv)
    if args.command is None or args.command == "serve":
        db_path = _database_path(getattr(args, "db", None))
        serve(str(db_path), getattr(args, "host", os.environ.get("POCKET_LEDGER_HOST", "127.0.0.1")),
              getattr(args, "port", int(os.environ.get("POCKET_LEDGER_PORT", "8000"))))
        return 0

    db_path = _database_path(getattr(args, "db", None))
    try:
        if args.command == "import":
            return run_import_command(args, db_path)
        if args.command == "recurring":
            return run_recurring_expense_command(args, db_path)
        if args.command in {"account", "accounts", "transfer", "transfers"}:
            return run_account_transfer_command(args, db_path)
        if args.command == "budget":
            return run_budget_command(args, db_path)
        if args.command == "annual-summary":
            return run_annual_summary_command(args, db_path)
        if args.command in {"bill", "transaction", "tx", "upcoming", "overview", "forecast"}:
            return run_recurring_command(args, db_path)
        return run_split_command(args, db_path)
    except (OSError, ValueError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
