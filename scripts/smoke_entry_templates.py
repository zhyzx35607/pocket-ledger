"""交易模板覆盖金额和日期后的真实入账冒烟测试。"""

from __future__ import annotations

import os
import re
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CLI = os.environ.get("POCKET_LEDGER_CLI")
TRANSACTION_DATE = "2025-05-15"
MONTH = TRANSACTION_DATE[:7]
TEMPLATE_NAME = "工作日咖啡"
DESCRIPTION = "拿铁"
CATEGORY = "饮品"
NOTE = "燕麦奶"
TEMPLATE_AMOUNT = "-4.50"
OVERRIDE_AMOUNT = "-6.75"


def command(*args: str) -> list[str]:
    if CLI:
        return [*shlex.split(CLI), *args]
    return [sys.executable, "-m", "pocket_ledger", *args]


def run_cli(db_path: Path, *args: str) -> str:
    env = os.environ.copy()
    cwd = ROOT
    if CLI:
        env.pop("PYTHONPATH", None)
        cwd = db_path.parent
    else:
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    result = subprocess.run(
        command(*args, "--db", str(db_path)),
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        check=True,
        text=True,
        capture_output=True,
        timeout=30,
    )
    return result.stdout


def assert_template_list(db_path: Path, template_id: str) -> None:
    templates = run_cli(db_path, "transaction", "template", "list")
    expected_row = (
        f"#{template_id} {TEMPLATE_NAME}｜{DESCRIPTION}｜{TEMPLATE_AMOUNT} 元｜"
        f"{CATEGORY}｜未归属｜备注：{NOTE}"
    )
    assert expected_row in templates, templates


def assert_transaction_views(db_path: Path, transaction_id: str) -> None:
    listing = run_cli(db_path, "transaction", "list")
    expected_list_row = (
        f"#{transaction_id} {TRANSACTION_DATE}｜{DESCRIPTION}｜{OVERRIDE_AMOUNT} 元｜{CATEGORY}"
    )
    assert expected_list_row in listing, listing

    detail = run_cli(db_path, "transaction", "detail", transaction_id)
    expected_detail_row = (
        f"原消费 #{transaction_id}｜{TRANSACTION_DATE}｜{DESCRIPTION}｜6.75 元｜{CATEGORY}"
    )
    assert expected_detail_row in detail, detail

    summary = run_cli(db_path, "transaction", "summary", "--month", MONTH)
    assert "总支出 6.75 元" in summary, summary
    assert (
        "消费总计（归原消费月份）｜原始支出 6.75 元｜已退款 0.00 元｜"
        "待退款 0.00 元｜实际支出 6.75 元"
    ) in summary, summary
    assert (
        f"{CATEGORY}｜收入 0.00 元｜支出 6.75 元｜已退款 0.00 元｜"
        "待退款 0.00 元｜实际支出 6.75 元"
    ) in summary, summary

    with sqlite3.connect(db_path) as connection:
        row = connection.execute(
            "SELECT date, amount_cents, note FROM transactions WHERE id = ?",
            (int(transaction_id),),
        ).fetchone()
    assert row == (TRANSACTION_DATE, -675, NOTE), row


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="pocket-ledger-entry-templates-") as directory:
        db_path = Path(directory) / "ledger.sqlite3"

        saved = run_cli(
            db_path,
            "transaction", "template", "save", TEMPLATE_NAME,
            "--description", DESCRIPTION,
            "--amount", TEMPLATE_AMOUNT,
            "--category", CATEGORY,
            "--note", NOTE,
        )
        template_match = re.search(r"已保存交易模板 #(\d+)", saved)
        assert template_match, saved
        template_id = template_match.group(1)
        assert_template_list(db_path, template_id)

        cancelled = run_cli(
            db_path,
            "transaction", "template", "use", template_id,
            "--date", TRANSACTION_DATE,
            "--amount", OVERRIDE_AMOUNT,
        )
        assert "日期：2025-05-15" in cancelled, cancelled
        assert "金额：-6.75 元" in cancelled, cancelled
        assert "当前为非交互模式，未新增真实交易" in cancelled, cancelled

        empty_listing = run_cli(db_path, "transaction", "list")
        assert DESCRIPTION not in empty_listing, empty_listing
        empty_summary = run_cli(db_path, "transaction", "summary", "--month", MONTH)
        assert "总支出 0.00 元" in empty_summary, empty_summary

        created = run_cli(
            db_path,
            "transaction", "template", "use", template_id,
            "--date", TRANSACTION_DATE,
            "--amount", OVERRIDE_AMOUNT,
            "--yes",
        )
        assert "日期：2025-05-15" in created, created
        assert "金额：-6.75 元" in created, created
        transaction_match = re.search(r"已记录真实交易 #(\d+)", created)
        assert transaction_match, created
        transaction_id = transaction_match.group(1)

        assert_transaction_views(db_path, transaction_id)
        assert_template_list(db_path, template_id)

        deleted = run_cli(db_path, "transaction", "template", "delete", template_id)
        assert f"已删除交易模板 #{template_id}" in deleted, deleted
        remaining_templates = run_cli(db_path, "transaction", "template", "list")
        assert TEMPLATE_NAME not in remaining_templates, remaining_templates
        assert_transaction_views(db_path, transaction_id)

    print(
        "交易模板 CLI 冒烟通过：取消不入账、覆盖金额与日期后确认入账、"
        "跨进程持久化及删除模板保留交易。"
    )


if __name__ == "__main__":
    main()
