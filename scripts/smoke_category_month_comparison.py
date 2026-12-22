#!/usr/bin/env python3
"""用独立安装的 CLI 和真实浏览器验证月度分类对比。"""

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
EMPTY_BASE_MONTH = "2000-01"
EMPTY_COMPARISON_MONTH = "2000-02"
CATEGORIES = {
    "新增分类": (0, 5000, 5000),
    "未分类": (2000, 3000, 1000),
    "基准侧分类": (6000, 0, -6000),
    "餐饮": (72000, 60000, -12000),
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
    *,
    currency: str = "CNY",
) -> int:
    arguments = [
        "transaction", "add", "--date", day, "--description", description,
        "--amount", amount,
        "--currency", currency,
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
        cli, db_path, f"{BASE_MONTH}-20", "仅基准月分类消费", "-60", "基准侧分类"
    )
    _add_transaction(cli, db_path, f"{BASE_MONTH}-22", "基准月默认分类消费", "-20")
    _add_transaction(
        cli, db_path, f"{COMPARISON_MONTH}-10", "对比月餐饮消费", "-600", "餐饮"
    )
    _add_transaction(
        cli, db_path, f"{COMPARISON_MONTH}-11", "新增分类消费", "-50", "新增分类"
    )
    _add_transaction(cli, db_path, f"{COMPARISON_MONTH}-12", "对比月默认分类消费", "-30")
    _add_transaction(
        cli, db_path, f"{COMPARISON_MONTH}-13", "美元餐饮消费", "-25", "餐饮",
        currency="USD",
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


def _check_cli(cli: Path, db_path: Path) -> str:
    output = _run_cli(
        cli,
        db_path,
        "transaction", "compare-months", "--months", BASE_MONTH, COMPARISON_MONTH,
    )
    expected_lines = (
        f"月度分类净支出对比（按原消费月份）：{BASE_MONTH} → {COMPARISON_MONTH}",
        "总计 | 980.00 元 | 680.00 元 | 减少 300.00 元 | 下降 30.6%",
        "新增分类 | 0.00 元 | 50.00 元 | 增加 50.00 元 | 新增支出",
        "未分类 | 20.00 元 | 30.00 元 | 增加 10.00 元 | 上升 50.0%",
        "基准侧分类 | 60.00 元 | 0.00 元 | 减少 60.00 元 | 下降 100.0%",
        "餐饮 | 720.00 元 | 600.00 元 | 减少 120.00 元 | 下降 16.7%",
        "杂货 | 180.00 元 | 0.00 元 | 减少 180.00 元 | 下降 100.0%",
        "金额币种｜CNY",
        "金额币种｜USD",
        "总计 | USD 0.00 | USD 25.00 | 增加 USD 25.00 | 新增支出",
        "餐饮 | USD 0.00 | USD 25.00 | 增加 USD 25.00 | 新增支出",
        f"月份状态：{BASE_MONTH} 已结束；{COMPARISON_MONTH} 已结束。",
        "已到账退款按原消费月份抵扣一次",
        "拆分交易按拆分分类计入",
        "此命令只读，不修改账本",
    )
    for expected in expected_lines:
        require(expected in output, f"CLI 对比输出缺少 {expected!r}：\n{output}")

    output_lines = output.splitlines()
    cny_start = output_lines.index("金额币种｜CNY") + 1
    usd_start = output_lines.index("金额币种｜USD")
    category_lines = [
        line.split(" | ", 1)[0]
        for line in output_lines[cny_start:usd_start]
        if " | " in line and line.split(" | ", 1)[0] in CATEGORIES
    ]
    require(
        category_lines == list(CATEGORIES),
        f"CLI 分类排序错误：{category_lines}，预期 {list(CATEGORIES)}",
    )

    detail = _run_cli(
        cli,
        db_path,
        "transaction", "compare-months", "--months", BASE_MONTH, COMPARISON_MONTH,
        "--category", "餐饮",
    )
    for expected in (
        "分类明细：餐饮",
        f"{BASE_MONTH}（基准月）｜分类净支出 720.00 元",
        f"{COMPARISON_MONTH}（对比月）｜分类净支出 600.00 元",
        "拆分月度消费｜原支出 800.00 元｜退款抵扣 80.00 元｜分类净贡献 720.00 元",
        f"2025-01-01｜跨月拆分退款｜80.00 元",
        "对比月餐饮消费｜原支出 600.00 元｜退款抵扣 0.00 元｜分类净贡献 600.00 元",
    ):
        require(expected in detail, f"CLI 餐饮明细缺少 {expected!r}：\n{detail}")

    empty = _run_cli(
        cli,
        db_path,
        "transaction", "compare-months", "--months",
        EMPTY_BASE_MONTH, EMPTY_COMPARISON_MONTH,
    )
    require(
        "所选月份均无净分类支出。" in empty,
        f"空月份 CLI 对比结果不正确：\n{empty}",
    )
    require(
        f"月份状态：{EMPTY_BASE_MONTH} 已结束；{EMPTY_COMPARISON_MONTH} 已结束。" in empty,
        f"空月份 CLI 状态不正确：\n{empty}",
    )
    return output


def _json(url: str, path: str) -> dict[str, Any]:
    with urllib.request.urlopen(url + path, timeout=10) as response:
        require(response.status == 200, f"HTTP {path} 返回状态 {response.status}")
        return json.loads(response.read().decode("utf-8"))


def _check_api(url: str) -> tuple[dict[str, Any], dict[str, Any]]:
    query = urllib.parse.urlencode({
        "month": COMPARISON_MONTH,
        "base_month": BASE_MONTH,
        "period": "full_month",
    })
    comparison = _json(url, f"/api/month-category-comparison?{query}")
    require(comparison["month"] == COMPARISON_MONTH, "API 返回的对比月错误")
    require(comparison["base_month"] == BASE_MONTH, "API 返回的基准月错误")
    require(comparison["currency"] is None, "多币种 API 应分别返回币种结果")
    require(
        all(key not in comparison for key in ("total_cents", "base_total_cents", "delta_cents", "categories")),
        "多币种 API 返回了跨币种合计",
    )
    currencies = {item["currency"]: item for item in comparison["currencies"]}
    require(set(currencies) == {"CNY", "USD"}, f"API 币种集合错误：{set(currencies)}")
    cny = currencies["CNY"]
    require(cny["base_total_cents"] == 98000, "API CNY 基准月总支出应为 98000 分")
    require(cny["total_cents"] == 68000, "API CNY 对比月总支出应为 68000 分")
    require(cny["delta_cents"] == -30000, "API CNY 总支出差额应为 -30000 分")
    usd = currencies["USD"]
    require(
        (usd["base_total_cents"], usd["total_cents"], usd["delta_cents"]) == (0, 2500, 2500),
        f"API USD 零基期对比金额错误：{usd}",
    )
    require(
        len(usd["categories"]) == 1
        and usd["categories"][0]["category"] == "餐饮"
        and usd["categories"][0]["base_cents"] == 0
        and usd["categories"][0]["current_cents"] == 2500
        and usd["categories"][0]["delta_cents"] == 2500
        and usd["categories"][0]["change_percent"] is None,
        f"API USD 分类结果错误：{usd['categories']}",
    )

    categories = {item["category"]: item for item in cny["categories"]}
    require(set(categories) == set(CATEGORIES), f"API 分类集合错误：{set(categories)}")
    for category, expected in CATEGORIES.items():
        item = categories[category]
        actual = (
            int(item["base_cents"]),
            int(item["current_cents"]),
            int(item["delta_cents"]),
        )
        require(actual == expected, f"{category} API 金额错误：{actual}，预期 {expected}")
        if expected[0] == 0:
            require(
                item["change_percent"] is None,
                f"{category} 基准月金额为零时变化比例应为 null：{item}",
            )
    ranked_categories = [item["category"] for item in cny["categories"]]
    require(
        ranked_categories == list(CATEGORIES),
        f"API 分类排序错误：{ranked_categories}，预期 {list(CATEGORIES)}",
    )
    require(
        sum(item["base_cents"] for item in cny["categories"])
        == cny["base_total_cents"],
        "API 基准月分类金额之和与摘要不一致",
    )
    require(
        sum(item["current_cents"] for item in cny["categories"])
        == cny["total_cents"],
        "API 对比月分类金额之和与摘要不一致",
    )

    detail_query = urllib.parse.urlencode({
        "month": COMPARISON_MONTH,
        "base_month": BASE_MONTH,
        "category": "餐饮",
        "currency": "CNY",
        "period": "full_month",
    })
    details = _json(url, f"/api/month-category-comparison/transactions?{detail_query}")
    require(details["category"] == "餐饮", "交易明细 API 返回的分类错误")
    require(details["currency"] == "CNY", "交易明细 API 返回的币种错误")
    base_details = details["base_transactions"]
    comparison_details = details["comparison_transactions"]
    require(
        [item["description"] for item in base_details] == ["拆分月度消费"],
        f"基准月餐饮分类明细错误：{base_details}",
    )
    require(
        [item["description"] for item in comparison_details] == ["对比月餐饮消费"],
        f"对比月餐饮分类明细错误：{comparison_details}",
    )
    split_expense = base_details[0]
    require(
        (
            split_expense["gross_expense_cents"],
            split_expense["refund_cents"],
            split_expense["amount_cents"],
        ) == (80000, 8000, 72000),
        f"拆分消费分类明细金额错误：{split_expense}",
    )
    require(
        split_expense["refunds"] == [{
            "id": split_expense["refunds"][0]["id"],
            "date": f"{COMPARISON_MONTH}-01",
            "description": "跨月拆分退款",
            "amount_cents": 8000,
        }],
        f"跨月退款明细没有保留实际到账日期或金额：{split_expense}",
    )
    require(
        sum(item["amount_cents"] for item in base_details) == 72000,
        "餐饮基准月交易明细合计应为 72000 分",
    )

    usd_detail_query = urllib.parse.urlencode({
        "month": COMPARISON_MONTH,
        "base_month": BASE_MONTH,
        "category": "餐饮",
        "currency": "USD",
        "period": "full_month",
    })
    usd_details = _json(url, f"/api/month-category-comparison/transactions?{usd_detail_query}")
    require(usd_details["currency"] == "USD", "USD 交易明细 API 返回的币种错误")
    require(usd_details["base_transactions"] == [], "USD 零基期明细应为空")
    require(
        len(usd_details["comparison_transactions"]) == 1
        and usd_details["comparison_transactions"][0]["description"] == "美元餐饮消费"
        and usd_details["comparison_transactions"][0]["amount_cents"] == 2500
        and usd_details["comparison_transactions"][0]["currency"] == "USD",
        f"USD 明细混入其他币种交易：{usd_details}",
    )

    empty_query = urllib.parse.urlencode({
        "month": EMPTY_COMPARISON_MONTH,
        "base_month": EMPTY_BASE_MONTH,
        "period": "full_month",
    })
    empty = _json(url, f"/api/month-category-comparison?{empty_query}")
    require(
        empty["total_cents"] == 0
        and empty["base_total_cents"] == 0
        and empty["delta_cents"] == 0,
        f"空月份 API 总额应全为零：{empty}",
    )
    require(empty["categories"] == [], f"空月份 API 分类列表应为空：{empty['categories']}")
    require(empty["currencies"] == [], f"空月份 API 币种列表应为空：{empty['currencies']}")
    return comparison, details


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


def _check_browser(
    url: str,
    comparison: dict[str, Any],
    screenshot_path: Path,
) -> None:
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        raise SystemExit("该冒烟验证需要预装 Playwright Python 包；不会自动安装浏览器。") from error

    browsers_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if not browsers_path or not Path(browsers_path).expanduser().is_dir():
        raise SystemExit(
            "请将 PLAYWRIGHT_BROWSERS_PATH 设置为已有 Playwright 浏览器目录；不会下载浏览器。"
        )

    browser_errors: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("PLAYWRIGHT_EXECUTABLE_PATH"),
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
                lambda response: browser_errors.append(
                    f"HTTP {response.status}: {response.url}"
                )
                if response.status >= 500
                else None,
            )
            page.goto(
                f"{url}/month-category-comparison?month={EMPTY_COMPARISON_MONTH}"
                f"&base_month={EMPTY_BASE_MONTH}&period=full_month",
                wait_until="networkidle",
            )
            expect(page.locator("#baseMonth")).to_have_value(EMPTY_BASE_MONTH)
            expect(page.locator("#comparisonMonth")).to_have_value(EMPTY_COMPARISON_MONTH)
            expect(page.locator("#currencySections .empty-state")).to_have_text(
                "所选月份暂无分类净支出"
            )
            expect(page.locator("#currencySections .currency-section")).to_have_count(0)

            page.locator("#baseMonth").fill(BASE_MONTH)
            page.locator("#comparisonMonth").fill(COMPARISON_MONTH)
            page.locator("#compareButton").click()
            cny_section = page.locator('#currencySections .currency-section[data-currency="CNY"]')
            usd_section = page.locator('#currencySections .currency-section[data-currency="USD"]')
            expect(page.locator("#currencySections .currency-section")).to_have_count(2)
            cny_cards = cny_section.locator(".currency-cards .card strong")
            expect(cny_cards.nth(0)).to_have_text("¥980.00")
            expect(cny_cards.nth(1)).to_have_text("¥680.00")
            expect(cny_cards.nth(2)).to_have_text("−¥300.00")
            usd_cards = usd_section.locator(".currency-cards .card strong")
            expect(usd_cards.nth(0)).to_have_text("USD 0.00")
            expect(usd_cards.nth(1)).to_have_text("USD 25.00")
            expect(usd_cards.nth(2)).to_have_text("+USD 25.00")

            expected_order = list(CATEGORIES)
            rendered_rows = cny_section.locator("[data-category]")
            expect(rendered_rows).to_have_count(len(expected_order))
            require(
                rendered_rows.evaluate_all("rows => rows.map(row => row.dataset.category)")
                == expected_order,
                "网页分类排序与 CLI/API 结果不一致",
            )
            currencies = {item["currency"]: item for item in comparison["currencies"]}
            category_rows = {
                item["category"]: item for item in currencies["CNY"]["categories"]
            }
            for index, category in enumerate(expected_order):
                row = rendered_rows.nth(index)
                values = row.locator("td")
                item = category_rows[category]
                expect(values.nth(0)).to_contain_text(category)
                expect(values.nth(1)).to_have_text(_money_text(item["base_cents"]))
                expect(values.nth(2)).to_have_text(_money_text(item["current_cents"]))
                expect(values.nth(3)).to_have_text(_signed_money_text(item["delta_cents"]))

            food_row = cny_section.locator('[data-category="餐饮"]')
            food_row.click()
            detail_container = page.locator("#categoryTransactions")
            expect(detail_container).to_contain_text("拆分月度消费")
            expect(detail_container).to_contain_text("对比月餐饮消费")
            expect(detail_container).to_contain_text("跨月拆分退款")
            sections = detail_container.locator(".month-transactions")
            expect(sections).to_have_count(2)
            base_section = sections.nth(0)
            comparison_section = sections.nth(1)
            expect(base_section.locator("h3")).to_have_text(BASE_MONTH)
            expect(comparison_section.locator("h3")).to_have_text(COMPARISON_MONTH)

            base_expense = base_section.locator("tbody tr:not(.refund-row)")
            expect(base_expense).to_have_count(1)
            expect(base_expense.nth(0).locator("td").nth(2)).to_have_text("拆分月度消费")
            expect(base_expense.nth(0).locator("td").nth(3)).to_have_text("800.00")
            expect(base_expense.nth(0).locator("td").nth(4)).to_have_text("80.00")
            expect(base_expense.nth(0).locator("td").nth(5)).to_have_text("720.00")
            refund_row = base_section.locator("tbody tr.refund-row")
            expect(refund_row).to_have_count(1)
            expect(refund_row.locator("td").nth(1)).to_have_text(f"{COMPARISON_MONTH}-01")
            expect(refund_row.locator("td").nth(2)).to_contain_text("跨月拆分退款")
            expect(refund_row.locator("td").nth(4)).to_have_text("80.00")

            comparison_expense = comparison_section.locator("tbody tr:not(.refund-row)")
            expect(comparison_expense).to_have_count(1)
            expect(comparison_expense.nth(0).locator("td").nth(2)).to_have_text(
                "对比月餐饮消费"
            )
            expect(comparison_expense.nth(0).locator("td").nth(3)).to_have_text("600.00")
            expect(comparison_expense.nth(0).locator("td").nth(4)).to_have_text("0.00")
            expect(comparison_expense.nth(0).locator("td").nth(5)).to_have_text("600.00")

            usd_food_row = usd_section.locator('[data-category="餐饮"]')
            expect(usd_food_row).to_have_count(1)
            expect(usd_food_row.locator("td").nth(1)).to_have_text("0.00")
            expect(usd_food_row.locator("td").nth(2)).to_have_text("25.00")
            usd_food_row.click()
            expect(detail_container).to_contain_text("美元餐饮消费")
            expect(detail_container).not_to_contain_text("对比月餐饮消费")
            usd_sections = detail_container.locator(".month-transactions")
            expect(usd_sections).to_have_count(2)
            expect(usd_sections.nth(0)).to_contain_text("该月此分类暂无交易")
            usd_expense = usd_sections.nth(1).locator("tbody tr:not(.refund-row)")
            expect(usd_expense).to_have_count(1)
            expect(usd_expense.nth(0).locator("td").nth(2)).to_have_text("美元餐饮消费")
            expect(usd_expense.nth(0).locator("td").nth(5)).to_have_text("25.00")

            page.screenshot(path=str(screenshot_path), full_page=True)
            require(not browser_errors, "浏览器检测到错误：\n" + "\n".join(browser_errors))
        finally:
            browser.close()


