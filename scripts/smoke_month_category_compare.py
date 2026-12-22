#!/usr/bin/env python3
"""用独立安装的 CLI 验证月度分类对比和网页入口。"""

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


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _child_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["PYTHONNOUSERSITE"] = "1"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return environment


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


def _json(url: str, path: str) -> dict[str, Any]:
    with urllib.request.urlopen(url + path, timeout=10) as response:
        require(response.status == 200, f"HTTP {path} 返回状态 {response.status}")
        return json.loads(response.read().decode("utf-8"))


def _start_server(cli: Path, db_path: Path, port: int, log_path: Path) -> subprocess.Popen[bytes]:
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


def _wait_for_server(process: subprocess.Popen[bytes], url: str, log_path: Path) -> None:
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


def _snapshot_database(db_path: Path) -> str:
    uri = f"file:{urllib.parse.quote(str(db_path))}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        snapshot: dict[str, list[list[Any]]] = {}
        for table in tables:
            quoted_table = '"' + table.replace('"', '""') + '"'
            rows = connection.execute(f"SELECT * FROM {quoted_table}").fetchall()
            normalized = [list(row) for row in rows]
            snapshot[table] = sorted(
                normalized,
                key=lambda row: json.dumps(row, ensure_ascii=False, sort_keys=True, default=str),
            )
        return json.dumps(snapshot, ensure_ascii=False, sort_keys=True, default=str)


def _add_transaction(
    cli: Path,
    db_path: Path,
    day: str,
    description: str,
    amount: str,
    category: str,
    *,
    currency: str = "CNY",
) -> int:
    output = _run_cli(
        cli,
        db_path,
        "transaction", "add", "--date", day, "--description", description,
        "--amount", amount, "--category", category, "--currency", currency,
    )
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
    _add_transaction(cli, db_path, f"{BASE_MONTH}-20", "基准月餐饮消费", "-80", "餐饮")
    _add_transaction(cli, db_path, f"{COMPARISON_MONTH}-10", "对比月餐饮消费", "-600", "餐饮")
    _add_transaction(cli, db_path, f"{COMPARISON_MONTH}-11", "新分类消费", "-50", "新增分类")
    _add_transaction(
        cli, db_path, f"{COMPARISON_MONTH}-12", "美元餐饮消费", "-25", "餐饮",
        currency="USD",
    )


def _check_cli(cli: Path, db_path: Path) -> str:
    output = _run_cli(
        cli,
        db_path,
        "transaction", "compare-months", "--months", BASE_MONTH, COMPARISON_MONTH,
    )
    for expected in (
        f"月度分类净支出对比（按原消费月份）：{BASE_MONTH} → {COMPARISON_MONTH}",
        "总计 | 980.00 元 | 650.00 元 | 减少 330.00 元 | 下降 33.7%",
        "餐饮 | 800.00 元 | 600.00 元 | 减少 200.00 元 | 下降 25.0%",
        "杂货 | 180.00 元 | 0.00 元 | 减少 180.00 元 | 下降 100.0%",
        "新增分类 | 0.00 元 | 50.00 元 | 增加 50.00 元 | 新增支出",
        "金额币种｜CNY",
        "金额币种｜USD",
        "总计 | USD 0.00 | USD 25.00 | 增加 USD 25.00 | 新增支出",
        "餐饮 | USD 0.00 | USD 25.00 | 增加 USD 25.00 | 新增支出",
        "月份状态：2024-12 已结束；2025-01 已结束。",
        "已到账退款按原消费月份抵扣",
        "拆分交易按拆分分类计入",
        "此命令只读，不修改账本",
    ):
        require(expected in output, f"CLI 对比输出缺少 {expected!r}：\n{output}")

    empty = _run_cli(
        cli,
        db_path,
        "transaction", "compare-months", "--months", "2000-01", "2000-02",
    )
    require(
        "所选月份均无净分类支出。" in empty,
        f"空月份对比结果不正确：\n{empty}",
    )
    require(
        "月份状态：2000-01 已结束；2000-02 已结束。" in empty,
        f"空月份状态不正确：\n{empty}",
    )
    return output


