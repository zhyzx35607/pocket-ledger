#!/usr/bin/env python3
"""用真实 CLI 冒烟验证按日期和分类筛选交易 CSV 导出。"""

from __future__ import annotations

import csv
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
HEADERS = ["交易编号", "日期", "摘要", "分类", "收支类型", "金额（元）", "账户", "备注"]


def run_cli(db_path: Path, *arguments: str | Path) -> str:
    command = [
        sys.executable,
        "-m",
        "pocket_ledger",
        *(str(argument) for argument in arguments),
        "--db",
        str(db_path),
    ]
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(ROOT) + os.pathsep + environment.get("PYTHONPATH", "")
    result = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        text=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=30,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"CLI 退出码为 {result.returncode}：{' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result.stdout


def add_transaction(
    db_path: Path,
    tx_date: str,
    description: str,
    amount: str,
    category: str,
    note: str = "",
) -> None:
    run_cli(
        db_path,
        "transaction",
        "add",
        "--date",
        tx_date,
        "--description",
        description,
        "--amount",
        amount,
        "--category",
        category,
        "--note",
        note,
    )


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        return reader.fieldnames or [], list(reader)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="transaction-csv-export-") as folder:
        work = Path(folder)
        db_path = work / "账本.sqlite3"
        add_transaction(db_path, "2026-05-01", "期初咖啡", "-12.34", "餐饮", "筛选起始日")
        add_transaction(db_path, "2026-05-15", "期末午餐", "-28.00", "餐饮", "筛选结束日")
        add_transaction(db_path, "2026-05-10", "日期内交通", "-3.50", "交通")
        add_transaction(db_path, "2026-04-30", "日期前餐饮", "-8.00", "餐饮")
        add_transaction(db_path, "2026-05-16", "日期后餐饮", "-19.00", "餐饮")

        destination = work / "餐饮筛选.csv"
        output = run_cli(
            db_path,
            "transaction",
            "export",
            str(destination),
            "--from-date",
            "2026-05-01",
            "--to-date",
            "2026-05-15",
            "--category",
            "餐饮",
        )
        if "已导出 2 条交易明细" not in output:
            raise AssertionError(f"筛选导出数量不符：\n{output}")
        headers, rows = read_csv(destination)
        if headers != HEADERS or len(rows) != 2:
            raise AssertionError(f"筛选 CSV 表头或交易数量不符：{headers!r}，{rows!r}")
        rows_by_description = {row["摘要"]: row for row in rows}
        expected = {
            "期初咖啡": ("2026-05-01", "餐饮", "支出", "-12.34", "筛选起始日"),
            "期末午餐": ("2026-05-15", "餐饮", "支出", "-28.00", "筛选结束日"),
        }
        if set(rows_by_description) != set(expected):
            raise AssertionError(f"日期或分类筛选混入/漏掉交易：{rows!r}")
        for description, fields in expected.items():
            row = rows_by_description[description]
            actual = (
                row["日期"],
                row["分类"],
                row["收支类型"],
                row["金额（元）"],
                row["备注"],
            )
            if actual != fields or not row["交易编号"]:
                raise AssertionError(f"交易 {description!r} 的 CSV 字段不符：{row!r}")

        empty_destination = work / "空结果.csv"
        empty_output = run_cli(
            db_path,
            "transaction",
            "export",
            str(empty_destination),
            "--from-date",
            "2026-05-01",
            "--to-date",
            "2026-05-15",
            "--category",
            "不存在的分类",
        )
        if "已导出 0 条交易明细" not in empty_output:
            raise AssertionError(f"空筛选导出数量不符：\n{empty_output}")
        empty_headers, empty_rows = read_csv(empty_destination)
        if empty_headers != HEADERS or empty_rows:
            raise AssertionError(f"空结果 CSV 应保留表头且无数据行：{empty_headers!r}，{empty_rows!r}")

    print("交易 CSV 导出冒烟通过：日期边界、分类筛选及空结果表头均正确。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
