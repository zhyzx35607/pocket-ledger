#!/usr/bin/env python3
"""用真实 CLI 冒烟验证按日期和分类筛选交易 CSV 导出。"""

from __future__ import annotations

import csv
from decimal import Decimal
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
HEADERS = ["交易编号", "日期", "摘要", "分类", "收支类型", "金额（元）", "币种", "账户", "备注"]
TOTAL_DESCRIPTION = "合计"


def run_cli(
    db_path: Path,
    *arguments: str | Path,
    trace: list[str] | None = None,
) -> str:
    command = [
        sys.executable,
        "-m",
        "pocket_ledger",
        *(str(argument) for argument in arguments),
        "--db",
        str(db_path),
    ]
    if trace is not None:
        trace.append(shlex.join(command))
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
    currency: str = "CNY",
    trace: list[str] | None = None,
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
        "--currency",
        currency,
        trace=trace,
    )


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        return reader.fieldnames or [], list(reader)


def assert_csv_export(
    path: Path,
    expected: dict[str, tuple[str, str, str, str, str, str]],
    expected_totals: dict[str, str],
) -> None:
    headers, rows = read_csv(path)
    if headers != HEADERS:
        raise AssertionError(f"CSV 表头不符：{headers!r}")
    if path.read_bytes()[:3] != b"\xef\xbb\xbf":
        raise AssertionError("CSV 缺少 UTF-8 BOM")
    transaction_rows = rows[:len(expected)]
    total_rows = rows[len(expected):]
    expected_total_rows = [
        {
            "交易编号": "",
            "日期": "",
            "摘要": TOTAL_DESCRIPTION,
            "分类": "",
            "收支类型": "",
            "金额（元）": amount,
            "币种": currency,
            "账户": "",
            "备注": "",
        }
        for currency, amount in sorted(expected_totals.items())
    ]
    if not expected_total_rows:
        expected_total_rows = [{
            "交易编号": "",
            "日期": "",
            "摘要": TOTAL_DESCRIPTION,
            "分类": "",
            "收支类型": "",
            "金额（元）": "0.00",
            "币种": "",
            "账户": "",
            "备注": "",
        }]
    if total_rows != expected_total_rows:
        raise AssertionError(
            f"CSV 分币种合计行不符：期望 {expected_total_rows!r}，实际 {total_rows!r}"
        )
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
            row["币种"],
            row["备注"],
        )
        if actual_fields != expected_fields or not row["交易编号"].isdigit():
            raise AssertionError(f"交易 {description!r} 的 CSV 字段不符：{row!r}")

    actual_totals = {
        currency: format_cents(sum(
            money_to_cents(row["金额（元）"])
            for row in transaction_rows
            if row["币种"] == currency
        ))
        for currency in expected_totals
    }
    if actual_totals != expected_totals:
        raise AssertionError(
            f"CSV 交易金额未按币种正确合计：期望 {expected_totals!r}，实际 {actual_totals!r}"
        )


def money_to_cents(value: str) -> int:
    return int(Decimal(value) * 100)


def format_cents(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    absolute_cents = abs(cents)
    return f"{sign}{absolute_cents // 100}.{absolute_cents % 100:02d}"


def assert_database_unchanged(db_path: Path, before: bytes, context: str) -> None:
    if db_path.read_bytes() != before:
        raise AssertionError(f"{context}改变了账本文件内容")


def print_evidence(
    cli_trace: list[str],
    filtered_output: str,
    filtered_csv: Path,
    empty_output: str,
    empty_csv: Path,
) -> None:
    print("\n验证证据：临时账本由正式 pocket_ledger CLI 写入并导出。")
    for command in cli_trace:
        print(f"$ {command}")
    print("\n日期范围 + 分类筛选 CLI 输出：")
    print(filtered_output.strip())
    print("日期范围 + 分类筛选 CSV（去掉 UTF-8 BOM 后的原文）：")
    print(filtered_csv.read_text(encoding="utf-8-sig").rstrip())
    print("\n空分类筛选 CLI 输出：")
    print(empty_output.strip())
    print("空分类筛选 CSV（去掉 UTF-8 BOM 后的原文）：")
    print(empty_csv.read_text(encoding="utf-8-sig").rstrip())


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="transaction-csv-export-") as folder:
        work = Path(folder)
        db_path = work / "账本.sqlite3"
        cli_trace: list[str] = []
        add_transaction(
            db_path, "2026-05-01", "期初咖啡", "-12.34", "餐饮", "筛选起始日", trace=cli_trace
        )
        add_transaction(
            db_path, "2026-05-15", "期末午餐", "-28.00", "餐饮", "筛选结束日", trace=cli_trace
        )
        add_transaction(db_path, "2026-05-10", "日期内交通", "-3.50", "交通", trace=cli_trace)
        add_transaction(
            db_path, "2026-05-12", "外币午餐", "-10.00", "餐饮", currency="USD", trace=cli_trace
        )
        add_transaction(db_path, "2026-04-30", "日期前餐饮", "-8.00", "餐饮", trace=cli_trace)
        add_transaction(db_path, "2026-05-16", "日期后餐饮", "-19.00", "餐饮", trace=cli_trace)
        database_snapshot = db_path.read_bytes()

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
            trace=cli_trace,
        )
        if "已导出 3 条交易明细（日期：2026-05-01 至 2026-05-15；类别：餐饮）至 " not in output:
            raise AssertionError(f"筛选导出数量不符：\n{output}")
        assert_csv_export(
            destination,
            {
                "期初咖啡": ("2026-05-01", "餐饮", "支出", "-12.34", "CNY", "筛选起始日"),
                "外币午餐": ("2026-05-12", "餐饮", "支出", "-10.00", "USD", ""),
                "期末午餐": ("2026-05-15", "餐饮", "支出", "-28.00", "CNY", "筛选结束日"),
            },
            {"CNY": "-40.34", "USD": "-10.00"},
        )
        assert_database_unchanged(db_path, database_snapshot, "日期范围和分类筛选导出")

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
            trace=cli_trace,
        )
        if "已导出 0 条交易明细（日期：2026-05-01 至 2026-05-15；类别：不存在的分类）至 " not in empty_output:
            raise AssertionError(f"空筛选导出数量不符：\n{empty_output}")
        if "未找到符合筛选条件的交易。" not in empty_output:
            raise AssertionError(f"空筛选提示缺少无匹配交易说明：\n{empty_output}")
        assert_csv_export(empty_destination, {}, {})
        assert_database_unchanged(db_path, database_snapshot, "空结果导出")
        print_evidence(cli_trace, output, destination, empty_output, empty_destination)

    print(
        "交易 CSV 导出冒烟通过：筛选边界、分类集合、字段/BOM、分币种合计、"
        "空结果和只读快照断言均保留并通过。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
