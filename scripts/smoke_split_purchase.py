#!/usr/bin/env python3
"""通过已安装的 pocket-ledger CLI 冒烟验证购买支出拆分。"""

from __future__ import annotations

import errno
import os
from datetime import date
from pathlib import Path
import re
import select
import shlex
import shutil
import subprocess
import tempfile
import time
import pty


CLI = os.environ.get("POCKET_LEDGER_CLI") or shutil.which("pocket-ledger")
AMOUNT = "128.60"
ORIGINAL_CATEGORY = "超市购物"
SPLITS = (
    "食品=80.10:食品采购",
    "日用品=48.50:日用品采购",
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def contains(output: str, expected: str, context: str) -> None:
    require(expected in output, f"{context}：缺少 {expected!r}\n实际输出：\n{output}")


def run_cli_interactive(
    command: list[str],
    stdin: str,
    child_env: dict[str, str],
    cwd: Path,
) -> subprocess.CompletedProcess[str]:
    master_fd, slave_fd = pty.openpty()
    process = subprocess.Popen(
        command,
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        cwd=cwd,
        env=child_env,
        close_fds=True,
    )
    os.close(slave_fd)
    output = bytearray()
    deadline = time.monotonic() + 45
    try:
        payload = stdin.encode()
        while payload:
            written = os.write(master_fd, payload)
            payload = payload[written:]

        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(command, 45, output=bytes(output))
            readable, _, _ = select.select([master_fd], [], [], min(remaining, 0.2))
            if readable:
                try:
                    chunk = os.read(master_fd, 4096)
                except OSError as error:
                    if error.errno == errno.EIO:
                        break
                    raise
                if not chunk:
                    break
                output.extend(chunk)
            elif process.poll() is not None:
                break
        returncode = process.wait(timeout=1)
    except BaseException:
        if process.poll() is None:
            process.kill()
        process.wait()
        raise
    finally:
        os.close(master_fd)

    text = bytes(output).decode("utf-8", errors="replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return subprocess.CompletedProcess(command, returncode, stdout=text, stderr="")


def run_cli(
    db_path: Path,
    *args: str,
    stdin: str | None = None,
    expected_returncode: int = 0,
    interactive: bool = False,
) -> subprocess.CompletedProcess[str]:
    command = [str(CLI), *args, "--db", str(db_path)]
    child_env = os.environ.copy()
    child_env.pop("PYTHONPATH", None)
    print(f"\n$ {shlex.join(command)}", flush=True)
    if stdin is not None:
        print("stdin:")
        print(stdin, end="" if stdin.endswith("\n") else "\n")

    if interactive:
        require(stdin is not None, "交互式 CLI 命令必须提供 stdin")
        result = run_cli_interactive(command, stdin, child_env, db_path.parent)
    else:
        result = subprocess.run(
            command,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=45,
            cwd=db_path.parent,
            env=child_env,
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

    require(
        result.returncode == expected_returncode,
        f"CLI 命令退出码应为 {expected_returncode}，实际为 {result.returncode}："
        f"{shlex.join(command)}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}",
    )
    return result


def check_unsplit_state(
    db_path: Path,
    transaction_id: int,
    account_id: int,
    day: str,
    month: str,
) -> None:
    detail = run_cli(db_path, "splits", str(transaction_id)).stdout
    contains(detail, "尚未拆分", "取消或金额不符后交易应保持未拆分")
    contains(detail, f"原分类 {ORIGINAL_CATEGORY}", "原交易分类没有保留")

    summary = run_cli(db_path, "transaction", "summary", "--month", month).stdout
    contains(summary, "总支出 128.60 元", "未拆分交易的月支出金额错误")
    contains(
        summary,
        f"{ORIGINAL_CATEGORY}｜收入 0.00 元｜支出 128.60 元｜已退款 0.00 元｜待退款 0.00 元｜实际支出 128.60 元",
        "原分类支出金额错误",
    )
    contains(
        summary,
        "食品｜预算 100.00 元｜已用 0.00 元｜剩余 100.00 元",
        "未拆分时食品预算不应被占用",
    )
    contains(
        summary,
        "日用品｜预算 60.00 元｜已用 0.00 元｜剩余 60.00 元",
        "未拆分时日用品预算不应被占用",
    )

    budgets = run_cli(db_path, "budget", "list", "--month", month).stdout
    contains(budgets, "食品｜预算 100.00 元｜已用 0.00 元｜剩余 100.00 元", "食品预算进度错误")
    contains(budgets, "日用品｜预算 60.00 元｜已用 0.00 元｜剩余 60.00 元", "日用品预算进度错误")
    check_purchase_identity(db_path, transaction_id, account_id, day, "371.40")


def check_split_state(
    db_path: Path,
    transaction_id: int,
    account_id: int,
    day: str,
    month: str,
) -> None:
    detail = run_cli(db_path, "splits", str(transaction_id)).stdout
    contains(detail, "食品  ¥80.10  （食品采购）", "拆分明细中的食品金额错误")
    contains(detail, "日用品  ¥48.50  （日用品采购）", "拆分明细中的日用品金额错误")
    contains(detail, "合计：¥128.60", "拆分明细合计应等于原支出")

    summary = run_cli(db_path, "transaction", "summary", "--month", month).stdout
    contains(summary, "总支出 128.60 元", "拆分不应改变月度总支出")
    contains(
        summary,
        "食品｜收入 0.00 元｜支出 80.10 元｜已退款 0.00 元｜待退款 0.00 元｜实际支出 80.10 元",
        "食品月度支出金额错误",
    )
    contains(
        summary,
        "日用品｜收入 0.00 元｜支出 48.50 元｜已退款 0.00 元｜待退款 0.00 元｜实际支出 48.50 元",
        "日用品月度支出金额错误",
    )
    require(
        f"{ORIGINAL_CATEGORY}｜收入" not in summary,
        f"拆分后原分类不应继续承担分类支出：\n{summary}",
    )
    contains(
        summary,
        "食品｜预算 100.00 元｜已用 80.10 元｜剩余 19.90 元",
        "月度摘要中的食品预算进度错误",
    )
    contains(
        summary,
        "日用品｜预算 60.00 元｜已用 48.50 元｜剩余 11.50 元",
        "月度摘要中的日用品预算进度错误",
    )

    budgets = run_cli(db_path, "budget", "list", "--month", month).stdout
    contains(budgets, "食品｜预算 100.00 元｜已用 80.10 元｜剩余 19.90 元", "食品预算进度错误")
    contains(budgets, "日用品｜预算 60.00 元｜已用 48.50 元｜剩余 11.50 元", "日用品预算进度错误")
    check_purchase_identity(db_path, transaction_id, account_id, day, "371.40")


def check_purchase_identity(
    db_path: Path,
    transaction_id: int,
    account_id: int,
    day: str,
    balance: str,
) -> None:
    transactions = run_cli(db_path, "transaction", "list").stdout
    rows = [line for line in transactions.splitlines() if line.startswith("#")]
    require(len(rows) == 1, f"拆分不应新增交易记录，实际交易列表为：\n{transactions}")
    expected = (
        f"#{transaction_id} {day}｜超市购物｜-128.60 元｜"
        f"{ORIGINAL_CATEGORY}｜拆分购买验收账户"
    )
    require(rows[0] == expected, f"原交易的身份、金额或账户发生变化：\n{rows[0]}")

    accounts = run_cli(db_path, "account", "list").stdout
    account_rows = [line for line in accounts.splitlines() if line.startswith("#")]
    require(len(account_rows) == 1, f"预期只有一个验收账户：\n{accounts}")
    expected_account = f"#{account_id} 拆分购买验收账户｜余额 {balance} 元"
    require(account_rows[0] == expected_account, f"账户余额错误：\n{account_rows[0]}")


def main() -> None:
    if not CLI:
        raise SystemExit(
            "前置条件未满足：找不到已安装的 pocket-ledger CLI。请先安装项目，"
            "并将其加入 PATH，或通过 POCKET_LEDGER_CLI 指定可执行文件。"
        )

    day = date.today().isoformat()
    month = day[:7]
    with tempfile.TemporaryDirectory(prefix="pocket-ledger-split-purchase-") as folder:
        db_path = Path(folder) / "ledger.sqlite3"

        account_output = run_cli(
            db_path,
            "account",
            "add",
            "--name",
            "拆分购买验收账户",
            "--opening-balance",
            "500.00",
        ).stdout
        account_match = re.search(r"已创建账户 #(\d+)", account_output)
        require(account_match is not None, f"无法读取账户编号：\n{account_output}")
        account_id = int(account_match.group(1))

        transaction_output = run_cli(
            db_path,
            "transaction",
            "add",
            "--date",
            day,
            "--description",
            "超市购物",
            "--amount",
            f"-{AMOUNT}",
            "--category",
            ORIGINAL_CATEGORY,
            "--account",
            str(account_id),
        ).stdout
        transaction_match = re.search(r"已记录真实交易 #(\d+)", transaction_output)
        require(transaction_match is not None, f"无法读取交易编号：\n{transaction_output}")
        transaction_id = int(transaction_match.group(1))

        for category, amount in (("食品", "100.00"), ("日用品", "60.00")):
            run_cli(
                db_path,
                "budget",
                "set",
                "--month",
                month,
                "--category",
                category,
                "--amount",
                amount,
            )

        cancelled = run_cli(
            db_path,
            "split-set",
            str(transaction_id),
            stdin="\n".join((*SPLITS, "", "取消", "")),
            interactive=True,
        ).stdout
        contains(cancelled, "拆分预览：", "取消前未显示拆分预览")
        contains(cancelled, "已取消拆分，账本未修改", "确认取消后不应修改账本")
        check_unsplit_state(db_path, transaction_id, account_id, day, month)

        mismatch = run_cli(
            db_path,
            "split-set",
            str(transaction_id),
            "--item",
            "食品=80.10:食品采购",
            "--item",
            "日用品=48.49:日用品采购",
            "--yes",
            expected_returncode=2,
        )
        contains(
            mismatch.stdout + mismatch.stderr,
            "差额（合计－原支出）：-¥0.01",
            "金额合计不符时应显示实际差额",
        )
        contains(
            mismatch.stdout + mismatch.stderr,
            "未写入账本",
            "金额合计不符时应拒绝保存",
        )
        check_unsplit_state(db_path, transaction_id, account_id, day, month)

        saved = run_cli(
            db_path,
            "split-set",
            str(transaction_id),
            "--item",
            SPLITS[0],
            "--item",
            SPLITS[1],
            stdin="确认\n",
            interactive=True,
        ).stdout
        contains(saved, "原金额：¥128.60", "确认前预览应显示原金额")
        contains(saved, "合计：¥128.60 / 原支出：¥128.60", "确认前预览金额合计错误")
        contains(saved, "差额（合计－原支出）：¥0.00", "确认前预览差额错误")
        contains(saved, "确认保存这份拆分？", "保存前应要求用户确认")
        contains(saved, "拆分已保存", "金额匹配的拆分没有保存")
        check_split_state(db_path, transaction_id, account_id, day, month)

    print("CLI 购买支出拆分冒烟通过：拒绝取消与不匹配金额，正确保存拆分、预算、余额及月度支出。")


if __name__ == "__main__":
    main()
