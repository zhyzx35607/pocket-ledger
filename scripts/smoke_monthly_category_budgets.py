"""通过隔离临时账本实跑分类月预算 CLI 与持久化。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_cli(db_path: Path, *arguments: str) -> str:
    command = [sys.executable, "-m", "pocket_ledger", *arguments, "--db", str(db_path)]
    result = subprocess.run(
        command,
        cwd=ROOT,
        env={
            **os.environ,
            "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    print(f"$ {' '.join(command)}")
    print(result.stdout.rstrip())
    return result.stdout


def main() -> None:
    month = "2099-02"
    with tempfile.TemporaryDirectory(prefix="monthly-category-budgets-") as directory:
        db_path = Path(directory) / "ledger.sqlite3"
        run_cli(db_path, "budget", "set", "--month", month, "--category", "餐饮", "--amount", "100")
        run_cli(
            db_path,
            "transaction",
            "add",
            "--date",
            f"{month}-03",
            "--description",
            "午餐",
            "--amount",
            "-70",
            "--category",
            "餐饮",
        )
        run_cli(
            db_path,
            "transaction",
            "add",
            "--date",
            f"{month}-15",
            "--description",
            "晚餐",
            "--amount",
            "-50",
            "--category",
            "餐饮",
        )
        run_cli(
            db_path,
            "transaction",
            "add",
            "--date",
            f"{month}-20",
            "--description",
            "地铁",
            "--amount",
            "-25",
            "--category",
            "交通",
        )

        progress = run_cli(db_path, "budget", "list", "--month", month)
        assert "餐饮｜预算 100.00 元｜已用 120.00 元｜剩余 -20.00 元｜进度 120.0%｜超支提醒｜超支金额 20.00 元" in progress
        assert "交通｜实际消费 25.00 元｜未设置预算" in progress

        summary = run_cli(db_path, "transaction", "summary", "--month", month)
        assert f"{month} 月度交易摘要" in summary
        assert "总支出 145.00 元" in summary
        assert "餐饮｜收入 0.00 元｜支出 120.00 元" in summary
        assert "交通｜收入 0.00 元｜支出 25.00 元" in summary

        persisted = run_cli(db_path, "budget", "list", "--month", month)
        assert "餐饮｜预算 100.00 元｜已用 120.00 元｜剩余 -20.00 元" in persisted
        assert "交通｜实际消费 25.00 元｜未设置预算" in persisted

    print("月度分类预算 CLI 冒烟通过：预算设置、记账、超支/无预算提示与跨进程持久化均正确。")


if __name__ == "__main__":
    main()