def _check_api(url: str) -> tuple[dict[str, Any], dict[str, Any]]:
    query = urllib.parse.urlencode({"month": COMPARISON_MONTH, "base_month": BASE_MONTH})
    comparison = _json(url, f"/api/month-category-comparison?{query}")
    require(comparison["month"] == COMPARISON_MONTH, "API 返回的对比月错误")
    require(comparison["base_month"] == BASE_MONTH, "API 返回的基准月错误")
    currencies = {item["currency"]: item for item in comparison["currencies"]}
    require(set(currencies) == {"CNY", "USD"}, f"API 币种集合错误：{set(currencies)}")
    require(comparison["currency"] is None, "多币种 API 应分别返回币种结果")
    require(
        all(key not in comparison for key in ("total_cents", "base_total_cents", "delta_cents", "categories")),
        "多币种 API 返回了跨币种合计",
    )
    cny = currencies["CNY"]
    require(cny["total_cents"] == 65000, "API CNY 对比月总支出应为 65000 分")
    require(cny["base_total_cents"] == 98000, "API CNY 基准月总支出应为 98000 分")
    require(cny["delta_cents"] == -33000, "API CNY 总支出差额应为 -33000 分")
    usd = currencies["USD"]
    require(
        (usd["base_total_cents"], usd["total_cents"], usd["delta_cents"]) == (0, 2500, 2500),
        f"API USD 零基期对比金额错误：{usd}",
    )
    require(
        len(usd["categories"]) == 1
        and usd["categories"][0] == {
            "category": "餐饮", "base_cents": 0, "current_cents": 2500,
            "delta_cents": 2500, "change_percent": None,
        },
        f"API USD 分类结果错误：{usd['categories']}",
    )

    categories = {item["category"]: item for item in cny["categories"]}
    require(set(categories) == {"餐饮", "杂货", "新增分类"}, f"API 分类集合错误：{set(categories)}")
    require(
        (categories["餐饮"]["base_cents"], categories["餐饮"]["current_cents"], categories["餐饮"]["delta_cents"])
        == (80000, 60000, -20000),
        f"餐饮分类比较金额错误：{categories['餐饮']}",
    )
    require(
        (categories["杂货"]["base_cents"], categories["杂货"]["current_cents"], categories["杂货"]["delta_cents"])
        == (18000, 0, -18000),
        f"杂货分类比较金额错误：{categories['杂货']}",
    )
    require(
        (categories["新增分类"]["base_cents"], categories["新增分类"]["current_cents"], categories["新增分类"]["delta_cents"])
        == (0, 5000, 5000),
        f"新增分类比较金额错误：{categories['新增分类']}",
    )

    detail_query = urllib.parse.urlencode({
        "month": COMPARISON_MONTH,
        "base_month": BASE_MONTH,
        "category": "餐饮",
        "currency": "CNY",
    })
    details = _json(url, f"/api/month-category-comparison/transactions?{detail_query}")
    require(details["category"] == "餐饮", "交易明细 API 返回的分类错误")
    require(details["currency"] == "CNY", "交易明细 API 返回的币种错误")
    base_details = details["base_transactions"]
    comparison_details = details["comparison_transactions"]
    require(
        {transaction["description"] for transaction in base_details}
        == {"拆分月度消费", "基准月餐饮消费"},
        f"基准月分类交易明细错误：{base_details}",
    )
    require(
        {transaction["description"] for transaction in comparison_details}
        == {"对比月餐饮消费"},
        f"对比月分类交易明细错误：{comparison_details}",
    )
    split_expense = next(item for item in base_details if item["description"] == "拆分月度消费")
    require(split_expense["gross_expense_cents"] == 80000, f"拆分消费分类明细金额错误：{split_expense}")
    require(split_expense["refund_cents"] == 8000, f"原消费月份退款明细金额错误：{split_expense}")
    require(
        any(refund["description"] == "跨月拆分退款" for refund in split_expense["refunds"]),
        f"跨月退款没有显示在原消费明细中：{split_expense}",
    )
    usd_detail_query = urllib.parse.urlencode({
        "month": COMPARISON_MONTH,
        "base_month": BASE_MONTH,
        "category": "餐饮",
        "currency": "USD",
    })
    usd_details = _json(url, f"/api/month-category-comparison/transactions?{usd_detail_query}")
    require(usd_details["base_transactions"] == [], "USD 零基期明细应为空")
    require(
        len(usd_details["comparison_transactions"]) == 1
        and usd_details["comparison_transactions"][0]["description"] == "美元餐饮消费"
        and usd_details["comparison_transactions"][0]["amount_cents"] == 2500
        and usd_details["comparison_transactions"][0]["currency"] == "USD",
        f"USD 明细混入其他币种交易：{usd_details}",
    )

    empty_query = urllib.parse.urlencode({"month": "2000-02", "base_month": "2000-01"})
    empty = _json(url, f"/api/month-category-comparison?{empty_query}")
    require(empty["total_cents"] == 0 and empty["base_total_cents"] == 0, "空月份 API 总额应为零")
    require(empty["categories"] == [], f"空月份 API 分类列表应为空：{empty['categories']}")
    require(empty["currencies"] == [], f"空月份 API 币种列表应为空：{empty['currencies']}")
    return comparison, details


