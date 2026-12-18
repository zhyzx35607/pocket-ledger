#!/usr/bin/env python3
"""用独立安装的 CLI 验证跨月净支出变化、分类明细和只读行为。"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
BASE_MONTH = "2025-04"
COMPARISON_MONTH = "2025-05"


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


def _add_expense(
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


def _snapshot_database(db_path: Path) -> str:
    with sqlite3.connect(db_path) as connection:
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        snapshot: dict[str, list[list[Any]]] = {}
        for table in tables:
            quoted_table = '"' + table.replace('"', '""') + '"'
            rows = connection.execute(f"SELECT * FROM {quoted_table}").fetchall()
            normalized = [list(row) for row in rows]
            snapshot[table] = sorted(
                normalized,
                key=lambda row: json.dumps(
                    row, ensure_ascii=False, sort_keys=True, default=str
                ),
            )
        return json.dumps(snapshot, ensure_ascii=False, sort_keys=True, default=str)


def _seed_ledger(cli: Path, db_path: Path) -> int:
    split_id = _add_expense(
        cli, db_path, f"{BASE_MONTH}-15", "跨月拆分消费", "-1000", "临时分类"
    )
    _run_cli(
        cli,
        db_path,
        "split-set", str(split_id), "--item", "餐饮=800", "--item", "杂货=200", "--yes",
    )
    _run_cli(
        cli,
        db_path,
        "transaction", "refund", str(split_id), "--amount", "100",
        "--date", f"{COMPARISON_MONTH}-01", "--description", "次月到账拆分退款",
        "--item", "餐饮=80", "--item", "杂货=20", "--yes",
    )
    _add_expense(cli, db_path, f"{BASE_MONTH}-20", "基准月餐饮消费", "-80", "餐饮")
    _add_expense(cli, db_path, f"{COMPARISON_MONTH}-10", "对比月餐饮消费", "-600", "餐饮")
    _add_expense(cli, db_path, f"{COMPARISON_MONTH}-11", "新增分类消费", "-50", "新增分类")

    # 月首与月末都应计入，前后相邻月份同类交易应排除。
    _add_expense(cli, db_path, f"{BASE_MONTH}-01", "基准月月初", "-10", "日期边界")
    _add_expense(cli, db_path, f"{BASE_MONTH}-30", "基准月月末", "-15", "日期边界")
    _add_expense(cli, db_path, f"{COMPARISON_MONTH}-01", "对比月月初", "-20", "日期边界")
    _add_expense(cli, db_path, f"{COMPARISON_MONTH}-31", "对比月月末", "-30", "日期边界")
    _add_expense(cli, db_path, "2025-03-31", "基准月之前边界外", "-40", "日期边界")
    _add_expense(cli, db_path, "2025-06-01", "对比月之后边界外", "-50", "日期边界")
    return split_id


def _check_comparison(cli: Path, db_path: Path) -> None:
    output = _run_cli(
        cli,
        db_path,
        "transaction", "compare-months", "--months", BASE_MONTH, COMPARISON_MONTH,
    )
    expected_rows = (
        f"月度分类净支出对比（按原消费月份）：{BASE_MONTH} → {COMPARISON_MONTH}",
        "总计 | 1,005.00 元 | 700.00 元 | 减少 305.00 元 | 下降 30.3%",
        "日期边界 | 25.00 元 | 50.00 元 | 增加 25.00 元 | 上升 100.0%",
        "餐饮 | 800.00 元 | 600.00 元 | 减少 200.00 元 | 下降 25.0%",
        "杂货 | 180.00 元 | 0.00 元 | 减少 180.00 元 | 下降 100.0%",
        "新增分类 | 0.00 元 | 50.00 元 | 增加 50.00 元 | 新增支出",
        f"月份状态：{BASE_MONTH} 已结束；{COMPARISON_MONTH} 已结束。",
        "已到账退款按原消费月份抵扣一次",
        "拆分交易按拆分分类计入",
        "此命令只读，不修改账本",
    )
    for expected in expected_rows:
        require(expected in output, f"月度对比输出缺少 {expected!r}：\n{output}")
    require(
        "基准月之前边界外" not in output and "对比月之后边界外" not in output,
        f"月度汇总意外显示了边界外交易：\n{output}",
    )

    boundary_detail = _run_cli(
        cli,
        db_path,
        "transaction", "compare-months", "--months", BASE_MONTH, COMPARISON_MONTH,
        "--category", "日期边界",
    )
    for expected in (
        f"{BASE_MONTH}（基准月）｜分类净支出 25.00 元",
        f"{BASE_MONTH}-01｜基准月月初｜原支出 10.00 元",
        f"{BASE_MONTH}-30｜基准月月末｜原支出 15.00 元",
        f"{COMPARISON_MONTH}（对比月）｜分类净支出 50.00 元",
        f"{COMPARISON_MONTH}-01｜对比月月初｜原支出 20.00 元",
        f"{COMPARISON_MONTH}-31｜对比月月末｜原支出 30.00 元",
    ):
        require(expected in boundary_detail, f"月度边界明细缺少 {expected!r}：\n{boundary_detail}")
    require(
        "基准月之前边界外" not in boundary_detail
        and "对比月之后边界外" not in boundary_detail,
        f"月度分类明细包含边界外交易：\n{boundary_detail}",
    )

    detail = _run_cli(
        cli,
        db_path,
        "transaction", "compare-months", "--months", BASE_MONTH, COMPARISON_MONTH,
        "--category", "餐饮",
    )
    for expected in (
        "分类明细：餐饮",
        f"{BASE_MONTH}（基准月）｜分类净支出 800.00 元",
        "跨月拆分消费｜原支出 800.00 元｜退款抵扣 80.00 元｜分类净贡献 720.00 元",
        f"{COMPARISON_MONTH}-01｜次月到账拆分退款｜80.00 元",
        "基准月餐饮消费｜原支出 80.00 元｜退款抵扣 0.00 元｜分类净贡献 80.00 元",
        f"{COMPARISON_MONTH}（对比月）｜分类净支出 600.00 元",
        "对比月餐饮消费｜原支出 600.00 元｜退款抵扣 0.00 元｜分类净贡献 600.00 元",
    ):
        require(expected in detail, f"分类明细缺少 {expected!r}：\n{detail}")

    empty = _run_cli(
        cli,
        db_path,
        "transaction", "compare-months", "--months", "2000-01", "2000-02",
    )
    require(
        "总计 | 0.00 元 | 0.00 元 | 无变化 | 无变化" in empty,
        f"空月份对比结果不正确：\n{empty}",
    )
    require(
        "月份状态：2000-01 已结束；2000-02 已结束。" in empty,
        f"空月份状态不正确：\n{empty}",
    )
    require(
        "所选月份均无净分类支出。" in empty,
        f"已有交易的空月份未明确说明无分类支出：\n{empty}",
    )


def _check_empty_ledger(cli: Path, db_path: Path) -> None:
    output = _run_cli(
        cli,
        db_path,
        "transaction", "compare-months", "--months", "2000-01", "2000-02",
    )
    require(
        "账本暂无交易记录，所选月份没有分类支出可对比。" in output,
        f"空账本没有明确说明：\n{output}",
    )
    require(
        "总计 | 0.00 元 | 0.00 元 | 无变化 | 无变化" in output,
        f"空账本总计不正确：\n{output}",
    )


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="monthly-spending-changes-") as directory:
        work = Path(directory)
        cli = _installed_cli(work)
        _check_empty_ledger(cli, work / "empty-ledger.sqlite3")
        db_path = work / "ledger.sqlite3"
        split_id = _seed_ledger(cli, db_path)

        with sqlite3.connect(db_path) as connection:
            original = connection.execute(
                "SELECT date, description, amount_cents, category FROM transactions WHERE id = ?",
                (split_id,),
            ).fetchone()
        require(
            original == (f"{BASE_MONTH}-15", "跨月拆分消费", -100000, "临时分类"),
            f"创建跨月退款后原交易内容发生变化：{original}",
        )

        before = _snapshot_database(db_path)
        _check_comparison(cli, db_path)
        after = _snapshot_database(db_path)
        require(before == after, "月度消费变化查询修改了交易、退款关联、拆分或账本数据")

    print("月度消费变化冒烟通过：总额、分类差额、跨月退款明细、月度边界和只读行为均正确。")


if __name__ == "__main__":
    main()
