#!/usr/bin/env python3
"""通过正式 CLI 创建月度重复扣款样例，并输出含原交易的 JSON 清单。"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import subprocess
import sys
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
MONTHS = ["2026-10", "2026-11", "2026-12"]


def cli_command() -> list[str]:
    configured = os.environ.get("POCKET_LEDGER_CLI", "").strip()
    if configured:
        executable = Path(configured).expanduser()
        if executable.is_file():
            return [str(executable.resolve())]
        return shlex.split(configured)
    return [sys.executable, "-m", "pocket_ledger"]


def seed(db: Path, evidence: Path | None = None) -> dict[str, Any]:
    db.parent.mkdir(parents=True, exist_ok=True)
    if evidence is not None:
        evidence.mkdir(parents=True, exist_ok=True)
    command_prefix = cli_command()
    environment = os.environ.copy()
    environment["POCKET_LEDGER_DB"] = str(db)
    command_count = 0

    def run(*arguments: str) -> str:
        nonlocal command_count
        command_count += 1
        command = [*command_prefix, *arguments, "--db", str(db)]
        result = subprocess.run(
            command, cwd=ROOT, env=environment, capture_output=True, timeout=45,
        )
        if evidence is not None:
            name = f"seed-{command_count:03d}"
            (evidence / f"{name}.command.txt").write_text(shlex.join(command) + "\n", encoding="utf-8")
            (evidence / f"{name}.stdout.txt").write_bytes(result.stdout)
            (evidence / f"{name}.stderr.txt").write_bytes(result.stderr)
            (evidence / f"{name}.command.json").write_text(
                json.dumps({"argv": command, "cwd": str(ROOT), "exit_code": result.returncode}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        if result.returncode:
            raise RuntimeError(f"样例 CLI 失败 {shlex.join(command)}\n{result.stderr.decode('utf-8')}")
        return result.stdout.decode("utf-8")

    def record_id(output: str) -> int:
        match = re.search(r"#(\d+)", output)
        if match is None:
            raise RuntimeError(f"CLI 缺少记录编号 {output}")
        return int(match.group(1))

    accounts = [
        record_id(run("account", "add", "--name", name, "--opening-balance", "1000"))
        for name in ("重复扣款样例银行卡", "重复扣款样例现金")
    ]

    def add(
        merchant: str, month: str, cents: int, *, currency: str = "CNY",
        category: str = "服务", day: int = 5, note: str = "合成样例", account: int | None = None,
    ) -> int:
        amount = ("-" if cents < 0 else "") + f"{abs(cents) // 100}.{abs(cents) % 100:02d}"
        arguments = [
            "transaction", "add", "--date", f"{month}-{day:02d}",
            "--description", merchant, "--amount", amount, "--category", category,
            "--currency", currency, "--note", note,
        ]
        if account is not None:
            arguments.extend(["--account", str(account)])
        return record_id(run(*arguments))

    candidates = []
    for merchant, currency, cents, category, day in (
        ("云端影音", "CNY", 2990, "娱乐", 5),
        ("云盘", "CNY", 999, "工具", 12),
        ("云盘", "USD", 999, "工具", 15),
    ):
        transaction_ids = [
            add(
                merchant, month, -cents, currency=currency, category=category, day=day,
                note="取消续费提醒及退款说明只是备注，保留普通消费", account=accounts[0],
            )
            for month in MONTHS
        ]
        candidates.append({
            "merchant": merchant, "currency": currency, "amount_cents": cents,
            "transaction_ids": transaction_ids,
        })
    candidates[0]["transaction_ids"].append(add(
        "云端影音", "2026-10", -2990, category="娱乐", day=18,
        note="同月第二次扣款，月份计数仍为一次", account=accounts[0],
    ))

    for month in MONTHS[1:]:
        add("偶发咖啡", month, -1800, category="餐饮")
        add("TransferWise", month, -2600, note="合法商户名称的偶发服务费")
    for month in ("2026-09", "2026-10", "2026-12"):
        add("断月健身", month, -9900)

    refunded_expense_ids = []
    for merchant, refund_amount, pending in (
        ("已全额退款会员", "50.00", False),
        ("已部分退款会员", "5.00", False),
        ("待退款会员", "5.00", True),
    ):
        expenses = [add(merchant, month, -5000) for month in MONTHS]
        refunded_expense_ids.append(expenses[1])
        refund_arguments = [
            "transaction", "refund", str(expenses[1]), "--amount", refund_amount,
            "--date", "2026-12-20", "--description", merchant + "退款", "--yes",
        ]
        if pending:
            refund_arguments.append("--pending")
        run(*refund_arguments)

    legacy_kinds: list[tuple[str, int]] = []
    for month in MONTHS:
        add("样例工资", month, 100000, category="工资")
        add("零金额流水", month, 0)
        for kind, merchant, cents in (
            ("refund", "独立到账退款", 1990),
            ("refund_pending", "独立待退款", 1990),
            ("transfer", "历史转账流水", -3900),
            ("reversal", "历史冲正流水", -3900),
            ("void", "历史撤销流水", -3900),
            ("cancelled", "历史取消流水", -3900),
            ("expense", "历史正数支出", 4900),
        ):
            legacy_kinds.append((kind, add(merchant, month, cents)))
        run(
            "transfer", "add", "--from-account", str(accounts[0]),
            "--to-account", str(accounts[1]), "--amount", "77.00",
            "--date", month + "-22", "--note", "合成账户调拨",
        )

    with sqlite3.connect(db) as connection:
        connection.executemany("UPDATE transactions SET kind = ? WHERE id = ?", legacy_kinds)
        connection.row_factory = sqlite3.Row
        rows = [dict(row) for row in connection.execute(
            "SELECT id, date, description, amount_cents, category, currency, note, kind, account_id "
            "FROM transactions ORDER BY date, id"
        )]
    for row in rows:
        row["month"] = row["date"][:7]
    included_ids = {transaction_id for candidate in candidates for transaction_id in candidate["transaction_ids"]}
    for candidate in candidates:
        candidate["transactions"] = [row for row in rows if row["id"] in candidate["transaction_ids"]]
        candidate["transaction_ids"] = [row["id"] for row in candidate["transactions"]]
    return {
        "db": str(db), "month": "2026-12", "months": MONTHS,
        "candidates": candidates, "transactions": rows,
        "excluded_transaction_ids": [row["id"] for row in rows if row["id"] not in included_ids],
        "refunded_expense_ids": refunded_expense_ids,
        "legacy_kind_updates": [{"id": transaction_id, "kind": kind} for kind, transaction_id in legacy_kinds],
        "monthly_totals_by_currency_cents": {"CNY": 3989, "USD": 999},
        "cli": command_prefix, "cli_command_count": command_count,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="接收合成样例的 SQLite 账本")
    parser.add_argument("--evidence-dir", type=Path, help="逐条 CLI 命令及输出目录")
    arguments = parser.parse_args()
    evidence = arguments.evidence_dir.expanduser().resolve() if arguments.evidence_dir else None
    manifest = seed(arguments.db.expanduser().resolve(), evidence)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