def _check_page(url: str) -> None:
    page_query = urllib.parse.urlencode({"month": COMPARISON_MONTH, "base_month": BASE_MONTH})
    with urllib.request.urlopen(f"{url}/month-category-comparison?{page_query}", timeout=10) as response:
        page = response.read().decode("utf-8")
    for expected in (
        'id="baseMonth"',
        'id="comparisonMonth"',
        'id="compareButton"',
        'id="currencySections"',
        'id="categoryTransactions"',
        f'value="{BASE_MONTH}"',
        f'value="{COMPARISON_MONTH}"',
        "/month-category-comparison/assets/app.js",
        "/month-category-comparison/assets/style.css",
    ):
        require(expected in page, f"月度分类对比页面缺少 {expected!r}")
    for asset, content_type in (("app.js", "javascript"), ("style.css", "css")):
        path = f"/month-category-comparison/assets/{asset}"
        with urllib.request.urlopen(url + path, timeout=10) as response:
            body = response.read()
            require(response.status == 200 and body, f"网页资源未能加载：{path}")
            require(content_type in response.headers.get("Content-Type", ""), f"网页资源类型错误：{path}")

    with urllib.request.urlopen(url + "/", timeout=10) as response:
        home = response.read().decode("utf-8")
    require(
        'id="month-category-comparison-link"' in home
        and "/month-category-comparison?month=" in home,
        "首页缺少月度分类对比入口",
    )


