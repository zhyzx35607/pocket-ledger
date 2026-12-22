#!/usr/bin/env python3
"""通过正式 CLI 准备并校验月度交易 CSV 导出示例。"""

from __future__ import annotations

import argparse
import codecs
import csv
from decimal import Decimal, InvalidOperation
import os
from pathlib import Path
import shlex
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_DIR = Path(__file__).resolve().parent
MONTH = "2026-12"
CSV_MAPPING = (
    "--map-date", "date",
    "--map-amount", "amount",
    "--map-description", "description",
    "--map-category", "category",
    "--map-note", "note",
)
EXPORT_HEADERS = ["交易编号", "日期", "摘要", "分类", "收支类型", "金额（元）", "币种", "账户", "备注"]


def cli_command() -> list[str]:
    """返回正式 CLI 命令，允许用 POCKET_LEDGER_CLI 指向其他可执行文件。"""
    configured = os.environ.get("POCKET_LEDGER_CLI", "").strip()
    if configured:
        executable = Path(configured).expanduser()
        if executable.is_file():
            return [str(executable.resolve())]
        return shlex.split(configured)
    return [sys.executable, "-m", "pocket_ledger"]


def reset_database(db_path: Path) -> None:
    """删除账本及 SQLite 可能留下的 WAL、共享内存文件。"""
    if db_path.exists() and not db_path.is_file():
        raise ValueError(f"目标路径不是普通文件：{db_path}")
    for path in (db_path, Path(f"{db_path}-wal"), Path(f"{db_path}-shm")):
        if path.exists():
            path.unlink()


def run_cli(command_prefix: list[str], db_path: Path, *arguments: str) -> str:
    """运行正式 CLI，保留完整命令和输出，便于示例失败时排查。"""
    command = [*command_prefix, *arguments, "--db", str(db_path)]
    result = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=45,
    )
    if result.stdout:
        print(result.stdout, end="")
    if result.returncode:
        details = result.stderr.strip() or result.stdout.strip() or "命令未返回输出"
        raise RuntimeError(f"正式 CLI 命令失败：{shlex.join(command)}\n{details}")
    if result.stderr:
        print(result.stderr, file=sys.stderr, end="")
    return result.stdout


