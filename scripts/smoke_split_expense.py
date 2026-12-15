#!/usr/bin/env python3
"""用已安装的 pocket-ledger CLI 验证支出分类拆分与预算进度。"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile


CLI = os.environ.get("POCKET_LEDGER_CLI") or shutil.which("pocket-ledger")
AMOUNT = "128.50"
ORIGINAL_CATEGORY = "超市购物"
INITIAL_SPLITS = (
    "食品=88.50:蔬菜、水果和牛奶",
    "日用品=40.00:清洁用品",
)
EDITED_SPLITS = (
    "食品=90.00:核对后的食品金额",
    "日用品=38.50:核对后的日用品金额",
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def contains(output: str, expected: str, context: str) -> None:
    require(expected in output, f"{context}：缺少 {expected!r}\n实际输出：\n{output}")


def run_cli(db_path: Path, *args: str, stdin: str | None = None) -> str:
    command = [str(CLI), *args, "--db", str(db_path)]
    child_env = os.environ.copy()
    child_env.pop("PYTHONPATH", None)
    print(f"\n$ {shlex.join(command)}", flush=True)
    if stdin is not None:
        print("stdin:")
        print(stdin, end="" if stdin.endswith("\n") else "\n")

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

    if result.returncode:
        raise AssertionError(
            f"CLI 命令退出码为 {result.returncode}：{shlex.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result.stdout


def check_list(db_path: Path, transaction_id: int, day: str) -> str:
    output = run_cli(db_path, "transaction", "list")
    rows = [line for line in output.splitlines() if line.startswith("#")]
    require(len(rows) == 1, f"拆分不应新增交易记录，实际交易列表为：\n{output}")
    expected = (
        f"#{transaction_id} {day}｜超市购物｜-128.50 元｜"
        f"{ORIGINAL_CATEGORY}｜未归属"
    )
    require(rows[0] == expected, f"交易身份、金额或分类发生变化：\n{rows[0]}")
    return output


def check_original_state(db_path: Path, transaction_id: int, month: str, day: str) -> None:
    detail = run_cli(db_path, "splits", str(transaction_id))
    contains(detail, "尚未拆分", "撤销或取消后交易应保持未拆分")
    contains(detail, f"原分类 {ORIGINAL_CATEGORY}", "原始分类没有保留")

    summary = run_cli(db_path, "transaction", "summary", "--month", month)
    contains(summary, "总支出 128.50 元", "月度总支出应等于原始交易金额")
    contains(
        summary,
        f"{ORIGINAL_CATEGORY}｜收入 0.00 元｜支出 128.50 元｜已退款 0.00 元｜待退款 0.00 元｜实际支出 128.50 元",
        "分类支出未恢复原分类",
    )
    contains(summary, "食品｜预算 100.00 元｜已用 0.00 元｜剩余 100.00 元", "食品预算不应被未拆分支出占用")
    contains(summary, "日用品｜预算 50.00 元｜已用 0.00 元｜剩余 50.00 元", "日用品预算不应被未拆分支出占用")

    budget = run_cli(db_path, "budget", "--month", month)
    contains(budget, "食品｜预算 100.00 元｜已用 0.00 元｜剩余 100.00 元", "食品预算进度错误")
    contains(budget, "日用品｜预算 50.00 元｜已用 0.00 元｜剩余 50.00 元", "日用品预算进度错误")
    check_list(db_path, transaction_id, day)


def check_split_state(
    db_path: Path,
    transaction_id: int,
    month: str,
    day: str,
    food_amount: str,
    household_amount: str,
    food_remaining: str,
    household_remaining: str,
) -> None:
    detail = run_cli(db_path, "splits", str(transaction_id))
    contains(detail, "食品", "拆分明细缺少食品分类")
    contains(detail, f"¥{food_amount}", "拆分明细中的食品金额错误")
    contains(detail, "日用品", "拆分明细缺少日用品分类")
    contains(detail, f"¥{household_amount}", "拆分明细中的日用品金额错误")
    contains(detail, "合计：¥128.50", "拆分明细合计应等于原支出")

    summary = run_cli(db_path, "transaction", "summary", "--month", month)
    contains(summary, "总支出 128.50 元", "拆分不应改变月度总支出")
    contains(
        summary,
        f"食品｜收入 0.00 元｜支出 {food_amount} 元｜已退款 0.00 元｜待退款 0.00 元｜实际支出 {food_amount} 元",
        "食品分类统计金额错误",
    )
    contains(
        summary,
        f"日用品｜收入 0.00 元｜支出 {household_amount} 元｜已退款 0.00 元｜待退款 0.00 元｜实际支出 {household_amount} 元",
        "日用品分类统计金额错误",
    )
    require(
        f"{ORIGINAL_CATEGORY}｜收入" not in summary,
        f"拆分后原分类不应继续承担分类支出：\n{summary}",
    )
    contains(
        summary,
        f"食品｜预算 100.00 元｜已用 {food_amount} 元｜剩余 {food_remaining} 元",
        "月度摘要中的食品预算进度错误",
    )
    contains(
        summary,
        f"日用品｜预算 50.00 元｜已用 {household_amount} 元｜剩余 {household_remaining} 元",
        "月度摘要中的日用品预算进度错误",
    )

    budget = run_cli(db_path, "budget", "--month", month)
    contains(
        budget,
        f"食品｜预算 100.00 元｜已用 {food_amount} 元｜剩余 {food_remaining} 元",
        "食品预算进度错误",
    )
    contains(
        budget,
        f"日用品｜预算 50.00 元｜已用 {household_amount} 元｜剩余 {household_remaining} 元",
        "日用品预算进度错误",
    )
    check_list(db_path, transaction_id, day)


def main() -> None:
    if not CLI:
        raise SystemExit(
            "前置条件未满足：找不到已安装的 pocket-ledger CLI。请先安装项目，"
            "并将其加入 PATH，或通过 POCKET_LEDGER_CLI 指定可执行文件。"
        )

    day = date.today().isoformat()
    month = day[:7]
    with tempfile.TemporaryDirectory(prefix="pocket-ledger-split-expense-") as folder:
        db_path = Path(folder) / "ledger.sqlite3"

        created = run_cli(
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
        )
        match = re.search(r"已记录真实交易 #(\d+)", created)
        require(match is not None, f"无法从交易录入结果读取交易编号：\n{created}")
        transaction_id = int(match.group(1))

        for category, amount in (("食品", "100"), ("日用品", "50")):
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
            stdin="\n".join((*INITIAL_SPLITS, "", "取消", "")),
        )
        contains(cancelled, "逐项输入 分类=金额[:备注]", "拆分录入提示不完整")
        contains(cancelled, "拆分预览：", "取消前未显示拆分预览")
        contains(cancelled, "食品  ¥88.50（蔬菜、水果和牛奶）", "取消预览缺少食品拆分项")
        contains(cancelled, "日用品  ¥40.00（清洁用品）", "取消预览缺少日用品拆分项")
        contains(
            cancelled,
            "合计：¥128.50 / 原支出：¥128.50",
            "取消预览未完整显示拆分总额",
        )
        contains(cancelled, "已取消拆分，账本未修改", "拒绝预览后应取消且不修改账本")
        check_original_state(db_path, transaction_id, month, day)

        saved = run_cli(
            db_path,
            "split-set",
            str(transaction_id),
            stdin="\n".join((*INITIAL_SPLITS, "", "确认", "")),
        )
        contains(saved, "拆分预览：", "保存前未显示拆分预览")
        contains(saved, "请输入“确认”保存", "交互流程未要求明确确认")
        contains(saved, "拆分已保存", "交互录入的拆分没有保存")
        check_split_state(
            db_path, transaction_id, month, day,
            "88.50", "40.00", "11.50", "10.00",
        )

        edited = run_cli(
            db_path,
            "split-set",
            str(transaction_id),
            "--item",
            EDITED_SPLITS[0],
            "--item",
            EDITED_SPLITS[1],
            "--yes",
        )
        contains(edited, "拆分预览：", "命令行修改前未显示拆分预览")
        require(
            "请输入“确认”保存" not in edited,
            f"指定 --yes 后仍要求交互确认：\n{edited}",
        )
        require(
            "拆分项 1>" not in edited,
            f"指定所有 --item 后仍进入了交互录入：\n{edited}",
        )
        for item in INITIAL_SPLITS:
            contains(edited, item.split(":", 1)[0].split("=", 1)[0], "修改预览未显示新分类")
        for item in EDITED_SPLITS:
            category, detail = item.split("=", 1)
            amount, note = detail.split(":", 1)
            contains(edited, f"{category}  ¥{amount}（{note}）", "修改预览未显示新拆分内容")
        contains(edited, "拆分已保存", "命令行确认后的修改没有保存")
        check_split_state(
            db_path, transaction_id, month, day,
            "90.00", "38.50", "10.00", "11.50",
        )

        undone = run_cli(db_path, "split-undo", str(transaction_id))
        contains(undone, "已撤销拆分", "撤销命令未报告成功")
        check_original_state(db_path, transaction_id, month, day)

    print("CLI 支出分类拆分交互端到端冒烟通过")


if __name__ == "__main__":
    main()
