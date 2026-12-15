"""通过真实 CLI 验证逐月交易 CSV 导出。"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CLI = os.environ.get("POCKET_LEDGER_CLI") or shutil.which("pocket-ledger") or ""
HEADERS = ["交易编号", "日期", "摘要", "分类", "收支类型", "金额（元）", "账户", "备注"]


def command(*args: str) -> list[str]:
    return [CLI, *args] if CLI else [sys.executable, "-m", "pocket_ledger", *args]


def run_cli(db: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    cwd = ROOT
    if CLI:
        env.pop("PYTHONPATH", None)
        cwd = db.parent
    else:
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        command(*args, "--db", str(db)),
        cwd=cwd,
        env=env,
        check=True,
        text=True,
        capture_output=True,
        timeout=30,
    )


def add_transaction(
    db: Path,
    tx_date: str,
    description: str,
    amount: str,
    category: str,
    account_id: int,
    note: str = "",
) -> None:
    run_cli(
        db,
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
        "--account",
        str(account_id),
    )


def ledger_fingerprint(db: Path) -> str:
    with sqlite3.connect(db) as connection:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise AssertionError(f"SQLite 账本完整性检查失败：{integrity}")
        transactions = connection.execute(
            "SELECT id, date, description, amount_cents, category, note, kind, account_id, source_hash "
            "FROM transactions ORDER BY id"
        ).fetchall()
    content = json.dumps(transactions, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        return reader.fieldnames or [], list(reader)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="month-reconciliation-export-") as directory:
        work = Path(directory)
        db = work / "账本.sqlite3"
        account_output = run_cli(
            db, "account", "add", "--name", "日常账户", "--opening-balance", "0.00"
        ).stdout
        account_match = re.search(r"账户 #(\d+)", account_output)
        if not account_match:
            raise AssertionError(f"创建测试账户失败：\n{account_output}")
        account_id = int(account_match.group(1))

        add_transaction(db, "2024-12-31", "去年年末交易", "-8.00", "餐饮", account_id)
        add_transaction(db, "2025-01-01", "新年收入", "3500.00", "薪资", account_id)
        add_transaction(
            db,
            "2025-01-15",
            "多行备注咖啡",
            "-12.34",
            "餐饮",
            account_id,
            "第一行备注\n第二行：燕麦奶",
        )
        add_transaction(db, "2025-01-31", "月末采购", "-45.67", "食品", account_id)
        add_transaction(db, "2025-02-01", "下月交通", "-3.50", "交通", account_id)

        fingerprint_before = ledger_fingerprint(db)
        destination = work / "exports" / "2025-01.csv"
        exported = run_cli(
            db, "transaction", "export", str(destination), "--month", "2025-01"
        )
        if "已导出 2025-01 月 3 条交易明细" not in exported.stdout:
            raise AssertionError(f"CLI 导出月份或数量不符：\n{exported.stdout}")
        if str(destination) not in exported.stdout or not destination.is_file():
            raise AssertionError(f"CLI 未创建指定导出文件：\n{exported.stdout}")
        headers, rows = read_csv(destination)
        if headers != HEADERS or len(rows) != 3:
            raise AssertionError(f"CSV 表头或交易数量不符：{headers!r}，{rows!r}")
        if any(row["日期"][:7] != "2025-01" for row in rows):
            raise AssertionError(f"CSV 混入了目标月份之外的交易：{rows!r}")

        rows_by_description = {row["摘要"]: row for row in rows}
        expected = {
            "新年收入": ("2025-01-01", "薪资", "收入", "3500.00"),
            "多行备注咖啡": ("2025-01-15", "餐饮", "支出", "-12.34"),
            "月末采购": ("2025-01-31", "食品", "支出", "-45.67"),
        }
        for description, fields in expected.items():
            row = rows_by_description.get(description)
            if row is None:
                raise AssertionError(f"CSV 缺少交易 {description!r}：{rows!r}")
            actual = (row["日期"], row["分类"], row["收支类型"], row["金额（元）"])
            if actual != fields:
                raise AssertionError(f"交易 {description!r} 字段不符：{actual!r}")
            if not row["交易编号"] or row["账户"] != "日常账户":
                raise AssertionError(f"交易 {description!r} 编号或账户未保留：{row!r}")
        if rows_by_description["多行备注咖啡"]["备注"] != "第一行备注\n第二行：燕麦奶":
            raise AssertionError(f"中文换行备注未完整保留：{rows_by_description['多行备注咖啡']!r}")

        empty_destination = work / "exports" / "empty.csv"
        empty_export = run_cli(
            db, "transaction", "export", str(empty_destination), "--month", "2025-03"
        )
        if "已导出 2025-03 月 0 条交易明细" not in empty_export.stdout:
            raise AssertionError(f"空月份导出数量不符：\n{empty_export.stdout}")
        empty_headers, empty_rows = read_csv(empty_destination)
        if empty_headers != HEADERS or empty_rows:
            raise AssertionError(f"空月份 CSV 表头或内容不符：{empty_headers!r}，{empty_rows!r}")

        fingerprint_after = ledger_fingerprint(db)
        if fingerprint_after != fingerprint_before:
            raise AssertionError(
                f"导出改变了账本交易数据哈希：{fingerprint_before} != {fingerprint_after}"
            )

    print("月度交易 CSV 冒烟通过：跨年筛选、空月份、DictReader 多行备注及账本哈希验证均正确。")


if __name__ == "__main__":
    main()