def _money_text(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def _check_browser(
    url: str,
    cli_output: str,
    comparison: dict[str, Any],
    details: dict[str, Any],
    screenshot_path: Path,
) -> None:
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        raise SystemExit("--browser 需要安装 Playwright Python 包。") from error

    browsers_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if not browsers_path or not Path(browsers_path).expanduser().is_dir():
        raise SystemExit(
            "--browser 需要 PLAYWRIGHT_BROWSERS_PATH 指向已安装的 Playwright 浏览器。"
        )

    browser_errors: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=["--no-sandbox"])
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
                lambda response: browser_errors.append(
                    f"HTTP {response.status}: {response.url}"
                )
                if response.status >= 500
                else None,
            )
            page.goto(
                f"{url}/month-category-comparison?month=2000-01&base_month=2000-02",
                wait_until="networkidle",
            )
            base_month = page.locator("#baseMonth")
            comparison_month = page.locator("#comparisonMonth")
            expect(base_month).to_have_value("2000-02")
            expect(comparison_month).to_have_value("2000-01")
            expect(page.locator("#currencySections .empty-state")).to_have_text(
                "所选月份暂无分类净支出"
            )
            expect(page.locator("#currencySections .currency-section")).to_have_count(0)
            base_month.fill(BASE_MONTH)
            comparison_month.fill(COMPARISON_MONTH)
            page.locator("#compareButton").click()
            currency_sections = page.locator("#currencySections .currency-section")
            expect(currency_sections).to_have_count(2)
            cny_section = page.locator('#currencySections .currency-section[data-currency="CNY"]')
            usd_section = page.locator('#currencySections .currency-section[data-currency="USD"]')
            expect(cny_section.locator("h3")).to_have_text("CNY 分类净支出")
            expect(usd_section.locator("h3")).to_have_text("USD 分类净支出")
            cny_cards = cny_section.locator(".currency-cards .card strong")
            expect(cny_cards.nth(0)).to_have_text("¥980.00")
            expect(cny_cards.nth(1)).to_have_text("¥650.00")
            expect(cny_cards.nth(2)).to_have_text("−¥330.00")
            usd_cards = usd_section.locator(".currency-cards .card strong")
            expect(usd_cards.nth(0)).to_have_text("USD 0.00")
            expect(usd_cards.nth(1)).to_have_text("USD 25.00")
            expect(usd_cards.nth(2)).to_have_text("+USD 25.00")

            currencies = {item["currency"]: item for item in comparison["currencies"]}
            cny_categories = {item["category"]: item for item in currencies["CNY"]["categories"]}
            usd_categories = {item["category"]: item for item in currencies["USD"]["categories"]}
            categories = cny_categories
            food = categories["餐饮"]
            cli_food_row = (
                f"餐饮 | {_money_text(food['base_cents'])} 元 | "
                f"{_money_text(food['current_cents'])} 元 |"
            )
            require(cli_food_row in cli_output, f"CLI 分类金额与 API 不一致：{cli_food_row}")

            food_row = cny_section.locator('[data-category="餐饮"]')
            expect(food_row).to_have_count(1)
            cells = food_row.locator("td")
            expect(cells.nth(1)).to_have_text(_money_text(food["base_cents"]))
            expect(cells.nth(2)).to_have_text(_money_text(food["current_cents"]))
            food_row.click()

            detail_container = page.locator("#categoryTransactions")
            expect(detail_container).to_contain_text("拆分月度消费")
            expect(detail_container).to_contain_text("对比月餐饮消费")
            sections = detail_container.locator(".month-transactions")
            expect(sections).to_have_count(2)
            detail_months = (
                (sections.nth(0), details["base_transactions"], food["base_cents"]),
                (sections.nth(1), details["comparison_transactions"], food["current_cents"]),
            )
            for section, transactions, expected_total in detail_months:
                rows = section.locator("tbody tr:not(.refund-row)")
                expect(rows).to_have_count(len(transactions))
                displayed_total = 0
                for transaction in transactions:
                    row = rows.filter(has=page.get_by_text(transaction["description"], exact=True))
                    expect(row).to_have_count(1)
                    values = row.locator("td")
                    expect(values.nth(3)).to_have_text(
                        _money_text(transaction["gross_expense_cents"])
                    )
                    expect(values.nth(4)).to_have_text(
                        _money_text(transaction["refund_cents"])
                    )
                    expect(values.nth(5)).to_have_text(_money_text(transaction["amount_cents"]))
                    displayed_total += transaction["amount_cents"]
                    for refund in transaction["refunds"]:
                        refund_row = section.locator("tbody tr.refund-row").filter(
                            has_text=refund["description"]
                        )
                        expect(refund_row).to_have_count(1)
                        expect(refund_row.locator("td").nth(4)).to_have_text(
                            _money_text(refund["amount_cents"])
                        )
                require(
                    displayed_total == expected_total,
                    f"网页明细合计 {displayed_total} 分与分类 API 金额 {expected_total} 分不一致",
                )

            usd_food_row = usd_section.locator('[data-category="餐饮"]')
            expect(usd_food_row).to_have_count(1)
            usd_food_cells = usd_food_row.locator("td")
            expect(usd_food_cells.nth(1)).to_have_text("0.00")
            expect(usd_food_cells.nth(2)).to_have_text("25.00")
            usd_food_row.click()
            expect(page.locator("#categoryTransactions")).to_contain_text("美元餐饮消费")
            expect(page.locator("#categoryTransactions")).not_to_contain_text("对比月餐饮消费")
            usd_detail_sections = page.locator("#categoryTransactions .month-transactions")
            expect(usd_detail_sections).to_have_count(2)
            expect(usd_detail_sections.nth(0)).to_contain_text("该月此分类暂无交易")
            usd_expense = usd_detail_sections.nth(1).locator("tbody tr:not(.refund-row)")
            expect(usd_expense).to_have_count(1)
            expect(usd_expense.nth(0).locator("td").nth(2)).to_have_text("美元餐饮消费")
            expect(usd_expense.nth(0).locator("td").nth(5)).to_have_text("25.00")
            require(
                len(usd_categories) == 1 and usd_categories["餐饮"]["current_cents"] == 2500,
                f"USD 页面分类与 API 不一致：{usd_categories}",
            )

            screenshot_path.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(screenshot_path), full_page=True)
            require(not browser_errors, "浏览器检测到错误：\n" + "\n".join(browser_errors))
        finally:
            browser.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="月度分类支出对比 CLI、HTTP 和可选浏览器冒烟验证")
    parser.add_argument(
        "--browser",
        action="store_true",
        help="额外使用 Playwright 和 Chromium 验证页面月份选择及分类明细交互",
    )
    arguments = parser.parse_args()

    temporary_root = os.environ.get("TMPDIR") or None
    with tempfile.TemporaryDirectory(prefix="pocket-ledger-month-category-compare-", dir=temporary_root) as folder:
        work = Path(folder)
        cli = _installed_cli(work)
        db_path = work / "ledger.sqlite3"
        log_path = work / "web.log"
        _seed_ledger(cli, db_path)
        before_cli = _snapshot_database(db_path)

        cli_output = _check_cli(cli, db_path)
        after_cli = _snapshot_database(db_path)
        require(before_cli == after_cli, "只读月度对比 CLI 命令修改了账本数据库")

        screenshot_path = Path(
            os.environ.get("TMPDIR") or tempfile.gettempdir()
        ) / "pocket-ledger-month-category-comparison.png"

        port = _port()
        url = f"http://127.0.0.1:{port}"
        process = _start_server(cli, db_path, port, log_path)
        try:
            _wait_for_server(process, url, log_path)
            before_http = _snapshot_database(db_path)
            comparison, details = _check_api(url)
            _check_page(url)
            if arguments.browser:
                _check_browser(url, cli_output, comparison, details, screenshot_path)
        finally:
            _stop_server(process)

        after_http = _snapshot_database(db_path)
        require(before_http == after_http, "只读月度对比 HTTP 操作修改了账本数据库")

    browser_suffix = "及浏览器交互" if arguments.browser else ""
    print(f"月度分类支出对比冒烟通过：CLI、HTTP 页面和 API{browser_suffix}、拆分退款归属、空月份及只读行为均正确。")
    if arguments.browser:
        print(f"浏览器截图：{screenshot_path}")


if __name__ == "__main__":
    main()
