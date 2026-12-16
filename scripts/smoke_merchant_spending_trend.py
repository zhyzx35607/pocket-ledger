#!/usr/bin/env python3
"""用独立安装的 CLI 验证商家净支出排行、日期筛选与退款明细。"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.parse
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _child_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["PYTHONNOUSERSITE"] = "1"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return environment


def _installed_cli(work: Path) -> Path:
    configured_cli = os.environ.get("POCKET_LEDGER_CLI")
    if configured_cli:
        resolved = shutil.which(configured_cli)
        cli = Path(resolved or configured_cli).expanduser().resolve()
        if not cli.is_file() or not os.access(cli, os.X_OK):
            raise SystemExit(f"POCKET_LEDGER_CLI 不是可执行文件：{configured_cli}")
        return cli

    venv = work / "venv"
    subprocess.run(
        [sys.executable, "-m", "venv", str(venv)],
        cwd=work,
        env=_child_environment(),
        check=True,
        timeout=180,
    )
    python = venv / "bin" / "python"
    subprocess.run(
        [str(python), "-m", "pip", "install", "--no-deps", str(ROOT)],
        cwd=work,
        env=_child_environment(),
        check=True,
        timeout=180,
    )
    cli = venv / "bin" / "pocket-ledger"
    require(cli.is_file(), f"安装后找不到 pocket-ledger CLI：{cli}")
    return cli


def _run_cli(cli: Path, db_path: Path, *arguments: str) -> str:
    command = [str(cli), *arguments, "--db", str(db_path)]
    result = subprocess.run(
        command,
        cwd=db_path.parent,
        env=_child_environment(),
        text=True,
        capture_output=True,
        timeout=45,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"CLI 命令失败，退出码 {result.returncode}：{' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result.stdout


def _add_transaction(
    cli: Path,
    db_path: Path,
    day: str,
    description: str,
    amount: str,
    category: str,
) -> int:
    output = _run_cli(
        cli,
        db_path,
        "transaction", "add", "--date", day, "--description", description,
        "--amount", amount, "--category", category,
    )
    match = re.search(r"已记录真实交易 #(\d+)", output)
    require(match is not None, f"无法读取交易编号：\n{output}")
    return int(match.group(1))


def _register_refund(
    cli: Path,
    db_path: Path,
    expense_id: int,
    amount: str,
    day: str,
    description: str,
    pending: bool = False,
) -> None:
    arguments = [
        "transaction", "refund", str(expense_id), "--amount", amount,
        "--date", day, "--description", description, "--yes",
    ]
    if pending:
        arguments.append("--pending")
    _run_cli(cli, db_path, *arguments)


def _seed_ledger(cli: Path, db_path: Path) -> tuple[int, int]:
    january_expense = _add_transaction(
        cli, db_path, "2026-01-03", "青禾超市", "-30.00", "食品"
    )
    february_expense = _add_transaction(
        cli, db_path, "2026-02-02", "青禾超市", "-5.00", "日用"
    )
    _add_transaction(cli, db_path, "2026-02-03", "山野咖啡", "-24.00", "餐饮")
    _register_refund(
        cli, db_path, january_expense, "15.00", "2026-02-05", "青禾到账退款"
    )
    _register_refund(
        cli, db_path, january_expense, "5.00", "2026-02-06", "青禾待退款", pending=True
    )
    return january_expense, february_expense


def _snapshot_database(db_path: Path) -> str:
    uri = f"file:{urllib.parse.quote(str(db_path))}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        snapshot: dict[str, list[list[Any]]] = {}
        for table in tables:
            quoted_table = '"' + table.replace('"', '""') + '"'
            rows = connection.execute(f"SELECT * FROM {quoted_table}").fetchall()
            normalized = [list(row) for row in rows]
            snapshot[table] = sorted(
                normalized,
                key=lambda row: json.dumps(row, ensure_ascii=False, sort_keys=True, default=str),
            )
        return json.dumps(snapshot, ensure_ascii=False, sort_keys=True, default=str)


def _check_ranking(cli: Path, db_path: Path) -> str:
    output = _run_cli(cli, db_path, "transaction", "merchant", "list")
    expected = (
        "商家消费排行（按净支出降序）",
        "1. 山野咖啡｜消费 1 笔｜原始支出 24.00 元｜已到账退款 0.00 元｜净支出 24.00 元｜最近消费 2026-02-03",
        "2. 青禾超市｜消费 2 笔｜原始支出 35.00 元｜已到账退款 15.00 元｜净支出 20.00 元｜最近消费 2026-02-02",
        "合计｜商家 2 家｜消费 3 笔｜原始支出 59.00 元｜已到账退款 15.00 元｜净支出 44.00 元",
    )
    for text in expected:
        require(text in output, f"商家排行缺少 {text!r}：\n{output}")
    require(
        output.index("1. 山野咖啡") < output.index("2. 青禾超市"),
        f"商家未按退款后的净支出排序：\n{output}",
    )
    return output


def _check_original_expense_date_filter(cli: Path, db_path: Path) -> str:
    output = _run_cli(
        cli,
        db_path,
        "transaction", "merchant", "list",
        "--from-date", "2026-01-03", "--to-date", "2026-01-03",
    )
    for text in (
        "统计范围：2026-01-03 至 2026-01-03（按原消费日期，含首尾日期）",
        "1. 青禾超市｜消费 1 笔｜原始支出 30.00 元｜已到账退款 15.00 元｜净支出 15.00 元｜最近消费 2026-01-03",
        "合计｜商家 1 家｜消费 1 笔｜原始支出 30.00 元｜已到账退款 15.00 元｜净支出 15.00 元",
    ):
        require(text in output, f"按原消费日期筛选结果缺少 {text!r}：\n{output}")
    require("山野咖啡" not in output, f"日期筛选包含范围外商家：\n{output}")
    return output


def _check_detail(
    cli: Path,
    db_path: Path,
    january_expense: int,
    february_expense: int,
) -> str:
    output = _run_cli(cli, db_path, "transaction", "merchant", "detail", "青禾超市")
    expected = (
        "商家详情：青禾超市",
        "消费 2 笔｜原始支出 35.00 元｜已到账退款 15.00 元｜净支出 20.00 元｜最近消费 2026-02-02",
        "2026-01｜消费 1 笔｜原始支出 30.00 元｜已到账退款 15.00 元｜净支出 15.00 元",
        "2026-02｜消费 1 笔｜原始支出 5.00 元｜已到账退款 0.00 元｜净支出 5.00 元",
        f"消费 #{february_expense}｜2026-02-02｜青禾超市｜日用｜原始支出 5.00 元｜已到账退款 0.00 元｜净支出 5.00 元",
        f"消费 #{january_expense}｜2026-01-03｜青禾超市｜食品｜原始支出 30.00 元｜已到账退款 15.00 元｜净支出 15.00 元",
        f"2026-02-05｜青禾到账退款｜15.00 元｜关联消费 #{january_expense} 2026-01-03",
    )
    for text in expected:
        require(text in output, f"商家详情缺少 {text!r}：\n{output}")
    require("青禾待退款" not in output, f"待退款错误地进入已到账退款明细：\n{output}")

    filtered = _run_cli(
        cli,
        db_path,
        "transaction", "merchant", "detail", "青禾超市",
        "--from-date", "2026-01-03", "--to-date", "2026-01-03",
    )
    for text in (
        "统计范围：2026-01-03 至 2026-01-03（按原消费日期，含首尾日期）",
        f"消费 #{january_expense}｜2026-01-03｜青禾超市｜食品｜原始支出 30.00 元｜已到账退款 15.00 元｜净支出 15.00 元",
        f"2026-02-05｜青禾到账退款｜15.00 元｜关联消费 #{january_expense} 2026-01-03",
    ):
        require(text in filtered, f"筛选后的消费或退款明细缺少 {text!r}：\n{filtered}")
    require(
        f"消费 #{february_expense}｜" not in filtered,
        f"日期筛选包含原消费日期范围外的消费：\n{filtered}",
    )
    return output


def main() -> None:
    temporary_root = os.environ.get("TMPDIR") or None
    with tempfile.TemporaryDirectory(
        prefix="pocket-ledger-merchant-trend-", dir=temporary_root
    ) as folder:
        work = Path(folder)
        cli = _installed_cli(work)
        db_path = work / "ledger.sqlite3"
        january_expense, february_expense = _seed_ledger(cli, db_path)
        before_cli = _snapshot_database(db_path)

        _check_ranking(cli, db_path)
        _check_original_expense_date_filter(cli, db_path)
        _check_detail(cli, db_path, january_expense, february_expense)

        after_cli = _snapshot_database(db_path)
        require(before_cli == after_cli, "只读商家 CLI 命令修改了账本数据库")

    print("商家支出趋势冒烟通过：净支出排行、原消费日期筛选、已到账退款及消费退款明细均正确。")


if __name__ == "__main__":
    main()
