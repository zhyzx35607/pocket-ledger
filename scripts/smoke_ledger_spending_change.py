#!/usr/bin/env python3
"""通过已安装 CLI 验收截至日期的支出变化和账本字节级只读行为。"""

from __future__ import annotations

import csv
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "examples" / "spending_change" / "transactions.csv"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


@dataclass(frozen=True)
class Row:
    category: str
    base_cents: int
    current_cents: int
    delta_cents: int
    change: str


@dataclass(frozen=True)
class Group:
    currency: str
    total: Row
    categories: tuple[Row, ...]


def child_environment(work: Path) -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment.update({
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
        "TMPDIR": str(work / "tmp"),
        "HOME": str(work / "home"),
        "XDG_DATA_HOME": str(work / "data"),
        "XDG_CACHE_HOME": str(work / "cache"),
        "PIP_CACHE_DIR": str(work / "pip-cache"),
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    })
    for name in ("TMPDIR", "HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "PIP_CACHE_DIR"):
        Path(environment[name]).mkdir(parents=True, exist_ok=True)
    return environment


def installed_cli(work: Path, environment: dict[str, str]) -> Path:
    configured = os.environ.get("POCKET_LEDGER_CLI") or shutil.which("pocket-ledger")
    if configured:
        resolved = shutil.which(configured)
        executable = Path(resolved or configured).expanduser().resolve()
        require(executable.is_file() and os.access(executable, os.X_OK), "找不到可执行的已安装 CLI")
        return executable

    source = work / "source"
    source.mkdir()
    shutil.copy2(ROOT / "pyproject.toml", source)
    shutil.copytree(
        ROOT / "pocket_ledger", source / "pocket_ledger",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    virtualenv = work / "venv"
    commands = (
        [sys.executable, "-m", "venv", "--system-site-packages", str(virtualenv)],
        [str(virtualenv / "bin" / "python"), "-m", "pip", "install", "--no-deps",
         "--no-build-isolation", str(source)],
    )
    for command in commands:
        result = subprocess.run(
            command, cwd=work, env=environment, text=True, encoding="utf-8",
            capture_output=True, timeout=180,
        )
        require(result.returncode == 0, f"临时安装 CLI 失败：\n{result.stdout}\n{result.stderr}")
    executable = virtualenv / "bin" / "pocket-ledger"
    require(executable.is_file(), "临时环境缺少已安装 CLI")
    return executable


def ledger_bytes(db: Path) -> dict[str, bytes | None]:
    require(db.is_file(), "应先通过 CLI 初始化临时账本")
    return {
        suffix: path.read_bytes() if path.exists() else None
        for suffix in ("", "-wal", "-shm", "-journal")
        for path in (Path(str(db) + suffix),)
    }


class Runner:
    def __init__(self, cli: Path, work: Path, environment: dict[str, str]):
        self.cli = cli
        self.work = work
        self.environment = environment
        self.originals: dict[Path, dict[str, bytes | None]] = {}
        self.comparisons = 0
        self.commands = 0

    def command(self, db: Path, *arguments: str, expected_code: int = 0) -> subprocess.CompletedProcess[str]:
        environment = dict(self.environment, POCKET_LEDGER_DB=str(db))
        result = subprocess.run(
            [str(self.cli), *arguments, "--db", str(db)], cwd=self.work,
            env=environment, text=True, encoding="utf-8", capture_output=True, timeout=60,
        )
        self.commands += 1
        require(
            result.returncode == expected_code,
            f"CLI {' '.join(arguments)} 退出码 {result.returncode}，应为 {expected_code}：\n"
            f"{result.stdout}\n{result.stderr}",
        )
        return result

    def read_only(self, db: Path, *arguments: str, expected_code: int = 0) -> subprocess.CompletedProcess[str]:
        before = ledger_bytes(db)
        self.originals.setdefault(db, before)
        try:
            return self.command(db, *arguments, expected_code=expected_code)
        finally:
            require(ledger_bytes(db) == before, "只读命令改变了原账本或 SQLite 辅助文件字节")

    def compare(self, db: Path, as_of: str) -> str:
        result = self.read_only(db, "transaction", "spending-change", "--as-of", as_of)
        self.comparisons += 1
        return result.stdout

    def add(self, db: Path, day: str, category: str, amount: str, currency: str = "CNY") -> str:
        output = self.command(
            db, "transaction", "add", "--date", day, "--description", "合成" + category,
            "--category", category, "--amount", amount, "--currency", currency,
        ).stdout
        return record_id(output)

    def assert_originals(self) -> None:
        for db, original in self.originals.items():
            require(ledger_bytes(db) == original, f"账本 {db.name} 比较前后的文件字节不一致")


def record_id(output: str) -> str:
    match = re.search(r"#(\d+)", output)
    require(match is not None, f"CLI 没有返回交易或账户编号：{output}")
    return match.group(1)


def money_cents(value: str, currency: str) -> int:
    if currency == "CNY":
        require(value.endswith(" 元"), f"人民币金额缺少单位：{value}")
        value = value.removesuffix(" 元")
    elif currency:
        require(value.startswith(currency + " "), f"金额币种错误：{value}")
        value = value.removeprefix(currency + " ")
    require(re.fullmatch(r"-?\d[\d,]*\.\d{2}", value) is not None, f"金额格式错误：{value}")
    whole, fraction = value.replace(",", "").lstrip("-").split(".")
    cents = int(whole) * 100 + int(fraction)
    return -cents if value.startswith("-") else cents


def parse_row(cells: list[str], currency: str) -> Row:
    category, base, current, delta, change = cells
    if delta == "无变化":
        delta_cents = 0
    else:
        direction, separator, amount = delta.partition(" ")
        require(bool(separator) and direction in ("增加", "减少"), f"差额格式错误：{delta}")
        delta_cents = money_cents(amount, currency) * (1 if direction == "增加" else -1)
    return Row(category, money_cents(base, currency), money_cents(current, currency), delta_cents, change)


def assert_report(output: str, periods: tuple[str, str, str, str], expected: tuple[Group, ...]) -> None:
    base_start, base_end, current_start, current_end = periods
    require(
        re.findall(r"上月同期（基准）：(\d{4}-\d{2}-\d{2}) 至 (\d{4}-\d{2}-\d{2})（含首尾日期）", output)
        == [(base_start, base_end)],
        f"基准区间错误：{output}",
    )
    require(
        re.findall(r"本月截至日（对比）：(\d{4}-\d{2}-\d{2}) 至 (\d{4}-\d{2}-\d{2})（含首尾日期）", output)
        == [(current_start, current_end)],
        f"本期区间错误：{output}",
    )
    if base_end[-2:] != current_end[-2:]:
        require(f"截断至上月月末 {base_end}" in output, "短月边界没有说明实际截断日期")
    require(re.search(r"\b(?:nan|inf(?:inity)?)\b", output, re.IGNORECASE) is None, "输出无效百分比")
    require("不跨币种合计" in output, "缺少独立币种统计说明")
    parsed: list[tuple[str, list[Row]]] = []
    for line in output.splitlines():
        if line.startswith("金额币种｜"):
            parsed.append((line.partition("｜")[2], []))
        elif " | " in line:
            cells = [cell.strip() for cell in line.split(" | ")]
            require(len(cells) == 5, f"对比表列数错误：{line}")
            if cells[0] == "分类" or set(cells[0]) == {"-"}:
                continue
            if not parsed:
                parsed.append(("", []))
            parsed[-1][1].append(parse_row(cells, parsed[-1][0]))
    require([currency for currency, _ in parsed] == [group.currency for group in expected], "币种分组或顺序错误")
    for (currency, rows), group in zip(parsed, expected):
        require(rows == [group.total, *group.categories], f"{currency or '空账本'} 金额、分类或排序错误：{rows}")
        require(bool(rows) and rows[0].category == "总计", "缺少独立币种总计")
        categories = rows[1:]
        require(categories == sorted(categories, key=lambda item: (-item.delta_cents, item.category)), "分类贡献未降序排列")
        for row in rows:
            require(row.current_cents - row.base_cents == row.delta_cents, "分类或总计差额算术错误")
        for field in ("base_cents", "current_cents", "delta_cents"):
            require(sum(getattr(row, field) for row in categories) == getattr(rows[0], field), "分类贡献未与总计守恒")


def seed_sample(runner: Runner, db: Path) -> None:
    identities = {}
    with SAMPLE.open(encoding="utf-8", newline="") as sample:
        for item in csv.DictReader(sample):
            output = runner.command(
                db, "transaction", "add", "--date", item["date"],
                "--description", item["description"], "--amount", item["amount"],
                "--category", item["category"], "--currency", "CNY",
            ).stdout
            identities[item["id"]] = record_id(output)
    runner.command(
        db, "transaction", "refund", identities["books-april"], "--amount", "20.00",
        "--date", "2026-05-05", "--description", "合成已到账退款", "--yes",
    )
    runner.command(
        db, "transaction", "refund", identities["food-this-week"], "--amount", "10.00",
        "--date", "2026-05-31", "--description", "合成待退款", "--pending", "--yes",
    )
    accounts = [
        record_id(runner.command(db, "account", "add", "--name", name, "--opening-balance", "1000").stdout)
        for name in ("合成现金", "合成银行卡")
    ]
    runner.command(
        db, "transfer", "add", "--from-account", accounts[0], "--to-account", accounts[1],
        "--amount", "77.00", "--date", "2026-05-31", "--note", "合成账户调拨",
    )


def check_sample(runner: Runner) -> str:
    db = runner.work / "sample.sqlite3"
    seed_sample(runner, db)
    output = runner.compare(db, "2026-05-31")
    assert_report(output, ("2026-04-01", "2026-04-30", "2026-05-01", "2026-05-31"), (
        Group("CNY", Row("总计", 40000, 50000, 10000, "上升 25.0%"), (
            Row("餐饮", 20000, 30000, 10000, "上升 50.0%"),
            Row("购物", 0, 7000, 7000, "新增支出"),
            Row("娱乐", 0, 6000, 6000, "新增支出"),
            Row("订阅", 3000, 3000, 0, "无变化"),
            Row("交通", 10000, 4000, -6000, "下降 60.0%"),
            Row("书籍", 7000, 0, -7000, "下降 100.0%"),
        )),
    ))
    assert_report(runner.compare(db, "2026-05-15"), ("2026-04-01", "2026-04-15", "2026-05-01", "2026-05-15"), (
        Group("CNY", Row("总计", 33000, 24000, -9000, "下降 27.3%"), (
            Row("购物", 0, 7000, 7000, "新增支出"),
            Row("订阅", 3000, 3000, 0, "无变化"),
            Row("餐饮", 20000, 14000, -6000, "下降 30.0%"),
            Row("交通", 10000, 0, -10000, "下降 100.0%"),
        )),
    ))
    for invalid in ("2026-02-30", "2026-5-31", "not-a-date"):
        result = runner.read_only(db, "transaction", "spending-change", "--as-of", invalid, expected_code=2)
        require("YYYY-MM-DD" in result.stderr, "无效日期没有明确格式错误")
    print("PASS 合成示例：CNY 400.00 → 500.00，增加 100.00，上升 25.0%；分类贡献及排序守恒")
    print("PASS 月中同期：2026-04-01…04-15 对比 2026-05-01…05-15，CNY 330.00 → 240.00")
    return output


def check_boundaries(runner: Runner) -> None:
    scenarios = (
        ("short", "2026-03-30", ("2026-02-01", "2026-02-28", "2026-03-01", "2026-03-30"), (
            ("2026-01-31", "-999.00"), ("2026-02-01", "-10.00"), ("2026-02-28", "-20.00"),
            ("2026-03-01", "-40.00"), ("2026-03-30", "-50.00"), ("2026-03-31", "-999.00"),
        ), Row("总计", 3000, 9000, 6000, "上升 200.0%")),
        ("leap", "2024-03-31", ("2024-02-01", "2024-02-29", "2024-03-01", "2024-03-31"), (
            ("2024-02-28", "-12.00"), ("2024-02-29", "-23.00"),
            ("2024-03-01", "-34.00"), ("2024-03-31", "-45.00"), ("2024-04-01", "-999.00"),
        ), Row("总计", 3500, 7900, 4400, "上升 125.7%")),
        ("year", "2025-01-02", ("2024-12-01", "2024-12-02", "2025-01-01", "2025-01-02"), (
            ("2024-12-02", "-7.00"), ("2024-12-03", "-8.00"),
            ("2025-01-02", "-9.00"), ("2025-01-03", "-10.00"),
        ), Row("总计", 700, 900, 200, "上升 28.6%")),
    )
    for name, cutoff, periods, transactions, total in scenarios:
        db = runner.work / f"{name}.sqlite3"
        for day, amount in transactions:
            runner.add(db, day, "边界", amount)
        category = Row("边界", total.base_cents, total.current_cents, total.delta_cents, total.change)
        assert_report(runner.compare(db, cutoff), periods, (Group("CNY", total, (category,)),))
    print("PASS 日期边界：短月 2026-02-28、闰日 2024-02-29、跨年同期及区间首尾")


def check_zero_baselines(runner: Runner) -> None:
    empty = runner.work / "empty.sqlite3"
    runner.command(empty, "transaction", "list")
    output = runner.compare(empty, "2026-06-10")
    assert_report(output, ("2026-05-01", "2026-05-10", "2026-06-01", "2026-06-10"), (
        Group("", Row("总计", 0, 0, 0, "无变化"), ()),
    ))
    require("无分类净支出" in output, "空账本缺少无支出说明")
    db = runner.work / "new-category.sqlite3"
    runner.add(db, "2026-06-10", "新分类", "-12.34")
    assert_report(runner.compare(db, "2026-06-10"), ("2026-05-01", "2026-05-10", "2026-06-01", "2026-06-10"), (
        Group("CNY", Row("总计", 0, 1234, 1234, "新增支出"), (Row("新分类", 0, 1234, 1234, "新增支出"),)),
    ))
    assert_report(runner.compare(db, "2026-07-10"), ("2026-06-01", "2026-06-10", "2026-07-01", "2026-07-10"), (
        Group("CNY", Row("总计", 1234, 0, -1234, "下降 100.0%"), (Row("新分类", 1234, 0, -1234, "下降 100.0%"),)),
    ))
    print("PASS 零基数：两期为零无伪造分类，新支出无无穷百分比，仅上期有支出下降 100.0%")


def check_currencies_and_splits(runner: Runner) -> None:
    db = runner.work / "currencies-splits.sqlite3"
    for day, amount, items, refund_items, refund_amount in (
        ("2026-04-15", "-100.00", ("餐饮=60", "交通=40"), ("餐饮=10", "交通=10"), "20.00"),
        ("2026-05-15", "-120.00", ("餐饮=30", "交通=90"), ("餐饮=5", "交通=5"), "10.00"),
    ):
        identity = runner.add(db, day, "不应出现原分类", amount)
        runner.command(db, "split-set", identity, "--item", items[0], "--item", items[1], "--yes")
        runner.command(
            db, "transaction", "refund", identity, "--amount", refund_amount, "--date", "2026-06-01",
            "--item", refund_items[0], "--item", refund_items[1], "--yes",
        )
    runner.command(
        db, "transaction", "refund", identity, "--amount", "5.00", "--date", "2026-05-15",
        "--item", "餐饮=5", "--pending", "--yes",
    )
    for day, category, amount in (
        ("2026-04-15", "订阅", "-5.00"), ("2026-05-15", "订阅", "-8.00"),
        ("2026-04-15", "书籍", "-2.00"), ("2026-05-15", "书籍", "-5.00"),
    ):
        runner.add(db, day, category, amount, "USD")
    runner.add(db, "2026-04-16", "范围外", "-999.00")
    runner.add(db, "2026-05-16", "范围外", "-999.00")
    unlinked = runner.add(db, "2026-05-15", "已解除关联原消费", "-9.00")
    refund_output = runner.command(
        db, "transaction", "refund", unlinked, "--amount", "9.00", "--date", "2026-05-15", "--yes",
    ).stdout
    refund_ids = re.findall(r"#(\d+)", refund_output)
    require(bool(refund_ids), "创建退款后未返回退款编号")
    runner.command(db, "transaction", "refund-unlink", refund_ids[-1])
    assert_report(runner.compare(db, "2026-05-15"), ("2026-04-01", "2026-04-15", "2026-05-01", "2026-05-15"), (
        Group("CNY", Row("总计", 8000, 11900, 3900, "上升 48.8%"), (
            Row("交通", 3000, 8500, 5500, "上升 183.3%"),
            Row("已解除关联原消费", 0, 900, 900, "新增支出"),
            Row("餐饮", 5000, 2500, -2500, "下降 50.0%"),
        )),
        Group("USD", Row("总计", 700, 1300, 600, "上升 85.7%"), (
            Row("书籍", 200, 500, 300, "上升 150.0%"),
            Row("订阅", 500, 800, 300, "上升 60.0%"),
        )),
    ))
    print("PASS 多币种独立总计、同额排序、拆分分类、指定退款分配、待退款及未关联退款排除")


def main() -> int:
    temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser().resolve()
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pocket-ledger-spending-change-", dir=temp_root) as directory:
        work = Path(directory)
        try:
            environment = child_environment(work)
            runner = Runner(installed_cli(work, environment), work, environment)
            sample_output = check_sample(runner)
            check_boundaries(runner)
            check_zero_baselines(runner)
            check_currencies_and_splits(runner)
            runner.assert_originals()
            print(f"PASS 原账本及辅助文件字节完全一致：{len(runner.originals)} 个账本，{runner.comparisons} 次比较")
            print(f"PASS 真实已安装 CLI：{runner.commands} 条命令；未导入汇总函数或直接写入数据库")
            print("脱敏 CLI 输出（全部为合成账目）：")
            print(sample_output, end="" if sample_output.endswith("\n") else "\n")
        except (AssertionError, OSError, subprocess.SubprocessError) as error:
            message = str(error).replace(str(work), "$TMPDIR/<smoke>").replace(str(ROOT), "$REPO")
            message = message.replace(str(temp_root), "$TMPDIR")
            print(f"FAIL {message}", file=sys.stderr)
            print(f"完成时间：{datetime.now().astimezone().isoformat(timespec='seconds')}；退出码：1", file=sys.stderr)
            return 1
    print(f"完成时间：{datetime.now().astimezone().isoformat(timespec='seconds')}；退出码：0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
