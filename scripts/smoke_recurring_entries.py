#!/usr/bin/env python3
"""通过独立账本与真实 CLI 验证固定账单的预览和按月入账。"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CLI_OVERRIDE = shlex.split(os.environ.get("POCKET_LEDGER_CLI", ""))
CLI = CLI_OVERRIDE or [sys.executable, "-m", "pocket_ledger"]
MONTH = "2025-06"
DUE_DATE = f"{MONTH}-15"
BILL_NAME = "月度储蓄"
CATEGORY = "储蓄"
AMOUNT = "75.25"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def contains(output: str, expected: str, context: str) -> None:
    require(expected in output, f"{context}：缺少 {expected!r}\n实际输出：\n{output}")


class RecurringEntriesSmoke:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.env = os.environ.copy()
        if CLI_OVERRIDE:
            self.env.pop("PYTHONPATH", None)
            self.env.pop("PYTHONHOME", None)
            self.cwd = db_path.parent
        else:
            self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
            self.cwd = ROOT
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"

    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        command = [*CLI, *args, "--db", str(self.db_path)]
        result = subprocess.run(
            command,
            cwd=self.cwd,
            env=self.env,
            text=True,
            capture_output=True,
            timeout=45,
        )
        require(
            result.returncode == 0,
            f"CLI 命令退出码为 {result.returncode}：{shlex.join(command)}"
            f"\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )
        return result

    def transaction_rows(self) -> list[str]:
        listing = self.run_cli("transaction", "list").stdout
        return [line for line in listing.splitlines() if line.startswith("#")]

    def run(self) -> None:
        created = self.run_cli(
            "bill", "add",
            "--name", BILL_NAME,
            "--amount", AMOUNT,
            "--cadence", "monthly",
            "--next-due", DUE_DATE,
            "--category", CATEGORY,
        ).stdout
        contains(created, f"已创建固定支出 #1：{BILL_NAME}", "应创建固定账单")

        listing = self.run_cli("bill", "list").stdout
        contains(
            listing,
            f"#1 {BILL_NAME}｜支出 {AMOUNT} 元｜每月｜下次 {DUE_DATE}｜进行中",
            "固定账单列表应显示新建规则",
        )

        self.run_cli("bill", "pause", "1")
        paused = self.run_cli("bill", "list").stdout
        contains(paused, "已暂停", "固定账单暂停状态应可查看")
        paused_preview = self.run_cli("bill", "generate-month", "--month", MONTH).stdout
        require(BILL_NAME not in paused_preview, "暂停的固定账单不应出现在月份预览")
        self.run_cli("bill", "resume", "1")
        resumed = self.run_cli("bill", "list").stdout
        contains(resumed, "进行中", "固定账单恢复状态应可查看")

        preview = self.run_cli("bill", "generate-month", "--month", MONTH).stdout
        contains(
            preview,
            f"{DUE_DATE}｜{BILL_NAME}｜{CATEGORY}｜支出 {AMOUNT} 元｜待生成",
            "指定月份预览应显示待生成账期",
        )
        contains(preview, f"待生成合计 {AMOUNT} 元", "指定月份预览应汇总待生成金额")
        require(not self.transaction_rows(), "仅预览不能新增真实交易")

        confirmed = self.run_cli(
            "bill", "generate-month", "--month", MONTH, "--confirm"
        ).stdout
        contains(confirmed, "已按月生成 1 笔真实交易", "确认后应为指定月份新增交易")
        expected_transaction = f"#1 {DUE_DATE}｜{BILL_NAME}｜-{AMOUNT} 元｜{CATEGORY}｜未归属"
        require(
            self.transaction_rows() == [expected_transaction],
            "确认后账本中的真实交易日期、名称、金额或分类不正确",
        )

        repeated = self.run_cli(
            "bill", "generate-month", "--month", MONTH, "--confirm"
        ).stdout
        contains(repeated, "已按月生成 0 笔真实交易", "重复确认不能再次生成交易")
        contains(
            repeated,
            f"{DUE_DATE}｜{BILL_NAME}｜{CATEGORY}｜支出 {AMOUNT} 元｜重复跳过｜已有交易 #1",
            "重复确认应清楚标记已跳过的账期",
        )
        require(
            self.transaction_rows() == [expected_transaction],
            "重复确认后账本不应新增第二笔交易",
        )


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pocket-ledger-recurring-entries-") as directory:
        db_path = Path(directory) / "ledger.sqlite3"
        RecurringEntriesSmoke(db_path).run()

    print("固定账单 CLI 冒烟通过：创建、查看、暂停与恢复、指定月份预览、确认及重复确认均正常。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
