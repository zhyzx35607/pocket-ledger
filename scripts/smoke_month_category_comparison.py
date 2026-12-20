#!/usr/bin/env python3
"""用隔离账本冒烟验证月度分类同期/整月对比。"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
BASE_MONTH = "2024-12"
COMPARISON_MONTH = "2025-01"
AS_OF = "2025-01-15"
EMPTY_BASE_MONTH = "2000-01"
EMPTY_COMPARISON_MONTH = "2000-02"
SAME_PERIOD_CATEGORIES = {
    "新增分类": (0, 5000, 5000),
    "未分类": (2000, 3000, 1000),
    "基准侧分类": (6000, 0, -6000),
    "餐饮": (72000, 60000, -12000),
    "杂货": (18000, 0, -18000),
}
FULL_MONTH_CATEGORIES = {
    "新增分类": (0, 12000, 12000),
    "未分类": (2000, 3000, 1000),
    "餐饮": (82000, 80000, -2000),
    "基准侧分类": (6000, 0, -6000),
    "杂货": (18000, 0, -18000),
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _child_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["PYTHONNOUSERSITE"] = "1"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return environment


def _port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _installed_cli(work: Path) -> Path:
    configured_cli = os.environ.get("POCKET_LEDGER_CLI")
    if configured_cli:
        resolved = shutil.which(configured_cli)
        cli = Path(resolved or configured_cli).expanduser().resolve()
        if not cli.is_file() or not os.access(cli, os.X_OK):
            raise SystemExit(f"POCKET_LEDGER_CLI 不是可执行文件：{configured_cli}")
        return cli

    venv = work / "venv"
    subprocess.run(
        [sys.executable, "-m", "venv", str(venv)],
        cwd=work,
        env=_child_environment(),
        check=True,
        timeout=180,
    )
    python = venv / "bin" / "python"
    subprocess.run(
        [str(python), "-m", "pip", "install", "--no-deps", str(ROOT)],
        cwd=work,
        env=_child_environment(),
        check=True,
        timeout=180,
    )
    cli = venv / "bin" / "pocket-ledger"
    require(cli.is_file(), f"安装后找不到 pocket-ledger CLI：{cli}")
    return cli


def _run_cli(cli: Path, db_path: Path, *arguments: str) -> str:
    command = [str(cli), *arguments, "--db", str(db_path)]
    result = subprocess.run(
        command,
        cwd=db_path.parent,
        env=_child_environment(),
        text=True,
        capture_output=True,
        timeout=45,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"CLI 命令失败，退出码 {result.returncode}：{' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result.stdout


def _add_transaction(
    cli: Path,
    db_path: Path,
    day: str,
    description: str,
    amount: str,
    category: str | None = None,
) -> int:
    arguments = [
        "transaction", "add", "--date", day, "--description", description,
        "--amount", amount,
    ]
    if category is not None:
        arguments.extend(("--category", category))
    output = _run_cli(cli, db_path, *arguments)
    match = re.search(r"已记录真实交易 #(\d+)", output)
    require(match is not None, f"无法读取交易编号：\n{output}")
    return int(match.group(1))


def _seed_ledger(cli: Path, db_path: Path) -> None:
    split_id = _add_transaction(
        cli, db_path, f"{BASE_MONTH}-15", "拆分月度消费", "-1000", "临时分类"
    )
    _run_cli(
        cli,
        db_path,
        "split-set", str(split_id), "--item", "餐饮=800", "--item", "杂货=200", "--yes",
    )
    _run_cli(
        cli,
        db_path,
        "transaction", "refund", str(split_id), "--amount", "100",
        "--date", f"{COMPARISON_MONTH}-01", "--description", "跨月拆分退款",
        "--item", "餐饮=80", "--item", "杂货=20", "--yes",
    )
    _add_transaction(
        cli, db_path, f"{BASE_MONTH}-14", "仅基准月分类消费", "-60", "基准侧分类"
    )
    _add_transaction(cli, db_path, f"{BASE_MONTH}-15", "基准月默认分类消费", "-20")
    _add_transaction(
        cli, db_path, f"{COMPARISON_MONTH}-10", "对比月餐饮消费", "-600", "餐饮"
    )
    _add_transaction(
        cli, db_path, f"{COMPARISON_MONTH}-11", "新增分类消费", "-50", "新增分类"
    )
    _add_transaction(cli, db_path, f"{COMPARISON_MONTH}-12", "对比月默认分类消费", "-30")
    _add_transaction(
        cli, db_path, f"{BASE_MONTH}-20", "月底餐饮消费", "-100", "餐饮"
    )
    _add_transaction(
        cli, db_path, f"{COMPARISON_MONTH}-16", "月底新增分类消费", "-70", "新增分类"
    )
    _add_transaction(
        cli, db_path, f"{COMPARISON_MONTH}-20", "对比月月底餐饮消费", "-200", "餐饮"
    )


def _snapshot_database(db_path: Path) -> str:
    uri = f"file:{urllib.parse.quote(str(db_path))}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        snapshot: dict[str, list[list[Any]]] = {}
        for table in tables:
            quoted_table = '"' + table.replace('"', '""') + '"'
            rows = [list(row) for row in connection.execute(f"SELECT * FROM {quoted_table}")]
            snapshot[table] = sorted(
                rows,
                key=lambda row: json.dumps(
                    row, ensure_ascii=False, sort_keys=True, default=str
                ),
            )
        return json.dumps(snapshot, ensure_ascii=False, sort_keys=True, default=str)


def _comparison_arguments(period: str) -> tuple[str, ...]:
    return (
        "transaction", "compare-months", "--months", BASE_MONTH, COMPARISON_MONTH,
        "--period", period, "--as-of", AS_OF,
    )


def _assert_cli_categories(
    output: str,
    expected: dict[str, tuple[int, int, int]],
) -> None:
    labels = [
        line.split(" | ", 1)[0]
        for line in output.splitlines()
        if " | " in line and line.split(" | ", 1)[0] in expected
    ]
    require(labels == list(expected), f"CLI 分类排序错误：{labels}，预期 {list(expected)}")


def _check_cli(cli: Path, db_path: Path) -> tuple[str, str]:
    same = _run_cli(cli, db_path, *_comparison_arguments("same_period"))
    for expected in (
        f"月度分类净支出对比（按原消费月份）：{BASE_MONTH} → {COMPARISON_MONTH}",
        f"比较范围：截至同期；基准月 {BASE_MONTH}-01 至 {BASE_MONTH}-15；"
        f"对比月 {COMPARISON_MONTH}-01 至 {COMPARISON_MONTH}-15。",
        "总计 | 980.00 元 | 680.00 元 | 减少 300.00 元 | 下降 30.6%",
        "已到账退款按原消费月份抵扣一次",
        "本命令不提供趋势或商户统计",
        "此命令只读，不修改账本",
    ):
        require(expected in same, f"同期 CLI 输出缺少 {expected!r}：\n{same}")
    _assert_cli_categories(same, SAME_PERIOD_CATEGORIES)

    full = _run_cli(cli, db_path, *_comparison_arguments("full_month"))
    for expected in (
        f"比较范围：完整月份；基准月 {BASE_MONTH}-01 至 {BASE_MONTH}-31；"
        f"对比月 {COMPARISON_MONTH}-01 至 {COMPARISON_MONTH}-31。",
        "总计 | 1,080.00 元 | 950.00 元 | 减少 130.00 元 | 下降 12.0%",
    ):
        require(expected in full, f"整月 CLI 输出缺少 {expected!r}：\n{full}")
    _assert_cli_categories(full, FULL_MONTH_CATEGORIES)

    same_detail = _run_cli(
        cli, db_path, *_comparison_arguments("same_period"), "--category", "餐饮"
    )
    for expected in (
        "分类明细：餐饮",
        f"{BASE_MONTH}（基准月）｜分类净支出 720.00 元",
        f"{COMPARISON_MONTH}（对比月）｜分类净支出 600.00 元",
        "拆分月度消费｜原支出 800.00 元｜退款抵扣 80.00 元｜分类净贡献 720.00 元",
        f"{COMPARISON_MONTH}-01｜跨月拆分退款｜80.00 元",
    ):
        require(expected in same_detail, f"同期 CLI 餐饮明细缺少 {expected!r}：\n{same_detail}")
    require("月底餐饮消费" not in same_detail, "同期 CLI 错误包含截止日后的基准月交易")

    full_detail = _run_cli(
        cli, db_path, *_comparison_arguments("full_month"), "--category", "餐饮"
    )
    for expected in (
        f"{BASE_MONTH}（基准月）｜分类净支出 820.00 元",
        f"{COMPARISON_MONTH}（对比月）｜分类净支出 800.00 元",
        "月底餐饮消费｜原支出 100.00 元｜退款抵扣 0.00 元｜分类净贡献 100.00 元",
        "对比月月底餐饮消费｜原支出 200.00 元｜退款抵扣 0.00 元｜分类净贡献 200.00 元",
    ):
        require(expected in full_detail, f"整月 CLI 餐饮明细缺少 {expected!r}：\n{full_detail}")

    empty = _run_cli(
        cli,
        db_path,
        "transaction", "compare-months", "--months", EMPTY_BASE_MONTH,
        EMPTY_COMPARISON_MONTH, "--period", "same_period", "--as-of", AS_OF,
    )
    require(
        "总计 | 0.00 元 | 0.00 元 | 无变化 | 无变化" in empty,
        f"空月份 CLI 对比结果不正确：\n{empty}",
    )
    return same, full


def _json(url: str, path: str) -> dict[str, Any]:
    with urllib.request.urlopen(url + path, timeout=10) as response:
        require(response.status == 200, f"HTTP {path} 返回状态 {response.status}")
        return json.loads(response.read().decode("utf-8"))


def _query(period: str, category: str | None = None) -> str:
    values = {
        "month": COMPARISON_MONTH,
        "base_month": BASE_MONTH,
        "period": period,
        "as_of": AS_OF,
    }
    if category is not None:
        values["category"] = category
    return urllib.parse.urlencode(values)


def _check_api(url: str) -> tuple[dict[str, Any], dict[str, Any]]:
    same = _json(url, f"/api/month-category-comparison?{_query('same_period')}")
    require(same["month"] == COMPARISON_MONTH, "API 返回的对比月错误")
    require(same["base_month"] == BASE_MONTH, "API 返回的基准月错误")
    require(same["period"] == "same_period", "API 同期比较口径错误")
    require(
        (same["base_start_date"], same["base_end_date"], same["start_date"], same["end_date"])
        == (f"{BASE_MONTH}-01", f"{BASE_MONTH}-15", f"{COMPARISON_MONTH}-01", f"{COMPARISON_MONTH}-15"),
        f"API 同期日期范围错误：{same}",
    )
    _assert_api_categories(same, SAME_PERIOD_CATEGORIES, 98000, 68000)

    full = _json(url, f"/api/month-category-comparison?{_query('full_month')}")
    require(full["period"] == "full_month", "API 整月比较口径错误")
    require(
        (full["base_end_date"], full["end_date"]) == (f"{BASE_MONTH}-31", f"{COMPARISON_MONTH}-31"),
        f"API 整月日期范围错误：{full}",
    )
    _assert_api_categories(full, FULL_MONTH_CATEGORIES, 108000, 95000)

    details = _json(
        url, f"/api/month-category-comparison/transactions?{_query('same_period', '餐饮')}"
    )
    require(details["category"] == "餐饮", "交易明细 API 返回的分类错误")
    require(details["period"] == "same_period", "分类明细 API 同期比较口径错误")
    base_details = details["base_transactions"]
    comparison_details = details["comparison_transactions"]
    require(
        [item["description"] for item in base_details] == ["拆分月度消费"],
        f"同期基准月餐饮分类明细错误：{base_details}",
    )
    require(
        [item["description"] for item in comparison_details] == ["对比月餐饮消费"],
        f"同期对比月餐饮分类明细错误：{comparison_details}",
    )
    split_expense = base_details[0]
    require(
        (split_expense["gross_expense_cents"], split_expense["refund_cents"], split_expense["amount_cents"])
        == (80000, 8000, 72000),
        f"拆分消费分类明细金额错误：{split_expense}",
    )
    require(
        len(split_expense["refunds"]) == 1
        and (
            split_expense["refunds"][0]["date"],
            split_expense["refunds"][0]["description"],
            split_expense["refunds"][0]["amount_cents"],
        ) == (f"{COMPARISON_MONTH}-01", "跨月拆分退款", 8000),
        f"跨月退款明细没有保留实际到账日期或金额：{split_expense}",
    )
    require(
        sum(item["amount_cents"] for item in base_details) == 72000,
        "餐饮同期基准月交易明细合计应为 72000 分",
    )
    full_details = _json(
        url, f"/api/month-category-comparison/transactions?{_query('full_month', '餐饮')}"
    )
    require(
        [item["description"] for item in full_details["base_transactions"]]
        == ["拆分月度消费", "月底餐饮消费"],
        f"整月基准月餐饮明细缺少月底交易：{full_details}",
    )
    require(
        [item["description"] for item in full_details["comparison_transactions"]]
        == ["对比月餐饮消费", "对比月月底餐饮消费"],
        f"整月对比月餐饮明细缺少月底交易：{full_details}",
    )

    empty_query = urllib.parse.urlencode({
        "month": EMPTY_COMPARISON_MONTH,
        "base_month": EMPTY_BASE_MONTH,
        "period": "same_period",
        "as_of": AS_OF,
    })
    empty = _json(url, f"/api/month-category-comparison?{empty_query}")
    require(
        empty["total_cents"] == 0
        and empty["base_total_cents"] == 0
        and empty["delta_cents"] == 0
        and empty["categories"] == [],
        f"空月份 API 结果不正确：{empty}",
    )
    return same, details


def _assert_api_categories(
    comparison: dict[str, Any],
    expected: dict[str, tuple[int, int, int]],
    expected_base_total: int,
    expected_comparison_total: int,
) -> None:
    require(comparison["base_total_cents"] == expected_base_total, "API 基准月总支出错误")
    require(comparison["total_cents"] == expected_comparison_total, "API 对比月总支出错误")
    require(
        comparison["delta_cents"] == expected_comparison_total - expected_base_total,
        "API 总支出差额错误",
    )
    categories = {item["category"]: item for item in comparison["categories"]}
    require(set(categories) == set(expected), f"API 分类集合错误：{set(categories)}")
    for category, amounts in expected.items():
        item = categories[category]
        actual = (item["base_cents"], item["current_cents"], item["delta_cents"])
        require(actual == amounts, f"{category} API 金额错误：{actual}，预期 {amounts}")
        if amounts[0] == 0:
            require(item["change_percent"] is None, f"{category} 的变化率应为 null：{item}")
    ranked = [item["category"] for item in comparison["categories"]]
    require(ranked == list(expected), f"API 分类排序错误：{ranked}，预期 {list(expected)}")
    require(
        sum(item["base_cents"] for item in comparison["categories"]) == expected_base_total,
        "API 基准月分类金额之和与摘要不一致",
    )
    require(
        sum(item["current_cents"] for item in comparison["categories"]) == expected_comparison_total,
        "API 对比月分类金额之和与摘要不一致",
    )


def _start_server(
    cli: Path, db_path: Path, port: int, log_path: Path
) -> subprocess.Popen[bytes]:
    with log_path.open("ab") as log:
        return subprocess.Popen(
            [
                str(cli), "serve", "--db", str(db_path), "--host", "127.0.0.1",
                "--port", str(port),
            ],
            cwd=db_path.parent,
            env=_child_environment(),
            stdout=log,
            stderr=subprocess.STDOUT,
        )


def _wait_for_server(
    process: subprocess.Popen[bytes], url: str, log_path: Path
) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"网页进程提前退出：{log_path.read_text(encoding='utf-8')}")
        try:
            with urllib.request.urlopen(url + "/", timeout=1) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError):
            time.sleep(0.1)
    raise RuntimeError(f"网页未能启动：{log_path.read_text(encoding='utf-8')}")


def _stop_server(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _check_browser(url: str, screenshot_path: Path) -> None:
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        raise SystemExit("--browser 需要预装 Playwright Python 包；不会自动安装浏览器。") from error

    browser_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    executable_path = os.environ.get("PLAYWRIGHT_EXECUTABLE_PATH")
    if not executable_path and (not browser_path or not Path(browser_path).expanduser().is_dir()):
        raise SystemExit(
            "--browser 需要已有 Playwright Chromium；请设置 PLAYWRIGHT_BROWSERS_PATH "
            "或 PLAYWRIGHT_EXECUTABLE_PATH，不会下载浏览器。"
        )
    if executable_path and not Path(executable_path).expanduser().is_file():
        raise SystemExit(f"PLAYWRIGHT_EXECUTABLE_PATH 不是文件：{executable_path}")

    browser_errors: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=executable_path,
            args=["--no-sandbox"],
        )
        try:
            page = browser.new_page(locale="zh-CN")
            page.on(
                "console",
                lambda message: browser_errors.append(f"console.error: {message.text}")
                if message.type == "error"
                else None,
            )
            page.on("pageerror", lambda error: browser_errors.append(f"pageerror: {error}"))
            page.on(
                "response",
                lambda response: browser_errors.append(f"HTTP {response.status}: {response.url}")
                if response.status >= 500
                else None,
            )
            page.goto(
                f"{url}/month-category-comparison?month={COMPARISON_MONTH}"
                f"&base_month={BASE_MONTH}&period=same_period&as_of={AS_OF}",
                wait_until="networkidle",
            )
            expect(page.locator("#baseMonth")).to_have_value(BASE_MONTH)
            expect(page.locator("#comparisonMonth")).to_have_value(COMPARISON_MONTH)
            expect(page.locator("#period")).to_have_value("same_period")
            expect(page.locator("#asOf")).to_have_value(AS_OF)
            expect(page.locator("#baseTotal")).to_have_text("¥980.00")
            expect(page.locator("#comparisonTotal")).to_have_text("¥680.00")
            expect(page.locator("#totalDelta")).to_have_text("−¥300.00")
            expect(page.locator("#rangeSummary")).to_contain_text(
                f"基准 {BASE_MONTH}-01 至 {BASE_MONTH}-15；对比 {COMPARISON_MONTH}-01 至 {COMPARISON_MONTH}-15"
            )
            _assert_browser_order(page, list(SAME_PERIOD_CATEGORIES))

            page.locator('#comparisonResults [data-category="餐饮"] .category-button').click()
            details = page.locator("#categoryTransactions")
            expect(details).to_contain_text("拆分月度消费")
            expect(details).to_contain_text("对比月餐饮消费")
            expect(details).to_contain_text("跨月拆分退款")
            base_section = details.locator(".month-transactions").nth(0)
            compare_section = details.locator(".month-transactions").nth(1)
            expect(base_section.locator("tbody tr:not(.refund-row)")).to_have_count(1)
            expect(base_section.locator("tbody tr.refund-row td").nth(1)).to_have_text(
                f"{COMPARISON_MONTH}-01"
            )
            require(
                base_section.locator("tbody tr:not(.refund-row) a").get_attribute("href")
                == "/transactions/" + base_section.locator("tbody tr:not(.refund-row) a").inner_text().removeprefix("#"),
                "基准交易编号链接未指向对应交易详情",
            )
            expect(compare_section.locator("tbody tr:not(.refund-row)")).to_have_count(1)
            require(
                "月底餐饮消费" not in details.inner_text(),
                "网页同期分类明细错误包含截止日后的交易",
            )

            page.locator("#period").select_option("full_month")
            page.locator("#compareButton").click()
            expect(page.locator("#baseTotal")).to_have_text("¥1,080.00")
            expect(page.locator("#comparisonTotal")).to_have_text("¥950.00")
            expect(page.locator("#totalDelta")).to_have_text("−¥130.00")
            _assert_browser_order(page, list(FULL_MONTH_CATEGORIES))
            page.locator('#comparisonResults [data-category="餐饮"] .category-button').click()
            details = page.locator("#categoryTransactions")
            expect(details).to_contain_text("月底餐饮消费")
            expect(details).to_contain_text("对比月月底餐饮消费")
            expect(details.locator(".month-transactions").nth(0).locator("tbody tr:not(.refund-row)")).to_have_count(2)
            expect(details.locator(".month-transactions").nth(1).locator("tbody tr:not(.refund-row)")).to_have_count(2)
            page.screenshot(path=str(screenshot_path), full_page=True)
            require(not browser_errors, "浏览器检测到错误：\n" + "\n".join(browser_errors))
        finally:
            browser.close()


def _assert_browser_order(page: Any, expected: list[str]) -> None:
    rendered_rows = page.locator("#comparisonResults tr[data-category]")
    require(
        rendered_rows.evaluate_all("rows => rows.map(row => row.dataset.category)") == expected,
        "网页分类排序与 API/CLI 结果不一致",
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="验证月度分类同期/整月对比的 CLI、API、网页与可选真实浏览器"
    )
    parser.add_argument(
        "--browser",
        action="store_true",
        help="使用已有 Playwright Chromium 检查页面交互并截图；不会下载浏览器",
    )
    args = parser.parse_args()

    screenshot_path: Path | None = None
    if args.browser:
        temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
        screenshot_fd, screenshot_name = tempfile.mkstemp(
            prefix="pocket-ledger-month-category-comparison-",
            suffix=".png",
            dir=temporary_root,
        )
        os.close(screenshot_fd)
        screenshot_path = Path(screenshot_name)
        screenshot_path.unlink()

    before_cli: str | None = None
    after_cli: str | None = None
    before_web: str | None = None
    after_web: str | None = None
    process: subprocess.Popen[bytes] | None = None
    work_parent = os.environ.get("TMPDIR") or None
    try:
        with tempfile.TemporaryDirectory(
            prefix="pocket-ledger-month-category-comparison-work-",
            dir=work_parent,
        ) as folder:
            work = Path(folder)
            cli = _installed_cli(work)
            db_path = work / "ledger.sqlite3"
            log_path = work / "web.log"
            _seed_ledger(cli, db_path)
            before_cli = _snapshot_database(db_path)

            _check_cli(cli, db_path)
            after_cli = _snapshot_database(db_path)
            require(before_cli == after_cli, "只读 CLI 命令修改了账本数据库")

            port = _port()
            url = f"http://127.0.0.1:{port}"
            process = _start_server(cli, db_path, port, log_path)
            try:
                _wait_for_server(process, url, log_path)
                before_web = _snapshot_database(db_path)
                _check_api(url)
                if args.browser:
                    require(screenshot_path is not None, "浏览器截图路径尚未创建")
                    _check_browser(url, screenshot_path)
            finally:
                _stop_server(process)
                process = None

            after_web = _snapshot_database(db_path)
            require(before_web == after_web, "只读 API 或网页交互修改了账本数据库")
    finally:
        if process is not None:
            _stop_server(process)

    require(
        before_cli is not None
        and after_cli is not None
        and before_web is not None
        and after_web is not None,
        "数据库快照未能完成",
    )
    require(before_cli == after_cli and before_web == after_web, "只读验证失败")
    if screenshot_path is not None:
        require(screenshot_path.is_file(), f"没有生成浏览器截图：{screenshot_path}")
        print(f"合成数据的月度分类对比截图：{screenshot_path}")
    print(
        "月度分类对比冒烟通过：真实安装 CLI/serve、同期与整月 API/CLI、分类明细、"
        "拆分与跨月退款归属、空月份和只读行为均正确。"
    )
    if not args.browser:
        print("网页 API 已验证；需要截图时可追加 --browser（使用已有 Playwright Chromium）。")


if __name__ == "__main__":
    main()
