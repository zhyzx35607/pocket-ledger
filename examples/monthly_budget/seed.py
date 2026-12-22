#!/usr/bin/env python3
"""通过正式 CLI 准备分类月预算示例账本。"""

from __future__ import annotations

import argparse
import csv
import os
from pathlib import Path
import shlex
import subprocess
import sys
from decimal import Decimal, InvalidOperation


ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_DIR = Path(__file__).resolve().parent
MONTH = "2026-12"
REQUIRED_BUDGET_COLUMNS = {"month", "category", "amount"}
CSV_MAPPING = (
    "--map-date", "date",
    "--map-amount", "amount",
    "--map-description", "description",
    "--map-category", "category",
    "--map-note", "note",
)


def load_budgets() -> list[tuple[str, str]]:
    """读取并校验示例预算 CSV，返回分类和金额字符串。"""
    csv_path = EXAMPLE_DIR / "budgets.csv"
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = set(reader.fieldnames or ())
        missing_columns = REQUIRED_BUDGET_COLUMNS - fieldnames
        if missing_columns:
            missing = ", ".join(sorted(missing_columns))
            raise ValueError(f"预算 CSV 缺少列：{missing}")

        budgets: list[tuple[str, str]] = []
        for row_number, row in enumerate(reader, start=2):
            month = (row.get("month") or "").strip()
            category = (row.get("category") or "").strip()
            amount = (row.get("amount") or "").strip()
            if month != MONTH:
                raise ValueError(f"预算 CSV 第 {row_number} 行月份应为 {MONTH}：{month!r}")
            if not category:
                raise ValueError(f"预算 CSV 第 {row_number} 行缺少分类")
            try:
                parsed_amount = Decimal(amount)
            except InvalidOperation as error:
                raise ValueError(f"预算 CSV 第 {row_number} 行金额无效：{amount!r}") from error
            if parsed_amount <= 0:
                raise ValueError(f"预算 CSV 第 {row_number} 行金额必须大于零：{amount!r}")
            budgets.append((category, amount))

    if not budgets:
        raise ValueError(f"预算 CSV 没有可用记录：{csv_path}")
    return budgets


def cli_command() -> list[str]:
    configured = os.environ.get("POCKET_LEDGER_CLI", "").strip()
    if configured:
        executable = Path(configured).expanduser()
        if executable.is_file():
            return [str(executable.resolve())]
        return shlex.split(configured)
    return [sys.executable, "-m", "pocket_ledger"]


def reset_database(db_path: Path) -> None:
    if db_path.exists() and not db_path.is_file():
        raise ValueError(f"目标路径不是普通文件：{db_path}")
    for path in (db_path, Path(f"{db_path}-wal"), Path(f"{db_path}-shm")):
        if path.exists():
            path.unlink()


def run_cli(command_prefix: list[str], db_path: Path, *arguments: str) -> str:
    command = [*command_prefix, *arguments, "--db", str(db_path)]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=45)
    if result.stdout:
        print(result.stdout, end="")
    if result.returncode:
        details = result.stderr.strip() or result.stdout.strip() or "命令未返回输出"
        raise RuntimeError(f"正式 CLI 命令失败：{shlex.join(command)}\n{details}")
    if result.stderr:
        print(result.stderr, file=sys.stderr, end="")
    return result.stdout


def seed(db_path: Path, reset: bool = False) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if reset:
        reset_database(db_path)
    elif db_path.exists():
        raise ValueError(f"账本已存在；使用 --reset 明确重建：{db_path}")

    command_prefix = cli_command()
    run_cli(
        command_prefix,
        db_path,
        "import",
        str(EXAMPLE_DIR / "transactions.csv"),
        *CSV_MAPPING,
        "--yes",
    )
    for category, amount in load_budgets():
        run_cli(
            command_prefix,
            db_path,
            "budget",
            "set",
            "--month",
            MONTH,
            "--category",
            category,
            "--amount",
            amount,
        )

    progress = run_cli(command_prefix, db_path, "budget", "list", "--month", MONTH)
    expected_rows = (
        "日用｜预算 500.00 元｜已用 250.00 元｜剩余 250.00 元｜进度 50.0%｜进行中",
        "餐饮｜预算 500.00 元｜已用 400.00 元｜剩余 100.00 元｜进度 80.0%｜接近预算",
        "交通｜预算 300.00 元｜已用 350.00 元｜剩余 -50.00 元｜进度 116.7%｜超支提醒｜超支金额 50.00 元",
    )
    missing = [row for row in expected_rows if row not in progress]
    if missing:
        raise AssertionError("预算进度输出缺少预期内容：\n" + "\n".join(missing))
    print("\n分类月预算示例已准备：日用预算内、餐饮接近预算、交通超支。")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="样例 SQLite 账本路径")
    parser.add_argument("--reset", action="store_true", help="删除目标账本及 SQLite 辅助文件后重建")
    arguments = parser.parse_args()
    try:
        seed(arguments.db.expanduser().resolve(), reset=arguments.reset)
    except (OSError, RuntimeError, ValueError, AssertionError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
