#!/usr/bin/env python3
"""Verify purchase refund allocations through the public CLI and ledger queries."""

from __future__ import annotations

import os
import re
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CLI: list[str] = []

PURCHASE_DATE = "2026-04-15"
FIRST_REFUND_DATE = "2026-05-02"
INSTALLMENT_PURCHASE_DATE = "2026-06-21"
FIRST_INSTALLMENT_DATE = "2026-07-03"
FINAL_INSTALLMENT_DATE = "2026-08-19"

ACCOUNT_NAME = "退款分配验收账户"
PURCHASE_DESCRIPTION = "超市采购"
INSTALLMENT_DESCRIPTION = "食品采购"


def install_cli(temp_dir: Path) -> list[str]:
    venv_path = temp_dir / "venv"
    venv_python = venv_path / "bin" / "python"
    cli_path = venv_path / "bin" / "pocket-ledger"
    create_venv = [sys.executable, "-m", "venv", str(venv_path)]
    print(f"\n$ {shlex.join(create_venv)}", flush=True)
    venv_result = subprocess.run(
        create_venv,
        cwd=temp_dir,
        check=False,
        text=True,
        capture_output=True,
        timeout=120,
    )
    print(venv_result.stdout, end="" if venv_result.stdout.endswith("\n") else "\n")
    print(venv_result.stderr, end="" if venv_result.stderr.endswith("\n") else "\n")
    require(venv_result.returncode == 0, f"创建隔离虚拟环境失败：\n{venv_result.stderr}")

    install_command = [
        str(venv_python), "-m", "pip", "install", "--no-deps", str(ROOT)
    ]
    print(f"\n$ {shlex.join(install_command)}", flush=True)
    install_env = os.environ.copy()
    install_env.pop("PYTHONPATH", None)
    install_env.pop("PYTHONHOME", None)
    install_result = subprocess.run(
        install_command,
        cwd=temp_dir,
        env=install_env,
        check=False,
        text=True,
        capture_output=True,
        timeout=180,
    )
    print("stdout:")
    print(install_result.stdout, end="" if install_result.stdout.endswith("\n") else "\n")
    print("stderr:")
    print(install_result.stderr, end="" if install_result.stderr.endswith("\n") else "\n")
    require(
        install_result.returncode == 0 and cli_path.is_file(),
        f"安装隔离 CLI 失败：退出码 {install_result.returncode}\n"
        f"{install_result.stdout}{install_result.stderr}",
    )
    return [str(cli_path)]


