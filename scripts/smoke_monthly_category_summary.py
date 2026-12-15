"""真实 CLI 与共享服务的月度分类汇总冒烟。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = os.environ.get("POCKET_LEDGER_CLI") or shutil.which("pocket-ledger") or ""


def command(*args: str) -> list[str]:
    return [CLI, *args] if CLI else [sys.executable, "-m", "pocket_ledger", *args]


def run_cli(db: Path, *args: str) -> str:
    env = os.environ.copy()
    cwd = ROOT
    if CLI:
        env.pop("PYTHONPATH", None)
        cwd = db.parent
    else:
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    result = subprocess.run(
        command(*args, "--db", str(db)),
        cwd=cwd,
        env=env,
        check=True,
        text=True,
        capture_output=True,
        timeout=30,
    )
    return result.stdout


def add_transaction(
    db: Path, tx_date: str, description: str, amount: str, category: str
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
    )


def main() -> None:
    with tempfile.TemporaryDirectory(
        prefix="monthly-category-summary-", dir=os.environ.get("TMPDIR")
    ) as directory:
        db = Path(directory) / "账本.sqlite3"
        add_transaction(db, "2026-07-03", "月薪", "5000.00", "薪资")
        add_transaction(db, "2026-07-09", "项目收入", "300.00", "劳务")
        add_transaction(db, "2026-07-10", "兼职收入", "125.50", "兼职")
        add_transaction(db, "2026-07-12", "午餐", "-45.00", "餐饮")
        add_transaction(db, "2026-07-18", "每周采购", "-120.25", "食品")
        add_transaction(db, "2026-08-02", "八月交通", "-30.00", "交通")

        july_output = run_cli(db, "transaction", "summary", "--month", "2026-07")
        assert "2026-07 月度交易摘要" in july_output, july_output
        assert "普通收入 5,425.50 元" in july_output, july_output
        assert "总支出 165.25 元" in july_output, july_output
        assert "净现金流 5,260.25 元" in july_output, july_output
        assert "薪资｜收入 5,000.00 元｜支出 0.00 元" in july_output, july_output
        assert "劳务｜收入 300.00 元｜支出 0.00 元" in july_output, july_output
        assert "兼职｜收入 125.50 元｜支出 0.00 元" in july_output, july_output
        assert "餐饮｜收入 0.00 元｜支出 45.00 元" in july_output, july_output
        assert "食品｜收入 0.00 元｜支出 120.25 元" in july_output, july_output
        assert "交通" not in july_output, july_output
        empty_output = run_cli(db, "transaction", "summary", "--month", "2026-09")
        assert "2026-09 月度交易摘要" in empty_output, empty_output
        assert "普通收入 0.00 元" in empty_output, empty_output
        assert "暂无交易" in empty_output, empty_output

        print("已通过真实 CLI 验证月度分类汇总。")
        print("2026-07：多个收入类别、支出类别、收支总计与跨月隔离均正确。")
        print("2026-09：空月份显示零合计和暂无交易。")
        print("月度分类汇总冒烟通过。")


if __name__ == "__main__":
    main()
