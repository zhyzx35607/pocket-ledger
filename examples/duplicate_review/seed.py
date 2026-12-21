#!/usr/bin/env python3
"""通过正式 CLI 准备疑似重复交易核对样例账本。"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shlex
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_DIR = Path(__file__).resolve().parent
CSV_MAPPING = (
    "--map-date", "日期",
    "--map-amount", "金额",
    "--map-description", "商户",
    "--map-category", "分类",
    "--map-note", "备注",
)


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


def run_cli(command_prefix: list[str], db_path: Path, *arguments: str) -> None:
    command = [*command_prefix, *arguments, "--db", str(db_path)]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=45)
    if result.stdout:
        print(result.stdout, end="")
    if result.returncode:
        raise RuntimeError(
            f"正式 CLI 命令失败：{shlex.join(command)}\n{result.stderr}"
        )
    if result.stderr:
        print(result.stderr, file=sys.stderr, end="")


def seed(db_path: Path, reset: bool = False) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if reset:
        reset_database(db_path)
    elif db_path.exists():
        raise ValueError(f"账本已存在；使用 --reset 明确重建：{db_path}")

    command_prefix = cli_command()
    mapping = list(CSV_MAPPING)
    run_cli(
        command_prefix,
        db_path,
        "import", str(EXAMPLE_DIR / "transactions.csv"), *mapping, "--yes",
    )
    run_cli(
        command_prefix,
        db_path,
        "import", str(EXAMPLE_DIR / "reimport.csv"), *mapping,
        "--include-duplicates", "--yes",
    )
    run_cli(
        command_prefix,
        db_path,
        "transaction", "add",
        "--date", "2026-12-03",
        "--description", "外币小店",
        "--amount", "-8.00",
        "--category", "购物",
        "--currency", "USD",
        "--note", "美元消费；与人民币记录日期、商户和金额相同",
    )
    print("\n重复核对报告：")
    run_cli(command_prefix, db_path, "transaction", "duplicate-review")
    print("\n样例覆盖：1 组精确重复导入、同日不同金额消费、跨币种同条件记录、单笔交易。")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="样例 SQLite 账本路径")
    parser.add_argument("--reset", action="store_true", help="删除目标账本及 SQLite 辅助文件后重建")
    arguments = parser.parse_args()
    try:
        seed(arguments.db.expanduser().resolve(), reset=arguments.reset)
    except (OSError, RuntimeError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
