#!/usr/bin/env python3
"""通过真实 CLI 验证固定收支月份预览只读、确认入账和幂等性。"""

from __future__ import annotations

import os
from pathlib import Path
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "examples" / "recurring_transactions" / "seed.py"
MONTH = "2026-12"
EXPENSE_NAME = "合成房租"
EXPENSE_CATEGORY = "住房"
EXPENSE_DATE = "2026-12-15"
EXPENSE_AMOUNT = "128.50"
INCOME_NAME = "合成工资"
INCOME_CATEGORY = "工资"
INCOME_DATE = "2026-12-20"
INCOME_AMOUNT = "3,200.00"


def cli_command() -> list[str]:
    configured = os.environ.get("POCKET_LEDGER_CLI", "").strip()
    if configured:
        executable = Path(configured).expanduser()
        if executable.is_file():
            return [str(executable.resolve())]
        return shlex.split(configured)
    return [sys.executable, "-m", "pocket_ledger"]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def contains(output: str, expected: str, context: str) -> None:
    require(expected in output, f"{context}：缺少 {expected!r}\n实际输出：\n{output}")


class RecurringTransactionsSmoke:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        configured = os.environ.get("POCKET_LEDGER_CLI", "").strip()
        self.cli = cli_command()
        self.cwd = db_path.parent if configured else ROOT
        self.env = os.environ.copy()
        if configured:
            self.env.pop("PYTHONPATH", None)
            self.env.pop("PYTHONHOME", None)
        else:
            self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"

    def run_cli(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        command = [*self.cli, *arguments, "--db", str(self.db_path)]
        print(f"\n$ {shlex.join(command)}", flush=True)
        result = subprocess.run(
            command,
            cwd=self.cwd,
            env=self.env,
            text=True,
            capture_output=True,
            timeout=45,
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
            result.returncode == 0,
            f"CLI 命令退出码为 {result.returncode}，预期 0：{shlex.join(command)}"
            f"\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )
        return result

    def run_seed(self) -> None:
        command = [sys.executable, str(SEED), "--db", str(self.db_path), "--reset"]
        print(f"\n$ {shlex.join(command)}", flush=True)
        result = subprocess.run(
            command,
            cwd=ROOT,
            env=self.env,
            text=True,
            capture_output=True,
            timeout=45,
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
            result.returncode == 0,
            f"示例 seed 退出码为 {result.returncode}，预期 0：{shlex.join(command)}"
            f"\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )

    def database_rows(self, query: str, parameters: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with sqlite3.connect(self.db_path) as database:
            database.row_factory = sqlite3.Row
            return database.execute(query, parameters).fetchall()

    def database_snapshot(self) -> dict[str, Any]:
        rows = self.database_rows(
            "SELECT id, next_due_date FROM bills ORDER BY id"
        )
        transaction_count = self.database_rows("SELECT COUNT(*) AS count FROM transactions")[0]["count"]
        payment_count = self.database_rows("SELECT COUNT(*) AS count FROM bill_payments")[0]["count"]
        return {
            "transaction_count": transaction_count,
            "payment_count": payment_count,
            "bills": [(row["id"], row["next_due_date"]) for row in rows],
        }

    def verify_preview(self) -> None:
        before = self.database_snapshot()
        preview = self.run_cli("bill", "generate-month", "--month", MONTH).stdout
        contains(
            preview,
            f"{EXPENSE_DATE}｜{EXPENSE_NAME}｜{EXPENSE_CATEGORY}｜支出 {EXPENSE_AMOUNT} 元｜待生成",
            "固定支出预览应包含日期、名称、分类、金额和收支类型",
        )
        contains(
            preview,
            f"{INCOME_DATE}｜{INCOME_NAME}｜{INCOME_CATEGORY}｜收入 {INCOME_AMOUNT} 元｜待生成",
            "固定收入预览应包含日期、名称、分类、金额和收支类型",
        )
        contains(preview, "待生成合计 3,328.50 元", "固定收支预览应包含合计金额")
        after = self.database_snapshot()
        require(after == before, f"只预览不能修改账本：预览前 {before!r}，预览后 {after!r}")

    def verify_upcoming(self) -> None:
        before = self.database_snapshot()
        upcoming = self.run_cli(
            "upcoming", "--from-date", "2026-12-01", "--days", "31"
        ).stdout
        contains(
            upcoming,
            f"{EXPENSE_DATE}｜{EXPENSE_NAME}｜预计支出 {EXPENSE_AMOUNT} 元",
            "未来安排应显示固定支出的下一次日期和金额",
        )
        contains(
            upcoming,
            f"{INCOME_DATE}｜{INCOME_NAME}｜预计收入 {INCOME_AMOUNT} 元",
            "未来安排应显示固定收入的下一次日期和金额",
        )
        after = self.database_snapshot()
        require(after == before, f"查看未来安排不能修改账本：查看前 {before!r}，查看后 {after!r}")

    def confirm_and_verify(self) -> None:
        confirmed = self.run_cli(
            "bill", "generate-month", "--month", MONTH, "--confirm"
        ).stdout
        contains(confirmed, "已按月生成 2 笔真实交易", "确认后应生成固定支出和固定收入")
        transactions = self.database_rows(
            "SELECT date, description, amount_cents, category "
            "FROM transactions ORDER BY date, id"
        )
        actual = [
            (row["date"], row["description"], row["amount_cents"], row["category"])
            for row in transactions
        ]
        expected = [
            (EXPENSE_DATE, EXPENSE_NAME, -12850, EXPENSE_CATEGORY),
            (INCOME_DATE, INCOME_NAME, 320000, INCOME_CATEGORY),
        ]
        require(actual == expected, f"确认后的真实交易不正确：{actual!r}，预期 {expected!r}")
        snapshot = self.database_snapshot()
        require(snapshot["transaction_count"] == 2, "确认后应恰好有两笔真实交易")
        require(snapshot["payment_count"] == 2, "确认后应恰好有两条账期付款记录")
        require(
            snapshot["bills"] == [(1, EXPENSE_DATE), (2, INCOME_DATE)],
            f"确认回填后固定收支下次账期不正确：{snapshot['bills']!r}",
        )
        listing = self.run_cli("transaction", "list").stdout
        contains(
            listing,
            f"{EXPENSE_DATE}｜{EXPENSE_NAME}｜-128.50 元｜{EXPENSE_CATEGORY}",
            "正式交易列表应包含确认后的房租支出",
        )
        contains(
            listing,
            f"{INCOME_DATE}｜{INCOME_NAME}｜{INCOME_AMOUNT} 元｜{INCOME_CATEGORY}",
            "正式交易列表应包含确认后的工资收入",
        )
        preview = self.run_cli("bill", "generate-month", "--month", MONTH).stdout
        contains(preview, "待生成合计 0.00 元", "确认后的预览不应再产生待生成金额")
        require(self.database_snapshot() == snapshot, "确认后再次预览不能修改现有交易、付款记录或账期")
        require(self.run_cli("transaction", "list").stdout == listing, "确认后再次预览不能改变正式交易列表")

        repeated = self.run_cli(
            "bill", "generate-month", "--month", MONTH, "--confirm"
        ).stdout
        contains(repeated, "已按月生成 0 笔真实交易", "重复确认应保持幂等")
        contains(repeated, "重复跳过｜已有交易 #", "重复确认应报告已存在的真实交易")
        require(self.database_snapshot() == snapshot, "重复确认不能新增交易、付款记录或改变账期")

    def run(self) -> None:
        self.run_seed()
        initial = self.database_snapshot()
        require(initial == {
            "transaction_count": 0,
            "payment_count": 0,
            "bills": [(1, "2026-12-15"), (2, "2026-12-20")],
        }, f"seed 后账本初始状态不正确：{initial!r}")
        listing = self.run_cli("transaction", "list").stdout
        require(not listing.strip(), "seed 只应创建周期规则，不能生成实际交易")
        self.verify_preview()
        self.verify_upcoming()
        require(self.run_cli("transaction", "list").stdout == listing, "预览前后的正式交易列表必须一致")
        self.confirm_and_verify()


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="pocket-ledger-recurring-") as directory:
            db_path = Path(directory) / "ledger.sqlite3"
            RecurringTransactionsSmoke(db_path).run()
    except (AssertionError, OSError, RuntimeError, sqlite3.Error) as error:
        print(f"固定收支冒烟失败：{error}", file=sys.stderr)
        return 1

    print("固定收支冒烟通过：seed、月份预览只读、确认入账、真实交易校验及重复确认幂等均正常。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
