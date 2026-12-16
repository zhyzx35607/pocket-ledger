#!/usr/bin/env python3
"""隔离临时账本，端到端验证分类月预算 CLI。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_cli(db_path: Path, *arguments: str) -> str:
    command = [sys.executable, "-m", "pocket_ledger", *arguments, "--db", str(db_path)]
    result = subprocess.run(
        command,
        cwd=ROOT,
        env={
            **os.environ,
            "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    print(f"$ {' '.join(command)}")
    print(result.stdout.rstrip())
    return result.stdout


def add_expense(db_path: Path, day: str, description: str, amount: str) -> None:
    run_cli(
        db_path,
        "transaction",
        "add",
        "--date",
        day,
        "--description",
        description,
        "--amount",
        amount,
        "--category",
        "餐饮",
    )


def main() -> None:
    month = "2099-02"
    next_month = "2099-03"
    category = "餐饮"

    with tempfile.TemporaryDirectory(prefix="monthly-budget-") as directory:
        db_path = Path(directory) / "ledger.sqlite3"

        saved = run_cli(
            db_path,
            "budget",
            "set",
            "--month",
            month,
            "--category",
            category,
            "--amount",
            "100",
        )
        assert f"已保存 {month} {category} 月预算 100.00 元" in saved, saved

        next_month_saved = run_cli(
            db_path,
            "budget",
            "set",
            "--month",
            next_month,
            "--category",
            category,
            "--amount",
            "50",
        )
        assert f"已保存 {next_month} {category} 月预算 50.00 元" in next_month_saved, next_month_saved

        add_expense(db_path, f"{month}-03", "午餐", "-65")
        add_expense(db_path, f"{month}-18", "晚餐", "-40")
        add_expense(db_path, f"{next_month}-05", "三月早餐", "-30")

        february = run_cli(db_path, "budget", "list", "--month", month)
        assert f"{month} 分类预算进度：" in february, february
        assert (
            f"{category}｜预算 100.00 元｜已用 105.00 元｜剩余 -5.00 元｜"
            "进度 105.0%｜超支提醒｜超支金额 5.00 元"
        ) in february, february
        assert "三月早餐" not in february, february

        march = run_cli(db_path, "budget", "list", "--month", next_month)
        assert f"{next_month} 分类预算进度：" in march, march
        assert (
            f"{category}｜预算 50.00 元｜已用 30.00 元｜剩余 20.00 元｜"
            "进度 60.0%｜进行中"
        ) in march, march
        assert "午餐" not in march and "晚餐" not in march, march

    print("月预算冒烟通过：预算设置、月份隔离、使用进度与超支提醒均正确。")


if __name__ == "__main__":
    main()