def read_export(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    """读取导出文件并确认 UTF-8 BOM、表头和严格 CSV 结构。"""
    raw = path.read_bytes()
    if not raw.startswith(codecs.BOM_UTF8):
        raise AssertionError(f"导出文件缺少 UTF-8 BOM：{path}")
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        headers = list(reader.fieldnames or [])
        rows = list(reader)
    if headers != EXPORT_HEADERS:
        raise AssertionError(f"导出表头不符合预期：{headers!r}")
    if any(None in row for row in rows):
        raise AssertionError(f"导出文件存在列数不一致的记录：{path}")
    return headers, rows


def amount_cents(value: str, context: str) -> int:
    """将 CSV 金额解析为整数分，拒绝超过两位小数的值。"""
    try:
        amount = Decimal(value) * 100
    except InvalidOperation as error:
        raise AssertionError(f"{context}金额无法解析：{value!r}") from error
    if amount != amount.to_integral_value():
        raise AssertionError(f"{context}金额不是整数分：{value!r}")
    return int(amount)


def split_totals(
    rows: list[dict[str, str]], expected_cents_by_currency: dict[str, int], context: str
) -> list[dict[str, str]]:
    """校验末尾的逐币种合计行及明细，并返回交易明细。"""
    summary_index = next((index for index, row in enumerate(rows) if row["摘要"] == "合计"), None)
    if summary_index is None:
        raise AssertionError(f"{context}缺少合计行")
    details = rows[:summary_index]
    total_rows = rows[summary_index:]
    totals_by_currency: dict[str, int] = {}
    for row in total_rows:
        if row["摘要"] != "合计":
            raise AssertionError(f"{context}合计行之后存在交易记录：{row!r}")
        if any(row[field] for field in ("交易编号", "日期", "分类", "收支类型", "账户", "备注")):
            raise AssertionError(f"{context}合计行包含额外字段：{row!r}")
        currency = row["币种"]
        if currency in totals_by_currency:
            raise AssertionError(f"{context}币种 {currency!r} 出现重复合计行")
        totals_by_currency[currency] = amount_cents(row["金额（元）"], f"{context}合计")
    if totals_by_currency != expected_cents_by_currency:
        raise AssertionError(
            f"{context}分币种合计不符：期望 {expected_cents_by_currency!r}，实际 {totals_by_currency!r}"
        )

    detail_totals: dict[str, int] = {}
    for row in details:
        currency = row["币种"]
        detail_totals[currency] = detail_totals.get(currency, 0) + amount_cents(
            row["金额（元）"], f"{context}交易"
        )
    if detail_totals != expected_cents_by_currency and not (
        not details and expected_cents_by_currency == {"": 0}
    ):
        raise AssertionError(
            f"{context}明细金额按币种合计不符：期望 {expected_cents_by_currency!r}，实际 {detail_totals!r}"
        )
    return details


def assert_month_export(path: Path, stdout: str) -> None:
    _, rows = read_export(path)
    details = split_totals(rows, {"CNY": 466030, "USD": -1234}, "月份导出")
    if len(details) != 7:
        raise AssertionError(f"月份导出应有 7 条交易，实际为 {len(details)} 条")
    if f"已导出 {MONTH} 月 7 条交易明细" not in stdout:
        raise AssertionError("月份导出输出未报告 7 条交易明细")
    if any(row["日期"][:7] != MONTH for row in details):
        raise AssertionError("月份导出包含所选月份之外的记录")

    rows_by_description = {row["摘要"]: row for row in details}
    expected_descriptions = {"十二月工资", "社区超市", "打车去车站", "周末晚餐", "公交充值", "药店", "外币网购"}
    if set(rows_by_description) != expected_descriptions:
        raise AssertionError(f"月份导出的摘要不符合预期：{set(rows_by_description)!r}")
    salary = rows_by_description["十二月工资"]
    if (salary["收支类型"], salary["金额（元）"]) != ("收入", "5200.00"):
        raise AssertionError("正数收入未导出为收入及正金额")
    for description in expected_descriptions - {"十二月工资"}:
        row = rows_by_description[description]
        if row["收支类型"] != "支出" or not row["金额（元）"].startswith("-"):
            raise AssertionError(f"负数支出未导出为支出：{description}")
    foreign_purchase = rows_by_description["外币网购"]
    if (foreign_purchase["币种"], foreign_purchase["金额（元）"]) != ("USD", "-12.34"):
        raise AssertionError("非 CNY 交易的币种或金额未正确导出")
    if any(row["币种"] != "CNY" for description, row in rows_by_description.items() if description != "外币网购"):
        raise AssertionError("CNY 交易的币种未正确导出")

    expected_notes = {
        "社区超市": "含咖啡,甜点",
        "打车去车站": '他说"已报销"',
        "周末晚餐": "第一行\n第二行",
    }
    for description, note in expected_notes.items():
        if rows_by_description[description]["备注"] != note:
            raise AssertionError(f"复杂备注未恢复原文：{description}")


def assert_category_export(path: Path, stdout: str) -> None:
    _, rows = read_export(path)
    details = split_totals(rows, {"CNY": -14850}, "日期范围和分类组合导出")
    if len(details) != 2:
        raise AssertionError(f"日期范围和分类组合导出应有 2 条交易，实际为 {len(details)} 条")
    if "已导出 2 条交易明细" not in stdout:
        raise AssertionError("分类导出输出未报告 2 条交易明细")
    descriptions = {row["摘要"] for row in details}
    if descriptions != {"打车去车站", "公交充值"}:
        raise AssertionError(f"分类导出的摘要不符合预期：{descriptions!r}")
    if any(row["分类"] != "交通" or row["收支类型"] != "支出" for row in details):
        raise AssertionError("分类导出包含非交通支出")


def assert_empty_export(path: Path, stdout: str) -> None:
    headers, rows = read_export(path)
    if headers != EXPORT_HEADERS:
        raise AssertionError("空结果导出未保留表头")
    details = split_totals(rows, {"": 0}, "空结果导出")
    if details:
        raise AssertionError(f"空结果导出包含交易记录：{path}")
    if "已导出 0 条交易明细" not in stdout:
        raise AssertionError("空结果导出输出未报告 0 条交易明细")


def seed(db_path: Path, reset: bool = False, output_dir: Path | None = None) -> None:
    """导入脱敏交易、生成三个导出文件并校验导出内容。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if reset:
        reset_database(db_path)
    elif db_path.exists():
        raise ValueError(f"账本已存在；使用 --reset 明确重建：{db_path}")

    destination_dir = output_dir or db_path.parent / "monthly_csv_export-output"
    destination_dir.mkdir(parents=True, exist_ok=True)
    command_prefix = cli_command()
    run_cli(
        command_prefix,
        db_path,
        "import",
        str(EXAMPLE_DIR / "transactions.csv"),
        *CSV_MAPPING,
        "--yes",
    )
    run_cli(
        command_prefix,
        db_path,
        "transaction", "add",
        "--date", "2026-12-21",
        "--description", "外币网购",
        "--category", "购物",
        "--amount", "-12.34",
        "--currency", "USD",
        "--note", "美元样例",
    )

    monthly_path = destination_dir / "monthly.csv"
    category_path = destination_dir / "category.csv"
    empty_path = destination_dir / "empty.csv"
    monthly_stdout = run_cli(
        command_prefix,
        db_path,
        "transaction", "export", str(monthly_path),
        "--month", MONTH,
    )
    category_stdout = run_cli(
        command_prefix,
        db_path,
        "transaction", "export", str(category_path),
        "--from-date", "2026-12-01", "--to-date", "2026-12-31",
        "--category", "交通",
    )
    empty_stdout = run_cli(
        command_prefix,
        db_path,
        "transaction", "export", str(empty_path),
        "--category", "不存在的分类",
    )

    assert_month_export(monthly_path, monthly_stdout)
    assert_category_export(category_path, category_stdout)
    assert_empty_export(empty_path, empty_stdout)
    print(f"\n月度 CSV 导出示例已校验：{destination_dir}")
    print(f"- {monthly_path}")
    print(f"- {category_path}")
    print(f"- {empty_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="样例 SQLite 账本路径")
    parser.add_argument("--reset", action="store_true", help="删除目标账本及 SQLite 辅助文件后重建")
    parser.add_argument(
        "--output-dir", type=Path,
        help="导出 CSV 目录；默认使用账本所在目录下的 monthly_csv_export-output",
    )
    arguments = parser.parse_args()
    try:
        db_path = arguments.db.expanduser().resolve()
        output_dir = arguments.output_dir.expanduser().resolve() if arguments.output_dir else None
        seed(db_path, reset=arguments.reset, output_dir=output_dir)
    except (OSError, RuntimeError, ValueError, AssertionError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
