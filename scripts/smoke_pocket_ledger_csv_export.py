#!/usr/bin/env python3
"""用真实 CLI 冒烟验证交易 CSV 导出的筛选、格式和只读行为。"""

from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
HEADERS = ["交易编号", "日期", "摘要", "分类", "收支类型", "金额（元）", "币种", "账户", "备注"]
TOTAL_DESCRIPTION = "合计"


def run_cli(db_path: Path, *arguments: str | Path) -> str:
    """运行真实口袋账本 CLI，并在命令失败时给出完整诊断。"""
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


def money_to_cents(value: str) -> int:
    """将 CSV 中的两位小数金额精确转换为整数分。"""
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise AssertionError(f"CSV 金额无法解析为数字：{value!r}") from error
    cents = amount * 100
    if not amount.is_finite() or cents != cents.to_integral_value():
        raise AssertionError(f"CSV 金额不是有效的两位小数：{value!r}")
    return int(cents)


def format_cents(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    absolute_cents = abs(cents)
    return f"{sign}{absolute_cents // 100}.{absolute_cents % 100:02d}"


def split_total_row(rows: list[dict[str, str]], expected_total_cents: int) -> list[dict[str, str]]:
    if not rows:
        raise AssertionError("CSV 缺少末尾合计行")

    total_row = rows[-1]
    expected_currency = "CNY" if len(rows) > 1 else ""
    expected_total_row = {
        "交易编号": "",
        "日期": "",
        "摘要": TOTAL_DESCRIPTION,
        "分类": "",
        "收支类型": "",
        "金额（元）": format_cents(expected_total_cents),
        "币种": expected_currency,
        "账户": "",
        "备注": "",
    }
    if total_row != expected_total_row:
        raise AssertionError(f"CSV 末尾合计行不符：期望 {expected_total_row!r}，实际 {total_row!r}")
    return rows[:-1]


def assert_export_csv(
    path: Path,
    expected: dict[str, tuple[str, str, str, str, str, str]],
    expected_total_cents: int,
) -> None:
    headers, rows = read_csv(path)
    if headers != HEADERS:
        raise AssertionError(f"CSV 表头不符：{headers!r}")
    if path.read_bytes()[:3] != b"\xef\xbb\xbf":
        raise AssertionError("CSV 缺少 UTF-8 BOM")
    transaction_rows = split_total_row(rows, expected_total_cents)
    if len(transaction_rows) != len(expected):
        raise AssertionError(
            f"CSV 交易数量不符：期望 {len(expected)}，实际 {len(transaction_rows)}，内容 {transaction_rows!r}"
        )

    rows_by_description = {row["摘要"]: row for row in transaction_rows}
    if set(rows_by_description) != set(expected):
        raise AssertionError(f"CSV 交易集合不符：期望 {set(expected)!r}，实际 {set(rows_by_description)!r}")
    for description, expected_fields in expected.items():
        row = rows_by_description[description]
        actual_fields = (
            row["日期"],
            row["分类"],
            row["收支类型"],
            row["金额（元）"],
            row["账户"],
            row["备注"],
        )
        if actual_fields != expected_fields:
            raise AssertionError(f"交易 {description!r} 的 CSV 字段不符：{row!r}")
        if row["币种"] != "CNY":
            raise AssertionError(f"交易 {description!r} 的币种不符：{row!r}")
        if not row["交易编号"].isdigit():
            raise AssertionError(f"交易 {description!r} 缺少有效交易编号：{row!r}")

    actual_total_cents = sum(money_to_cents(row["金额（元）"]) for row in transaction_rows)
    if actual_total_cents != expected_total_cents:
        raise AssertionError(
            f"CSV 金额合计不符：期望 {expected_total_cents} 分，实际 {actual_total_cents} 分"
        )


def assert_empty_export(path: Path) -> None:
    headers, rows = read_csv(path)
    if headers != HEADERS:
        raise AssertionError(f"空结果 CSV 表头不符：{headers!r}")
    transaction_rows = split_total_row(rows, 0)
    if transaction_rows:
        raise AssertionError(f"空结果 CSV 不应包含交易明细：{transaction_rows!r}")
    if path.read_bytes()[:3] != b"\xef\xbb\xbf":
        raise AssertionError("空结果 CSV 缺少 UTF-8 BOM")


def assert_database_unchanged(db_path: Path, before: bytes, context: str) -> None:
    after = db_path.read_bytes()
    if after != before:
        raise AssertionError(f"{context}改变了账本文件内容")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pocket-ledger-csv-export-") as folder:
        work = Path(folder)
        db_path = work / "账本.sqlite3"

        add_transaction(db_path, "2026-05-01", "五月工资", "3500.00", "收入", "月度收入")
        add_transaction(db_path, "2026-05-01", "边界早餐", "-12.34", "餐饮", "开始边界,含逗号")
        add_transaction(db_path, "2026-05-15", "五月补贴", "123.45", "补贴", "收入分类")
        add_transaction(db_path, "2026-05-15", "公交", "-3.50", "交通")
        add_transaction(db_path, "2026-05-20", "五月购物", "-45.67", "购物")
        add_transaction(db_path, "2026-05-31", "边界晚餐", "-28.00", "餐饮", "结束边界\n已核对")
        add_transaction(db_path, "2026-04-30", "上月餐饮", "-8.00", "餐饮")
        add_transaction(db_path, "2026-06-01", "下月补贴", "200.00", "补贴")
        database_snapshot = db_path.read_bytes()

        may_rows = {
            "五月工资": ("2026-05-01", "收入", "收入", "3500.00", "", "月度收入"),
            "边界早餐": ("2026-05-01", "餐饮", "支出", "-12.34", "", "开始边界,含逗号"),
            "五月补贴": ("2026-05-15", "补贴", "收入", "123.45", "", "收入分类"),
            "公交": ("2026-05-15", "交通", "支出", "-3.50", "", ""),
            "五月购物": ("2026-05-20", "购物", "支出", "-45.67", "", ""),
            "边界晚餐": ("2026-05-31", "餐饮", "支出", "-28.00", "", "结束边界\n已核对"),
        }
        month_destination = work / "2026-05.csv"
        month_output = run_cli(
            db_path,
            "transaction",
            "export",
            month_destination,
            "--month",
            "2026-05",
        )
        if "已导出 2026-05 月 6 条交易明细至 " not in month_output:
            raise AssertionError(f"月份导出数量或提示不符：\n{month_output}")
        assert_export_csv(month_destination, may_rows, 353394)
        assert_database_unchanged(db_path, database_snapshot, "月份导出")

        boundary_destination = work / "餐饮边界.csv"
        boundary_output = run_cli(
            db_path,
            "transaction",
            "export",
            boundary_destination,
            "--from-date",
            "2026-05-01",
            "--to-date",
            "2026-05-31",
            "--category",
            "餐饮",
        )
        if "已导出 2 条交易明细（日期：2026-05-01 至 2026-05-31；类别：餐饮）至 " not in boundary_output:
            raise AssertionError(f"日期范围和分类筛选数量不符：\n{boundary_output}")
        assert_export_csv(
            boundary_destination,
            {
                "边界早餐": ("2026-05-01", "餐饮", "支出", "-12.34", "", "开始边界,含逗号"),
                "边界晚餐": ("2026-05-31", "餐饮", "支出", "-28.00", "", "结束边界\n已核对"),
            },
            -4034,
        )
        assert_database_unchanged(db_path, database_snapshot, "日期范围和分类筛选导出")

        subsidy_destination = work / "五月补贴.csv"
        subsidy_output = run_cli(
            db_path,
            "transaction",
            "export",
            subsidy_destination,
            "--month",
            "2026-05",
            "--category",
            "补贴",
        )
        if "已导出 2026-05 月 1 条交易明细至 " not in subsidy_output:
            raise AssertionError(f"月份和分类组合筛选数量不符：\n{subsidy_output}")
        assert_export_csv(
            subsidy_destination,
            {"五月补贴": ("2026-05-15", "补贴", "收入", "123.45", "", "收入分类")},
            12345,
        )
        assert_database_unchanged(db_path, database_snapshot, "月份和分类组合筛选导出")

        empty_category_destination = work / "不存在分类.csv"
        empty_category_output = run_cli(
            db_path,
            "transaction",
            "export",
            empty_category_destination,
            "--category",
            "不存在的分类",
        )
        if "已导出 0 条交易明细（类别：不存在的分类）至 " not in empty_category_output:
            raise AssertionError(f"不存在分类的空结果提示不符：\n{empty_category_output}")
        assert_empty_export(empty_category_destination)
        assert_database_unchanged(db_path, database_snapshot, "不存在分类的空结果导出")

        empty_month_destination = work / "不存在月份.csv"
        empty_month_output = run_cli(
            db_path,
            "transaction",
            "export",
            empty_month_destination,
            "--month",
            "2026-07",
        )
        if "已导出 2026-07 月 0 条交易明细至 " not in empty_month_output:
            raise AssertionError(f"不存在月份的空结果提示不符：\n{empty_month_output}")
        assert_empty_export(empty_month_destination)
        assert_database_unchanged(db_path, database_snapshot, "不存在月份的空结果导出")

    print("口袋账本交易 CSV 导出冒烟通过：月份、日期范围、分类筛选、金额格式和只读行为均正确。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
