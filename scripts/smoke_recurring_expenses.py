#!/usr/bin/env python3
"""用真实 CLI 验证周期账单预览只读、确认后才写入流水。"""

from __future__ import annotations

import os
import shlex
import subprocess
import tempfile
from pathlib import Path


CLI = shlex.split(os.environ.get("POCKET_LEDGER_CLI", "pocket-ledger"))


def main() -> int:
    with tempfile.TemporaryDirectory(
        prefix="pocket-ledger-recurring-expenses-",
        dir=os.environ.get("TMPDIR") or None,
    ) as directory:
        database = Path(directory) / "ledger.sqlite3"

        def run(*args: str) -> str:
            result = subprocess.run(
                [*CLI, *args, "--db", str(database)],
                text=True,
                capture_output=True,
                check=True,
            )
            return result.stdout.strip()

        run(
            "bill", "add", "--name", "房租", "--amount", "128.50",
            "--cadence", "monthly", "--next-due", "2099-02-15", "--category", "住房",
        )
        run(
            "bill", "add", "--name", "年度保险", "--amount", "999.00",
            "--cadence", "yearly", "--next-due", "2099-06-01", "--category", "保险",
        )

        paused = run("bill", "deactivate", "2")
        assert "已停用固定账单 #2" in paused
        paused_preview = run("upcoming", "--from-date", "2099-02-01", "--days", "150")
        assert "年度保险" not in paused_preview
        resumed = run("bill", "activate", "2")
        assert "已启用固定账单 #2" in resumed

        preview = run("upcoming", "--from-date", "2099-02-01", "--days", "150")
        expected = [
            "2099-02-15｜房租｜预计支出 128.50 元｜待支付",
            "2099-03-15｜房租｜预计支出 128.50 元｜待支付",
            "2099-04-15｜房租｜预计支出 128.50 元｜待支付",
            "2099-05-15｜房租｜预计支出 128.50 元｜待支付",
            "2099-06-01｜年度保险｜预计支出 999.00 元｜待支付",
            "2099-06-15｜房租｜预计支出 128.50 元｜待支付",
        ]
        assert preview.splitlines() == expected, preview
        assert run("transaction", "list") == "", "预览意外写入了真实交易"

        generated = run("bill", "generate", "1")
        assert "已生成账单 #1 的真实交易 #1" in generated
        transactions = run("transaction", "list")
        assert transactions.splitlines() == [
            "#1 2099-02-15｜房租｜-128.50 元｜住房｜未归属"
        ], transactions

        print(
            "周期账单冒烟通过：范围预览 6 笔，预览后流水 0 笔；"
            "确认房租后流水 1 笔（2099-02-15，-128.50 元）。"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
