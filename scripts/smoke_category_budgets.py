"""通过真实 CLI 验证分类月预算写入和超支进度。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _cli_command() -> list[str]:
    configured_cli = os.environ.get("POCKET_LEDGER_CLI")
    if configured_cli:
        resolved = shutil.which(configured_cli)
        executable = Path(resolved or configured_cli).expanduser()
        if not executable.is_file() or not os.access(executable, os.X_OK):
            raise SystemExit(f"POCKET_LEDGER_CLI 不是可执行文件：{configured_cli}")
        return [str(executable.resolve())]
    return [sys.executable, "-m", "pocket_ledger"]


def _cli(db: Path, *args: str) -> str:
    result = subprocess.run(
        [*_cli_command(), *args, "--db", str(db)],
        cwd=ROOT,
        env={
            **os.environ,
            "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        text=True,
        capture_output=True,
        check=True,
        timeout=30,
    )
    return result.stdout


def main() -> None:
    month = "2099-02"
    category = "餐饮"
    with tempfile.TemporaryDirectory(prefix="category-budgets-") as temp:
        db = Path(temp) / "ledger.sqlite3"

        first = _cli(
            db,
            "transaction",
            "add",
            "--date",
            "2099-02-03",
            "--description",
            "午餐",
            "--amount",
            "-70.00",
            "--category",
            category,
        )
        second = _cli(
            db,
            "transaction",
            "add",
            "--date",
            "2099-02-15",
            "--description",
            "晚餐",
            "--amount",
            "-45.00",
            "--category",
            category,
        )
        assert "已记录真实交易" in first, first
        assert "已记录真实交易" in second, second

        created = _cli(
            db,
            "budget",
            "set",
            "--month",
            month,
            "--category",
            category,
            "--amount",
            "120.00",
        )
        updated = _cli(
            db,
            "budget",
            "edit",
            "--month",
            month,
            "--category",
            category,
            "--amount",
            "100.00",
        )
        assert f"已保存 {month} {category} 月预算 120.00 元" in created, created
        assert f"已修改 {month} {category} 月预算 100.00 元" in updated, updated

        progress = _cli(db, "budget", "--month", month)
        expected = (
            f"{category}｜预算 100.00 元｜已用 115.00 元｜剩余 -15.00 元｜"
            "进度 115.0%｜超支提醒｜超支金额 15.00 元"
        )
        assert f"{month} 分类预算进度：" in progress, progress
        assert expected in progress, progress
        print("分类预算 CLI 冒烟通过：真实支出 115.00 元，预算更新为 100.00 元，剩余 -15.00 元并触发超支提醒。")


if __name__ == "__main__":
    main()
