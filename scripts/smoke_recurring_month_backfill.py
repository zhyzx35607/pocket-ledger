#!/usr/bin/env python3
"""通过真实 CLI 验证固定账单历史月份回填。"""

from __future__ import annotations

import os
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CLI = shlex.split(os.environ.get("POCKET_LEDGER_CLI", ""))
BILL_NAME = "回填房租"
CATEGORY = "住房"
AMOUNT = "125.00"
DECEMBER = "2024-12"
JANUARY = "2025-01"
FIRST_DUE_DATE = "2024-12-15"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def contains(output: str, expected: str, context: str) -> None:
    require(expected in output, f"{context}：缺少 {expected!r}\n实际输出：\n{output}")


class RecurringMonthBackfillSmoke:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.cli = CLI or [sys.executable, "-m", "pocket_ledger"]
        self.cwd = db_path.parent if CLI else ROOT
        self.env = os.environ.copy()
        if CLI:
            self.env.pop("PYTHONPATH", None)
            self.env.pop("PYTHONHOME", None)
        else:
            self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"

    def run_cli(self, *args: str, expected_returncode: int = 0) -> subprocess.CompletedProcess[str]:
        command = [*self.cli, *args, "--db", str(self.db_path)]
        result = subprocess.run(
            command,
            cwd=self.cwd,
            env=self.env,
            text=True,
            capture_output=True,
            timeout=45,
        )
        require(
            result.returncode == expected_returncode,
            f"CLI 命令退出码为 {result.returncode}，预期 {expected_returncode}："
            f"{shlex.join(command)}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )
        return result

    def database_rows(self, query: str, parameters: tuple = ()) -> list[sqlite3.Row]:
        with sqlite3.connect(self.db_path) as db:
            db.row_factory = sqlite3.Row
            return db.execute(query, parameters).fetchall()

    def transaction_count(self) -> int:
        return self.database_rows("SELECT COUNT(*) AS count FROM transactions")[0]["count"]

    def next_due_date(self) -> str:
        return self.database_rows("SELECT next_due_date FROM bills WHERE id = 1")[0]["next_due_date"]

    def verify_preview_is_read_only(self, month: str, expected_due: str) -> None:
        before_count = self.transaction_count()
        before_due = self.next_due_date()

        preview = self.run_cli("bill", "backfill", "--month", month).stdout

        contains(preview, BILL_NAME, f"{month} 回填预览应列出固定账单")
        contains(preview, AMOUNT, f"{month} 回填预览应列出预计金额")
        contains(preview, expected_due, f"{month} 回填预览应列出账期日期")
        require(self.transaction_count() == before_count, "仅预览不能新增真实交易")
        require(self.next_due_date() == before_due, "仅预览不能推进固定账单下次账期")

    def confirm_month(self, month: str, expected_due: str) -> None:
        before_due = self.next_due_date()
        result = self.run_cli("bill", "backfill", "--month", month, "--confirm")
        contains(result.stdout, BILL_NAME, f"确认 {month} 回填应显示固定账单")
        contains(result.stdout, expected_due, f"确认 {month} 回填应显示账期日期")
        require(self.next_due_date() == before_due, "历史补记不能推进固定账单当前账期")

    def verify_two_month_summary(self) -> None:
        summary = self.run_cli(
            "transaction", "compare-months", "--months", DECEMBER, JANUARY
        ).stdout
        contains(summary, f"{DECEMBER} → {JANUARY}", "跨年两月汇总应包含所选月份")
        contains(summary, "住房 | 125.00 元 | 125.00 元 | 无变化", "两个月分类实际支出应各计入一笔")

    def run(self) -> None:
        created = self.run_cli(
            "bill", "add",
            "--name", BILL_NAME,
            "--amount", AMOUNT,
            "--cadence", "monthly",
            "--next-due", FIRST_DUE_DATE,
            "--category", CATEGORY,
        ).stdout
        contains(created, "已创建固定支出 #1", "应创建用于回填的固定支出模板")

        current_due = date.today().replace(day=15).isoformat()
        self.run_cli("bill", "edit", "1", "--next-due", current_due)
        current_summary = self.run_cli("transaction", "summary").stdout
        contains(current_summary, "本月暂无交易", "补记前当前月应无真实交易")

        self.verify_preview_is_read_only(DECEMBER, FIRST_DUE_DATE)
        self.confirm_month(DECEMBER, FIRST_DUE_DATE)

        january_due = "2025-01-15"
        self.verify_preview_is_read_only(JANUARY, january_due)
        self.confirm_month(JANUARY, january_due)

        transactions = self.database_rows(
            "SELECT date, description, amount_cents, category "
            "FROM transactions ORDER BY date, id"
        )
        require(len(transactions) == 2, "确认两个历史月份后应恰好新增两笔真实交易")
        require(
            [(row["date"], row["description"], row["amount_cents"], row["category"]) for row in transactions]
            == [
                ("2024-12-15", BILL_NAME, -12500, CATEGORY),
                ("2025-01-15", BILL_NAME, -12500, CATEGORY),
            ],
            f"回填交易的日期、说明、金额或分类不正确：{[dict(row) for row in transactions]!r}",
        )

        restarted = RecurringMonthBackfillSmoke(self.db_path)
        history = restarted.run_cli("bill", "history").stdout
        contains(history, "2024-12-15", "重启后应能读取十二月回填记录")
        contains(history, "2025-01-15", "重启后应能读取一月回填记录")
        require(restarted.transaction_count() == 2, "重启读取不能额外创建交易")

        restarted.run_cli("bill", "backfill", "--month", DECEMBER, "--confirm")
        restarted.run_cli("bill", "backfill", "--month", JANUARY, "--confirm")
        require(restarted.transaction_count() == 2, "重复确认不能重复创建已回填账期的交易")
        require(restarted.next_due_date() == current_due, "历史补记和重复确认应保留当前账期")
        require(
            restarted.run_cli("transaction", "summary").stdout == current_summary,
            "历史补记和重复确认不能改变当前月交易汇总",
        )
        self.verify_two_month_summary()


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pocket-ledger-recurring-backfill-") as directory:
        db_path = Path(directory) / "ledger.sqlite3"
        RecurringMonthBackfillSmoke(db_path).run()

    print("固定账单历史月份回填冒烟通过：预览、历史确认、重复确认、跨年、重启读取、两月汇总及当前月隔离均正常。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