def run_cli(
    db_path: Path,
    *args: str,
    expected_returncode: int = 0,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    invocation = [*CLI, *args, "--db", str(db_path)]
    print(f"\n$ {shlex.join(invocation)}", flush=True)

    result = subprocess.run(
        invocation,
        cwd=db_path.parent,
        env=env,
        check=False,
        text=True,
        capture_output=True,
        timeout=45,
    )
    print("stdout:")
    print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
    if not result.stdout:
        print("(empty)")
    print("stderr:")
    print(result.stderr, end="" if result.stderr.endswith("\n") else "\n")
    if not result.stderr:
        print("(empty)")
    print(f"exit code: {result.returncode}")

    output = result.stdout + result.stderr
    require(
        result.returncode == expected_returncode,
        f"CLI 退出码应为 {expected_returncode}，实际为 {result.returncode}。\n"
        f"命令：{shlex.join(invocation)}\n"
        f"输出：\n{output}",
    )
    return result


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def contains(output: str, expected: str, context: str) -> None:
    require(expected in output, f"{context}：缺少 {expected!r}\n实际输出：\n{output}")


def transaction_id(output: str, label: str) -> int:
    match = re.search(rf"{re.escape(label)} #(\d+)", output)
    require(match is not None, f"无法从 CLI 输出读取{label}编号：\n{output}")
    return int(match.group(1))


def open_readonly(db_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def ledger_snapshot(
    db_path: Path,
) -> tuple[
    list[tuple], list[tuple], list[tuple], list[tuple], list[tuple], list[tuple]
]:
    """Read ledger records before and after a rejected refund without opening a write connection."""
    with closing(open_readonly(db_path)) as connection:
        transactions = [
            tuple(row)
            for row in connection.execute(
                "SELECT id, date, description, amount_cents, category, account_id, kind "
                "FROM transactions ORDER BY id"
            )
        ]
        accounts = [
            tuple(row)
            for row in connection.execute(
                "SELECT id, name, opening_balance_cents FROM accounts ORDER BY id"
            )
        ]
        splits = [
            tuple(row)
            for row in connection.execute(
                "SELECT transaction_id, category, amount_cents, note, position "
                "FROM splits ORDER BY transaction_id, position"
            )
        ]
        allocations = [
            tuple(row)
            for row in connection.execute(
                "SELECT refund_id, category, amount_cents, position "
                "FROM refund_allocations ORDER BY refund_id, position"
            )
        ]
        links = [
            tuple(row)
            for row in connection.execute(
                "SELECT refund_id, expense_id FROM refund_links ORDER BY refund_id"
            )
        ]
        budgets = [
            tuple(row)
            for row in connection.execute(
                "SELECT month, category, amount_cents, active FROM budgets "
                "ORDER BY month, category"
            )
        ]
    return transactions, accounts, splits, allocations, links, budgets


def audit_allocations(
    db_path: Path,
    expense_id: int,
    expected: dict[int, tuple[tuple[str, int], ...]],
) -> None:
    with closing(open_readonly(db_path)) as connection:
        actual = {
            int(refund_id): tuple((str(category), int(amount)) for category, amount in rows)
            for refund_id, rows in _allocation_rows(connection, expense_id).items()
        }
        link_rows = [
            (int(row["refund_id"]), int(row["expense_id"]))
            for row in connection.execute(
                "SELECT refund_id, expense_id FROM refund_links "
                "WHERE expense_id = ? ORDER BY refund_id",
                (expense_id,),
            )
        ]

    require(actual == expected, f"退款分类分配未持久化：预期 {expected!r}，实际 {actual!r}")
    require(
        {refund_id for refund_id, _ in link_rows} == set(expected)
        and all(linked_expense_id == expense_id for _, linked_expense_id in link_rows),
        f"退款关联记录错误：{link_rows!r}",
    )


def _allocation_rows(connection: sqlite3.Connection, expense_id: int) -> dict[int, list[tuple[str, int]]]:
    rows = connection.execute(
        "SELECT a.refund_id, a.category, a.amount_cents, a.position "
        "FROM refund_allocations a "
        "JOIN refund_links l ON l.refund_id = a.refund_id "
        "WHERE l.expense_id = ? ORDER BY a.refund_id, a.position",
        (expense_id,),
    )
    grouped: dict[int, list[tuple[str, int]]] = {}
    for row in rows:
        grouped.setdefault(int(row["refund_id"]), []).append(
            (str(row["category"]), int(row["amount_cents"]))
        )
    return grouped


def audit_purchase_records(
    db_path: Path,
    *,
    account_id: int,
    expense_id: int,
    refund_ids: tuple[int, ...],
) -> None:
    with closing(open_readonly(db_path)) as connection:
        split_rows = [
            (str(row["category"]), int(row["amount_cents"]))
            for row in connection.execute(
                "SELECT category, amount_cents FROM splits "
                "WHERE transaction_id = ? ORDER BY position",
                (expense_id,),
            )
        ]
        transaction_rows = [
            (int(row["id"]), int(row["amount_cents"]), str(row["kind"]), row["account_id"])
            for row in connection.execute(
                "SELECT id, amount_cents, kind, account_id FROM transactions "
                "WHERE id = ? OR id IN ({}) ORDER BY id".format(
                    ",".join("?" for _ in refund_ids)
                ),
                (expense_id, *refund_ids),
            )
        ]
        account = connection.execute(
            "SELECT opening_balance_cents FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
        require(account is not None, f"找不到验收账户 #{account_id} 的账本记录")
        account_transactions = int(
            connection.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) FROM transactions WHERE account_id = ?",
                (account_id,),
            ).fetchone()[0]
        )
        ordinary_income_cents = int(
            connection.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) FROM transactions "
                "WHERE account_id = ? AND kind = 'income'",
                (account_id,),
            ).fetchone()[0]
        )
        refund_cents = int(
            connection.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) FROM transactions "
                "WHERE account_id = ? AND kind = 'refund'",
                (account_id,),
            ).fetchone()[0]
        )
        category_net_rows = [
            (str(row["category"]), int(row["amount_cents"]))
            for row in connection.execute(
                "SELECT category, SUM(amount_cents) AS amount_cents FROM ("
                "SELECT s.category, s.amount_cents "
                "FROM splits s WHERE s.transaction_id = ? "
                "UNION ALL "
                "SELECT a.category, -a.amount_cents "
                "FROM refund_allocations a "
                "JOIN refund_links l ON l.refund_id = a.refund_id "
                "WHERE l.expense_id = ?"
                ") GROUP BY category ORDER BY category",
                (expense_id, expense_id),
            )
        ]

    require(
        split_rows == [("食品", 20_000), ("日用品", 10_000)],
        f"购买拆分明细错误：{split_rows!r}",
    )
    expected_transactions = [
        (expense_id, -30_000, "expense", account_id),
        (refund_ids[0], 4_000, "refund", account_id),
    ]
    require(
        transaction_rows == sorted(expected_transactions),
        f"消费或到账退款交易记录错误：{transaction_rows!r}",
    )
    require(
        int(account["opening_balance_cents"]) + account_transactions == 31_500,
        "只读账本账户总额应为 315.00 元",
    )
    balance_cents = int(account["opening_balance_cents"]) + account_transactions
    net_balance_decrease_cents = int(account["opening_balance_cents"]) - balance_cents
    require(
        category_net_rows == [("日用品", 6_000), ("食品", 20_000)],
        f"只读账本分类净支出应为日用品 60.00、食品 200.00 元，实际为 {category_net_rows!r}",
    )
    require(
        ordinary_income_cents == 7_500,
        f"只读账本普通收入应为 75.00 元，实际为 {ordinary_income_cents} 分",
    )
    require(
        refund_cents == 4_000,
        f"只读账本到账退款应为 40.00 元，实际为 {refund_cents} 分",
    )
    print(
        "只读 SQLite 对账通过：账户余额 315.00 元，较开户余额减少 "
        f"{net_balance_decrease_cents / 100:.2f} 元；分类净支出为食品 200.00 元、"
        "日用品 60.00 元；普通收入 75.00 元，到账退款 40.00 元。",
        flush=True,
    )


