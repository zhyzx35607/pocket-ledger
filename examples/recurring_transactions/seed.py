#!/usr/bin/env python3
"""通过正式 CLI 创建固定支出和固定收入示例账本。"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shlex
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
MONTH = "2026-12"
EXPENSE = {
    "name": "合成房租",
    "amount": "128.50",
    "due": f"{MONTH}-15",
    "category": "住房",
}
INCOME = {
    "name": "合成工资",
    "amount": "3200.00",
    "due": f"{MONTH}-20",
    "category": "工资",
}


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


def seed(db_path: Path, reset: bool = False) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if reset:
        reset_database(db_path)
    elif db_path.exists():
        raise ValueError(f"账本已存在；使用 --reset 明确重建：{db_path}")

    command_prefix = cli_command()
    environment = os.environ.copy()
    if not os.environ.get("POCKET_LEDGER_CLI", "").strip():
        environment["PYTHONPATH"] = str(ROOT) + os.pathsep + environment.get("PYTHONPATH", "")

    def run_cli(*arguments: str) -> str:
        command = [*command_prefix, *arguments, "--db", str(db_path)]
        result = subprocess.run(
            command,
            cwd=ROOT,
            env=environment,
            text=True,
            capture_output=True,
            timeout=45,
        )
        if result.stdout:
            print(result.stdout, end="")
        if result.stderr:
            print(result.stderr, file=sys.stderr, end="")
        if result.returncode:
            details = result.stderr.strip() or result.stdout.strip() or "命令未返回输出"
            raise RuntimeError(f"正式 CLI 命令失败：{shlex.join(command)}\n{details}")
        return result.stdout

    run_cli(
        "bill",
        "add",
        "--name",
        EXPENSE["name"],
        "--amount",
        EXPENSE["amount"],
        "--cadence",
        "monthly",
        "--next-due",
        EXPENSE["due"],
        "--category",
        EXPENSE["category"],
    )
    run_cli(
        "bill",
        "add",
        "--name",
        INCOME["name"],
        "--amount",
        INCOME["amount"],
        "--kind",
        "income",
        "--cadence",
        "monthly",
        "--next-due",
        INCOME["due"],
        "--category",
        INCOME["category"],
    )

    listing = run_cli("bill", "list")
    expected_rows = (
        f"#1 {EXPENSE['name']}｜支出 {EXPENSE['amount']} 元｜每月｜下次 {EXPENSE['due']}｜进行中",
        f"#2 {INCOME['name']}｜收入 3,200.00 元｜每月｜下次 {INCOME['due']}｜进行中",
    )
    missing = [row for row in expected_rows if row not in listing]
    if missing:
        raise AssertionError("固定收支样例列表缺少预期内容：\n" + "\n".join(missing))
    print("\n固定收支示例已准备：合成房租支出与合成工资收入。")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="样例 SQLite 账本路径")
    parser.add_argument("--reset", action="store_true", help="删除目标账本及 SQLite 辅助文件后重建")
    arguments = parser.parse_args()
    try:
        seed(arguments.db.expanduser().resolve(), reset=arguments.reset)
    except (OSError, RuntimeError, ValueError, AssertionError) as error:
        print(f"固定收支示例创建失败：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
