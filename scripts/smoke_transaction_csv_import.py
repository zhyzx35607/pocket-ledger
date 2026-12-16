#!/usr/bin/env python3
"""用真实 CLI 冒烟验证 CSV 预览、导入、去重与持久化。"""

from __future__ import annotations

import csv
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
MAPPING_FLAGS = (
    "--map-date", "账单日期",
    "--map-description", "收款方或商户",
    "--map-amount", "收支数额",
)
FINAL_MAPPING_FLAGS = (
    "--map-category", "自定义分类",
    "--map-note", "自定义备注",
)
SAVED_MAPPING = "CSV 冒烟字段映射"
EXPECTED_TRANSACTIONS = {
    "巷口咖啡": ("2026-12-02", "餐饮"),
    "地铁通勤": ("2026-12-03", "交通"),
    "薪资入账": ("2026-12-05", "工资"),
    "超市采购": ("2026-12-06", "购物"),
}


def create_csv(path: Path) -> None:
    rows = [
        ("2026-12-02", "巷口咖啡", "-28.50", "餐饮", "咖啡账单备注"),
        ("2026-12-03", "地铁通勤", "-6.00", "交通", "通勤账单备注"),
        ("2026-12-05", "薪资入账", "8600.00", "工资", "月薪备注"),
        ("2026-12-06", "超市采购", "-128.40", "购物", "采购备注"),
        ("无效日期", "示例错误行", "-12.34", "其他", "失败行备注"),
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as csv_file:
        writer = csv.writer(csv_file)
        writer.writerow(("账单日期", "收款方或商户", "收支数额", "自定义分类", "自定义备注"))
        writer.writerows(rows)


def run_cli(
    env: dict[str, str], *arguments: str | Path, expected_returncode: int = 0,
) -> str:
    command = [sys.executable, "-m", "pocket_ledger", *(str(arg) for arg in arguments)]
    result = subprocess.run(
        command,
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=30,
    )
    if result.returncode != expected_returncode:
        raise AssertionError(
            f"命令退出码为 {result.returncode}，预期 {expected_returncode}："
            f"{' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result.stdout


def assert_output_contains(output: str, *expected: str) -> None:
    missing = [item for item in expected if item not in output]
    if missing:
        raise AssertionError(f"CLI 输出缺少 {missing!r}：\n{output}")


def assert_transactions(output: str, expected_occurrences: int = 1) -> None:
    lines = [line for line in output.splitlines() if line.strip()]
    expected_count = len(EXPECTED_TRANSACTIONS) * expected_occurrences
    if len(lines) != expected_count:
        raise AssertionError(f"应有 {expected_count} 笔已持久化交易，实际输出 {len(lines)} 行：\n{output}")
    for description, (tx_date, category) in EXPECTED_TRANSACTIONS.items():
        matches = [line for line in lines if description in line]
        if len(matches) != expected_occurrences or any(
            tx_date not in line or category not in line for line in matches
        ):
            raise AssertionError(f"交易 {description!r} 缺失或字段不符：\n{output}")


def main() -> int:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")

    with tempfile.TemporaryDirectory(prefix="smoke-csv-import-") as folder:
        temp_path = Path(folder)
        db_path = temp_path / "ledger.sqlite3"
        csv_path = temp_path / "bank-statement.csv"
        failed_rows_path = temp_path / "failed-rows.csv"
        create_csv(csv_path)
        import_args = ("import", csv_path, "--db", db_path)

        help_output = run_cli(env, "import", "--help")
        assert_output_contains(help_output, "--include-duplicates")

        preview = run_cli(env, *import_args, *MAPPING_FLAGS, "--preview-only")
        assert_output_contains(
            preview,
            "日期=账单日期",
            "金额=收支数额",
            "商户/摘要=收款方或商户",
            "分类=未映射",
            "备注=未映射",
            "巷口咖啡",
            "日期格式无效",
            "预览：可导入 4 笔，疑似重复 0 笔，失败 1 行",
            "预览结束，未新增交易。",
        )
        empty_listing = run_cli(env, "transaction", "list", "--db", db_path)
        if empty_listing.strip():
            raise AssertionError(f"仅预览后账本应无交易：\n{empty_listing}")

        cancelled = run_cli(env, *import_args, *MAPPING_FLAGS, *FINAL_MAPPING_FLAGS)
        assert_output_contains(
            cancelled,
            "未写入账本。脚本运行时请添加 --yes 确认导入。",
            "已取消导入，未新增交易。",
        )
        cancelled_listing = run_cli(env, "transaction", "list", "--db", db_path)
        if cancelled_listing.strip():
            raise AssertionError(f"未确认取消导入后账本应无交易：\n{cancelled_listing}")

        imported = run_cli(
            env,
            *import_args,
            *MAPPING_FLAGS,
            *FINAL_MAPPING_FLAGS,
            "--save-mapping", SAVED_MAPPING,
            "--failed-rows", failed_rows_path,
            "--yes",
        )
        assert_output_contains(
            imported,
            f"已保存字段映射：{SAVED_MAPPING}",
            "分类=自定义分类",
            "备注=自定义备注",
            "备注：咖啡账单备注",
            "预览：可导入 4 笔，疑似重复 0 笔，失败 1 行",
            "导入完成：新增 4 笔，跳过重复记录 0 笔",
        )
        with failed_rows_path.open(encoding="utf-8-sig", newline="") as failed_file:
            failed_rows = list(csv.DictReader(failed_file))
        if len(failed_rows) != 1 or failed_rows[0]["收款方或商户"] != "示例错误行":
            raise AssertionError(f"失败行 CSV 未保留原始错误记录：{failed_rows!r}")
        assert_output_contains(failed_rows[0]["导入错误"], "日期")

        repeated = run_cli(
            env,
            *import_args,
            "--mapping", SAVED_MAPPING,
            "--yes",
            expected_returncode=1,
        )
        assert_output_contains(
            repeated,
            "预览：可导入 0 笔，疑似重复 4 笔，失败 1 行",
            "导入完成：新增 0 笔，跳过重复记录 4 笔",
        )

        persisted = run_cli(env, "transaction", "list", "--db", db_path)
        assert_transactions(persisted)
        with sqlite3.connect(db_path) as db:
            notes = dict(db.execute("SELECT description, note FROM transactions"))
        if notes.get("巷口咖啡") != "咖啡账单备注":
            raise AssertionError(f"新 CLI 进程读取后备注未持久化：{notes!r}")

        include_duplicates_db = temp_path / "include-duplicates.sqlite3"
        include_duplicates_args = ("import", csv_path, "--db", include_duplicates_db)
        first_with_duplicate_override = run_cli(
            env,
            *include_duplicates_args,
            *MAPPING_FLAGS,
            *FINAL_MAPPING_FLAGS,
            "--yes",
        )
        assert_output_contains(first_with_duplicate_override, "导入完成：新增 4 笔，跳过重复记录 0 笔")
        included = run_cli(
            env,
            *include_duplicates_args,
            *MAPPING_FLAGS,
            *FINAL_MAPPING_FLAGS,
            "--include-duplicates",
            "--yes",
        )
        assert_output_contains(included, "导入完成：新增 4 笔，跳过重复记录 0 笔")
        included_persisted = run_cli(env, "transaction", "list", "--db", include_duplicates_db)
        assert_transactions(included_persisted, expected_occurrences=2)

    print("CSV 导入 CLI 冒烟通过：字段映射预览及未确认取消均未写入，默认重复跳过，--include-duplicates 可写入重复项，失败行已导出，新进程读取成功。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
