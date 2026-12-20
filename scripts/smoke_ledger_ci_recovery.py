#!/usr/bin/env python3
"""Run the month-comparison CLI and browser smoke in an isolated temp area."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SMOKE_SCRIPT = ROOT / "scripts" / "smoke_category_month_comparison.py"
SCREENSHOT_PATTERN = "pocket-ledger-category-month-comparison-*.png"


def _remove_temporary_outputs(sandbox: Path, screenshots: set[Path]) -> None:
    for entry in sandbox.iterdir():
        if entry in screenshots:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def main() -> int:
    sandbox = Path(tempfile.mkdtemp(prefix="pocket-ledger-ci-recovery-"))
    exit_code_path = sandbox / "exit-code.txt"
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["TMPDIR"] = str(sandbox)
    environment["PIP_CACHE_DIR"] = str(sandbox / "pip-cache")

    try:
        result = subprocess.run(
            [sys.executable, str(SMOKE_SCRIPT)],
            cwd=ROOT,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if result.stdout:
            print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
        exit_status = result.returncode
    except OSError as error:
        print(f"无法启动月度分类对比冒烟测试：{error}", file=sys.stderr)
        exit_status = 127

    screenshots = set(sandbox.glob(SCREENSHOT_PATTERN))
    if exit_status == 0 and len(screenshots) != 1:
        print(
            "冒烟测试报告成功，但未找到唯一的合成数据浏览器截图。",
            file=sys.stderr,
        )
        exit_status = 1

    try:
        _remove_temporary_outputs(sandbox, screenshots)
    except OSError as error:
        print(f"清理临时测试数据失败：{error}", file=sys.stderr)
        if exit_status == 0:
            exit_status = 1

    try:
        exit_code_path.write_text(f"{exit_status}\n", encoding="utf-8")
    except OSError as error:
        print(f"保存冒烟测试退出码失败：{error}", file=sys.stderr)
        if exit_status == 0:
            exit_status = 1

    for screenshot in sorted(screenshots):
        print(f"Screenshot location: {screenshot}")
    if not screenshots:
        print("Screenshot location: not generated")
    if exit_code_path.is_file():
        print(f"Exit code location: {exit_code_path}")
    print(f"Recovery smoke exit status: {exit_status}")
    return exit_status


if __name__ == "__main__":
    raise SystemExit(main())