def _money_text(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def _signed_money_text(cents: int) -> str:
    prefix = "+" if cents > 0 else "−" if cents < 0 else ""
    return prefix + "¥" + _money_text(abs(cents))


def main() -> None:
    parser = argparse.ArgumentParser(description="验证月度分类对比 CLI、API 与真实浏览器")
    parser.add_argument(
        "--browser",
        action="store_true",
        help="兼容旧调用；浏览器检查始终执行",
    )
    parser.parse_args()

    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    screenshot_fd, screenshot_name = tempfile.mkstemp(
        prefix="pocket-ledger-category-month-comparison-",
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
            prefix="pocket-ledger-category-month-comparison-work-",
            dir=work_parent,
        ) as folder:
            work = Path(folder)
            cli = _installed_cli(work)
            db_path = work / "ledger.sqlite3"
            log_path = work / "web.log"
            _seed_ledger(cli, db_path)
            before_cli = _snapshot_database(db_path)

            cli_output = _check_cli(cli, db_path)
            after_cli = _snapshot_database(db_path)
            require(before_cli == after_cli, "只读 CLI 命令修改了账本数据库")

            port = _port()
            url = f"http://127.0.0.1:{port}"
            process = _start_server(cli, db_path, port, log_path)
            try:
                _wait_for_server(process, url, log_path)
                before_web = _snapshot_database(db_path)
                comparison, _details = _check_api(url)
                _check_browser(url, comparison, screenshot_path)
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
    require(screenshot_path.is_file(), f"没有生成浏览器截图：{screenshot_path}")
    print(
        "月度分类对比冒烟通过：正式 CLI/serve、API、Playwright 月份选择与明细、"
        "跨月退款、空月份和只读行为均正确。"
    )
    print(f"合成测试数据截图（不含真实账本数据）：{screenshot_path}")


if __name__ == "__main__":
    main()