def check_account_balance(db_path: Path, account_id: int, expected: str) -> None:
    output = run_cli(db_path, "account", "list").stdout
    rows = [line for line in output.splitlines() if line.startswith("#")]
    require(
        rows == [f"#{account_id} {ACCOUNT_NAME}｜余额 {expected} 元"],
        f"CLI 账户余额应为 {expected} 元，实际输出为：\n{output}",
    )


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="pocket-ledger-purchase-refund-") as folder:
        temp_dir = Path(folder)
        global CLI
        CLI = install_cli(temp_dir)
        db_path = temp_dir / "ledger.sqlite3"

        account_output = run_cli(
            db_path,
            "account", "add", "--name", ACCOUNT_NAME,
            "--opening-balance", "500.00",
        ).stdout
        account_id = transaction_id(account_output, "已创建账户")

        purchase_output = run_cli(
            db_path,
            "transaction", "add", "--date", PURCHASE_DATE,
            "--description", PURCHASE_DESCRIPTION,
            "--amount", "-300.00", "--category", "超市购物",
            "--account", str(account_id),
        ).stdout
        purchase_id = transaction_id(purchase_output, "已记录真实交易")

        for category, amount in (("食品", "250.00"), ("日用品", "100.00")):
            run_cli(
                db_path,
                "budget", "set", "--month", PURCHASE_DATE[:7],
                "--category", category, "--amount", amount,
            )

        run_cli(
            db_path,
            "split-set", str(purchase_id),
            "--item", "食品=200.00",
            "--item", "日用品=100.00",
            "--yes",
        )
        split_detail = run_cli(db_path, "splits", str(purchase_id)).stdout
        contains(split_detail, "食品", "购买拆分没有食品分类")
        contains(split_detail, "日用品", "购买拆分没有日用品分类")
        contains(split_detail, "合计：¥300.00", "购买拆分金额错误")

        refund_output = run_cli(
            db_path,
            "transaction", "refund", str(purchase_id),
            "--amount", "40.00", "--date", FIRST_REFUND_DATE,
            "--item", "日用品=40.00", "--yes",
        ).stdout
        refund_id = transaction_id(refund_output, "已登记已到账")

        income_output = run_cli(
            db_path,
            "transaction", "add", "--date", FIRST_REFUND_DATE,
            "--description", "工资收入验收", "--amount", "75.00",
            "--category", "工资", "--account", str(account_id),
        ).stdout
        transaction_id(income_output, "已记录真实交易")
        check_account_balance(db_path, account_id, "315.00")

        purchase_month = run_cli(
            db_path, "transaction", "summary", "--month", PURCHASE_DATE[:7]
        ).stdout
        contains(
            purchase_month,
            "普通收入 0.00 元｜到账退款 0.00 元｜总支出 300.00 元｜净现金流 -300.00 元",
            "消费月份现金流应包含原支出且不应把退款计入普通收入",
        )
        contains(
            purchase_month,
            "食品｜收入 0.00 元｜支出 200.00 元｜已退款 0.00 元｜待退款 0.00 元｜实际支出 200.00 元",
            "食品净支出金额错误",
        )
        contains(
            purchase_month,
            "日用品｜收入 0.00 元｜支出 100.00 元｜已退款 40.00 元｜待退款 0.00 元｜实际支出 60.00 元",
            "日用品退款抵扣金额错误",
        )
        contains(
            purchase_month,
            "食品｜预算 250.00 元｜已用 200.00 元｜剩余 50.00 元",
            "食品分类退款后的预算使用额错误",
        )
        contains(
            purchase_month,
            "日用品｜预算 100.00 元｜已用 60.00 元｜剩余 40.00 元",
            "日用品分类退款后的预算使用额错误",
        )

        budget_list = run_cli(
            db_path, "budget", "list", "--month", PURCHASE_DATE[:7]
        ).stdout
        contains(
            budget_list,
            "食品｜预算 250.00 元｜已用 200.00 元｜剩余 50.00 元",
            "食品预算列表没有反映已退款金额",
        )
        contains(
            budget_list,
            "日用品｜预算 100.00 元｜已用 60.00 元｜剩余 40.00 元",
            "日用品预算列表没有反映已退款金额",
        )

        refund_month = run_cli(
            db_path, "transaction", "summary", "--month", FIRST_REFUND_DATE[:7]
        ).stdout
        contains(
            refund_month,
            "普通收入 75.00 元｜到账退款 40.00 元｜总支出 0.00 元｜净现金流 115.00 元",
            "退款到账月份应与普通收入分列并分别计入现金流",
        )

        audit_purchase_records(
            db_path,
            account_id=account_id,
            expense_id=purchase_id,
            refund_ids=(refund_id,),
        )
        audit_allocations(
            db_path,
            purchase_id,
            {refund_id: (("日用品", 4_000),)},
        )

        before_rejected_refund = ledger_snapshot(db_path)
        rejected = run_cli(
            db_path,
            "transaction", "refund", str(purchase_id),
            "--amount", "61.00", "--date", FIRST_REFUND_DATE,
            "--item", "日用品=61.00", "--yes",
            expected_returncode=2,
        )
        require(
            "错误" in rejected.stdout + rejected.stderr,
            f"超出日用品剩余金额的退款应被拒绝：\n{rejected.stdout}{rejected.stderr}",
        )
        require(
            ledger_snapshot(db_path) == before_rejected_refund,
            "超额分类退款被拒后，交易、拆分、退款分配或关联记录发生变化",
        )
        check_account_balance(db_path, account_id, "315.00")

        installment_purchase_output = run_cli(
            db_path,
            "transaction", "add", "--date", INSTALLMENT_PURCHASE_DATE,
            "--description", INSTALLMENT_DESCRIPTION,
            "--amount", "-50.00", "--category", "食品",
            "--account", str(account_id),
        ).stdout
        installment_purchase_id = transaction_id(
            installment_purchase_output, "已记录真实交易"
        )

        first_installment_output = run_cli(
            db_path,
            "transaction", "refund", str(installment_purchase_id),
            "--amount", "20.00", "--date", FIRST_INSTALLMENT_DATE,
            "--yes",
        ).stdout
        first_installment_id = transaction_id(first_installment_output, "已登记已到账")

        final_installment_output = run_cli(
            db_path,
            "transaction", "refund", str(installment_purchase_id),
            "--amount", "30.00", "--date", FINAL_INSTALLMENT_DATE,
            "--yes",
        ).stdout
        final_installment_id = transaction_id(final_installment_output, "已登记已到账")

        final_detail = run_cli(
            db_path, "transaction", "detail", str(installment_purchase_id)
        ).stdout
        contains(final_detail, "已到账退款", "单分类消费详情没有逐笔显示到账退款")
        contains(
            final_detail,
            "原金额 50.00 元｜已到账 50.00 元｜待退款 0.00 元｜实际支出 0.00 元｜还可登记 0.00 元",
            "分期退款全额结清后的消费详情错误",
        )

        installment_month = run_cli(
            db_path, "transaction", "summary", "--month", INSTALLMENT_PURCHASE_DATE[:7]
        ).stdout
        contains(
            installment_month,
            "食品｜收入 0.00 元｜支出 50.00 元｜已退款 50.00 元｜待退款 0.00 元｜实际支出 0.00 元",
            "跨月分期退款没有合并抵扣原消费月份",
        )

        for refund_date, amount in (
            (FIRST_INSTALLMENT_DATE, "20.00"),
            (FINAL_INSTALLMENT_DATE, "30.00"),
        ):
            month_summary = run_cli(
                db_path, "transaction", "summary", "--month", refund_date[:7]
            ).stdout
            contains(
                month_summary,
                f"普通收入 0.00 元｜到账退款 {amount} 元",
                f"{refund_date[:7]} 的退款应独立计入退款现金流",
            )

        audit_allocations(
            db_path,
            installment_purchase_id,
            {
                first_installment_id: (("食品", 2_000),),
                final_installment_id: (("食品", 3_000),),
            },
        )
        check_account_balance(db_path, account_id, "315.00")

    print("购买退款冒烟通过：分类分配、超额拒绝、跨月分期、全额结清和独立 CLI 进程持久化均正确。")


if __name__ == "__main__":
    main()
