#!/usr/bin/env python3
"""在隔离的临时账本中实跑分类月预算 CLI。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_cli(db_path: Path, *arguments: str) -> str:
    """通过正式模块入口执行一次 CLI 命令并返回标准输出。"""
    command = [sys.executable, "-m", "pocket_ledger", *arguments, "--db", str(db_path)]
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            value for value in (str(ROOT), os.environ.get("PYTHONPATH", "")) if value
        ),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    result = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
    )
    print(f"$ {' '.join(command)}")
    output = result.stdout.rstrip()
    if output:
        print(output)
    if result.returncode != 0:
        details = result.stderr.strip() or output or "命令未返回输出"
        raise RuntimeError(f"CLI 命令失败（退出码 {result.returncode}）：{details}")
    return output


def expect(output: str, text: str) -> None:
    if text not in output:
        raise AssertionError(f"输出未包含预期文本 {text!r}\n实际输出：\n{output}")


def main() -> None:
    month = "2099-02"
    category = "餐饮"

    with tempfile.TemporaryDirectory(prefix="pocket-ledger-monthly-budget-") as directory:
        db_path = Path(directory) / "ledger.sqlite3"

        saved = run_cli(
            db_path,
            "budget",
            "set",
            "--month",
            month,
            "--category",
            category,
            "--amount",
            "100",
        )
        expect(saved, f"已保存 {month} {category} 月预算 100.00 元")

        run_cli(
            db_path,
            "transaction",
            "add",
            "--date",
            f"{month}-03",
            "--description",
            "测试午餐",
            "--amount",
            "-65",
            "--category",
            category,
        )
        run_cli(
            db_path,
            "transaction",
            "add",
            "--date",
            f"{month}-18",
            "--description",
            "测试晚餐",
            "--amount",
            "-40",
            "--category",
            category,
        )

        progress = run_cli(db_path, "budget", "list", "--month", month)
        expect(progress, f"{month} 分类预算进度：")
        expect(
            progress,
            f"{category}｜预算 100.00 元｜已用 105.00 元｜剩余 -5.00 元｜"
            "进度 105.0%｜超支提醒｜超支金额 5.00 元",
        )

    print("Pocket Ledger 月预算端到端冒烟通过：分类支出、剩余额度和超支状态均正确。")


if __name__ == "__main__":
    main()
