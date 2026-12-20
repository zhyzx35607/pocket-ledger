#!/usr/bin/env python3
"""用隔离账本验证月差异多币种明细钻取与浏览器历史导航。"""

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
SPLIT_NOTE = "拆分消费备注：月差异钻取验证"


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
    category: str,
    currency: str = "CNY",
    note: str = "",
) -> int:
    arguments = [
        "transaction", "add", "--date", day, "--description", description,
        "--amount", amount, "--category", category, "--currency", currency,
    ]
    if note:
        arguments.extend(("--note", note))
    output = _run_cli(cli, db_path, *arguments)
    match = re.search(r"已记录真实交易 #(\d+)", output)
    require(match is not None, f"无法读取交易编号：\n{output}")
    return int(match.group(1))


def _seed_ledger(cli: Path, db_path: Path) -> None:
    split_id = _add_transaction(
        cli,
        db_path,
        f"{BASE_MONTH}-15",
        "拆分月度消费",
        "-1000",
        "临时分类",
        note=SPLIT_NOTE,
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
        cli, db_path, f"{BASE_MONTH}-20", "基准月默认分类消费", "-80", "未分类"
    )
    _add_transaction(
        cli, db_path, f"{COMPARISON_MONTH}-10", "对比月餐饮消费", "-600", "餐饮"
    )
    _add_transaction(
        cli, db_path, f"{COMPARISON_MONTH}-12", "对比月默认分类消费", "-80", "未分类"
    )
    _add_transaction(
        cli, db_path, f"{BASE_MONTH}-18", "美元基准月餐饮", "-12.34", "餐饮", "USD"
    )
    _add_transaction(
        cli, db_path, f"{COMPARISON_MONTH}-18", "美元对比月餐饮", "-5.67", "餐饮", "USD"
    )
    _add_transaction(
        cli, db_path, f"{BASE_MONTH}-25", "基准月工资收入（不计入净支出）", "3000", "工资"
    )
    _add_transaction(
        cli, db_path, f"{COMPARISON_MONTH}-25", "对比月工资收入（不计入净支出）", "3200", "工资"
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


def _check_cli(cli: Path, db_path: Path) -> dict[str, str]:
    output = _run_cli(
        cli,
        db_path,
        "transaction", "compare-months", "--months", BASE_MONTH, COMPARISON_MONTH,
    )
    for expected in (
        f"月度分类净支出对比（按原消费月份）：{BASE_MONTH} → {COMPARISON_MONTH}",
        "币种：CNY",
        "总计 | 980.00 元 | 680.00 元",
        "餐饮 | 720.00 元 | 600.00 元",
        "杂货 | 180.00 元 | 0.00 元",
        "未分类 | 80.00 元 | 80.00 元",
        "币种：USD",
        "总计 | USD 12.34 | USD 5.67",
        "餐饮 | USD 12.34 | USD 5.67",
        "此命令只读，不修改账本",
    ):
        require(expected in output, f"CLI 月差异输出缺少 {expected!r}：\n{output}")
    require("工资收入" not in output, f"CLI 将收入混入分类净支出：\n{output}")

    cny_detail = _run_cli(
        cli,
        db_path,
        "transaction", "compare-months", "--months", BASE_MONTH, COMPARISON_MONTH,
        "--category", "餐饮", "--currency", "CNY",
    )
    for expected in (
        f"{BASE_MONTH}（基准月）｜分类净支出 720.00 元",
        f"{COMPARISON_MONTH}（对比月）｜分类净支出 600.00 元",
        "交易 #1｜2024-12-15｜拆分月度消费｜原支出 800.00 元｜退款抵扣 80.00 元｜分类净贡献 720.00 元",
        "关联到账退款抵扣 #2｜2025-01-01｜跨月拆分退款｜80.00 元",
    ):
        require(expected in cny_detail, f"CLI CNY 明细缺少 {expected!r}：\n{cny_detail}")
    require("工资收入" not in cny_detail, f"CLI 将收入混入分类明细：\n{cny_detail}")

    usd_detail = _run_cli(
        cli,
        db_path,
        "transaction", "compare-months", "--months", BASE_MONTH, COMPARISON_MONTH,
        "--category", "餐饮", "--currency", "USD",
    )
    for expected in (
        "分类明细：餐饮（币种：USD）",
        f"{BASE_MONTH}（基准月）｜分类净支出 USD 12.34",
        f"{COMPARISON_MONTH}（对比月）｜分类净支出 USD 5.67",
        "美元基准月餐饮｜原支出 USD 12.34",
        "美元对比月餐饮｜原支出 USD 5.67",
    ):
        require(expected in usd_detail, f"CLI USD 明细缺少 {expected!r}：\n{usd_detail}")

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
    return {
        "cli-summary.txt": output,
        "cli-cny-detail.txt": cny_detail,
        "cli-usd-detail.txt": usd_detail,
        "cli-empty-month.txt": empty,
    }


def _json(url: str, path: str) -> dict[str, Any]:
    with urllib.request.urlopen(url + path, timeout=10) as response:
        require(response.status == 200, f"HTTP {path} 返回状态 {response.status}")
        return json.loads(response.read().decode("utf-8"))


def _check_api(url: str) -> dict[str, Any]:
    query = urllib.parse.urlencode({
        "month": COMPARISON_MONTH,
        "base_month": BASE_MONTH,
    })
    comparison = _json(url, f"/api/month-category-comparison?{query}")
    require(comparison["month"] == COMPARISON_MONTH, "API 返回的对比月错误")
    require(comparison["base_month"] == BASE_MONTH, "API 返回的基准月错误")

    currencies = {item["currency"]: item for item in comparison["currencies"]}
    require(set(currencies) == {"CNY", "USD"}, f"API 币种集合错误：{set(currencies)}")
    expected = {
        "CNY": (98000, 68000, {"餐饮": (72000, 60000), "杂货": (18000, 0), "未分类": (8000, 8000)}),
        "USD": (1234, 567, {"餐饮": (1234, 567)}),
    }
    for currency, (base_total, current_total, expected_categories) in expected.items():
        item = currencies[currency]
        require(
            (item["base_cents"], item["current_cents"])
            == (base_total, current_total),
            f"API {currency} 汇总金额错误：{item}",
        )
        categories = {category["category"]: category for category in item["categories"]}
        require(set(categories) == set(expected_categories), f"API {currency} 分类集合错误")
        for category, values in expected_categories.items():
            actual = (categories[category]["base_cents"], categories[category]["current_cents"])
            require(actual == values, f"API {currency}/{category} 金额错误：{actual}")

    details_query = urllib.parse.urlencode({
        "month": COMPARISON_MONTH,
        "base_month": BASE_MONTH,
        "category": "餐饮",
        "currency": "CNY",
    })
    details = _json(url, f"/api/month-category-comparison/transactions?{details_query}")
    require(details["base_total_cents"] == 72000, "API CNY 餐饮基准明细总额错误")
    require(details["comparison_total_cents"] == 60000, "API CNY 餐饮对比明细总额错误")
    require(
        [item["description"] for item in details["base_transactions"]] == ["拆分月度消费"],
        f"API CNY 基准明细不正确：{details['base_transactions']}",
    )
    split_expense = details["base_transactions"][0]
    require(
        split_expense["note"] == SPLIT_NOTE,
        f"API 未保留拆分消费备注：{split_expense}",
    )
    require(
        (
            split_expense["gross_expense_cents"],
            split_expense["refund_cents"],
            split_expense["amount_cents"],
        ) == (80000, 8000, 72000),
        f"API 拆分消费金额错误：{split_expense}",
    )
    require(
        len(split_expense["refunds"]) == 1
        and split_expense["refunds"][0]["date"] == "2025-01-01"
        and split_expense["refunds"][0]["amount_cents"] == 8000,
        f"API 跨月退款实际日期或金额错误：{split_expense}",
    )

    usd_query = urllib.parse.urlencode({
        "month": COMPARISON_MONTH,
        "base_month": BASE_MONTH,
        "category": "餐饮",
        "currency": "USD",
    })
    usd_details = _json(url, f"/api/month-category-comparison/transactions?{usd_query}")
    require(usd_details["base_total_cents"] == 1234, "API USD 基准明细总额错误")
    require(usd_details["comparison_total_cents"] == 567, "API USD 对比明细总额错误")

    empty_query = urllib.parse.urlencode({
        "month": EMPTY_COMPARISON_MONTH,
        "base_month": EMPTY_BASE_MONTH,
    })
    empty = _json(url, f"/api/month-category-comparison?{empty_query}")
    require(empty["currencies"] == [], f"空月份 API 币种列表应为空：{empty}")
    require(
        "工资" not in {category["category"] for item in comparison["currencies"] for category in item["categories"]},
        "API 将工资收入混入分类净支出",
    )
    return {
        "summary": comparison,
        "cny_detail": details,
        "usd_detail": usd_details,
        "empty_month": empty,
    }


def _start_server(cli: Path, db_path: Path, port: int, log_path: Path) -> subprocess.Popen[bytes]:
    with log_path.open("ab") as log:
        return subprocess.Popen(
            [str(cli), "serve", "--db", str(db_path), "--host", "127.0.0.1", "--port", str(port)],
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


def _check_browser(url: str, evidence_dir: Path) -> None:
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        raise SystemExit("该冒烟验证需要预装 Playwright Python 包；不会自动安装浏览器。") from error

    browsers_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if not browsers_path or not Path(browsers_path).expanduser().is_dir():
        raise SystemExit("请将 PLAYWRIGHT_BROWSERS_PATH 设置为已有浏览器目录；不会下载浏览器。")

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
                if message.type == "error" else None,
            )
            page.on("pageerror", lambda error: browser_errors.append(f"pageerror: {error}"))
            page.on(
                "response",
                lambda response: browser_errors.append(f"HTTP {response.status}: {response.url}")
                if response.status >= 500 else None,
            )
            page.goto(
                f"{url}/month-category-comparison?month={EMPTY_COMPARISON_MONTH}"
                f"&base_month={EMPTY_BASE_MONTH}",
                wait_until="networkidle",
            )
            expect(page.locator("#baseMonth")).to_have_value(EMPTY_BASE_MONTH)
            expect(page.locator("#comparisonMonth")).to_have_value(EMPTY_COMPARISON_MONTH)
            expect(page.locator("#comparisonResults")).to_contain_text("这两个月暂无分类消费")
            page.screenshot(path=str(evidence_dir / "browser-empty-month.png"), full_page=True)

            page.locator("#baseMonth").fill(BASE_MONTH)
            page.locator("#comparisonMonth").fill(COMPARISON_MONTH)
            page.locator("#compareButton").click()
            cny_summary = page.locator('.currency-summary[aria-label="CNY 月度净支出汇总"]')
            usd_summary = page.locator('.currency-summary[aria-label="USD 月度净支出汇总"]')
            expect(cny_summary).to_contain_text("CNY 980.00")
            expect(cny_summary).to_contain_text("CNY 680.00")
            expect(usd_summary).to_contain_text("USD 12.34")
            expect(usd_summary).to_contain_text("USD 5.67")
            expect(page.locator("#comparisonResults [data-category]")).to_have_count(4)
            expect(page.locator("#comparisonResults")).not_to_contain_text("工资收入")
            page.screenshot(path=str(evidence_dir / "browser-summary.png"), full_page=True)

            page.locator('[data-category="餐饮"][data-currency="CNY"]').click()
            cny_detail = page.locator("#categoryTransactions")
            expect(page.locator("#detailPanel")).to_be_visible()
            expect(page.locator("#cliQuery")).to_contain_text(
                "--months '2024-12' '2025-01' --category '餐饮' --currency 'CNY'"
            )
            expect(cny_detail).to_contain_text(SPLIT_NOTE)
            expect(cny_detail).to_contain_text("跨月拆分退款")
            cny_base = cny_detail.locator(".month-transactions").nth(0)
            cny_comparison = cny_detail.locator(".month-transactions").nth(1)
            expect(cny_base.locator("h3")).to_contain_text("CNY 720.00")
            expect(cny_comparison.locator("h3")).to_contain_text("CNY 600.00")
            base_expense = cny_base.locator("tbody tr:not(.refund-row)")
            expect(base_expense).to_have_count(1)
            expect(base_expense.locator("td").nth(3)).to_have_text("CNY 800.00")
            expect(base_expense.locator("td").nth(4)).to_have_text("CNY 80.00")
            expect(base_expense.locator("td").nth(5)).to_have_text("CNY 720.00")
            expect(cny_base.locator("tbody tr.refund-row td").nth(1)).to_have_text("2025-01-01")
            expect(cny_comparison.locator("tbody tr.refund-row")).to_have_count(0)
            page.screenshot(path=str(evidence_dir / "browser-cny-detail.png"), full_page=True)

            page.locator('[data-category="餐饮"][data-currency="USD"]').click()
            expect(page.locator("#detailPanel")).to_be_visible()
            expect(page.locator("#cliQuery")).to_contain_text(
                "--months '2024-12' '2025-01' --category '餐饮' --currency 'USD'"
            )
            expect(page.locator("#categoryTransactions")).to_contain_text("美元基准月餐饮")
            expect(page.locator("#categoryTransactions")).to_contain_text("美元对比月餐饮")
            page.screenshot(path=str(evidence_dir / "browser-usd-detail.png"), full_page=True)
            params = urllib.parse.parse_qs(urllib.parse.urlparse(page.url).query)
            require(
                params.get("base_month") == [BASE_MONTH]
                and params.get("month") == [COMPARISON_MONTH]
                and params.get("category") == ["餐饮"]
                and params.get("currency") == ["USD"],
                f"USD 明细钻取 URL 错误：{page.url}",
            )

            page.go_back()
            expect(page.locator("#detailPanel")).to_be_visible()
            expect(page.locator("#cliQuery")).to_contain_text("--currency 'CNY'")
            expect(page.locator("#categoryTransactions")).to_contain_text(SPLIT_NOTE)
            params = urllib.parse.parse_qs(urllib.parse.urlparse(page.url).query)
            require(params.get("currency") == ["CNY"], f"浏览器后退未恢复 CNY 明细：{page.url}")
            page.screenshot(path=str(evidence_dir / "browser-back-to-cny.png"), full_page=True)

            page.go_back()
            expect(page.locator("#detailPanel")).to_be_hidden()
            expect(page.locator("#baseMonth")).to_have_value(BASE_MONTH)
            expect(page.locator("#comparisonMonth")).to_have_value(COMPARISON_MONTH)
            params = urllib.parse.parse_qs(urllib.parse.urlparse(page.url).query)
            require(
                params.get("base_month") == [BASE_MONTH]
                and params.get("month") == [COMPARISON_MONTH]
                and "category" not in params
                and "currency" not in params,
                f"收起明细后 URL 未保留月份或仍有筛选：{page.url}",
            )
            page.screenshot(path=str(evidence_dir / "browser-back-to-summary.png"), full_page=True)
            require(not browser_errors, "浏览器检测到错误：\n" + "\n".join(browser_errors))
        finally:
            browser.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="验证月差异分类明细 CLI、API 与真实浏览器")
    parser.add_argument(
        "--evidence-dir",
        type=Path,
        help="保留 CLI 输出、API 快照和浏览器关键截图的目录",
    )
    arguments = parser.parse_args()
    evidence_dir = arguments.evidence_dir
    if evidence_dir is None:
        evidence_dir = Path(tempfile.mkdtemp(prefix="pocket-ledger-month-difference-drilldown-"))
    evidence_dir.mkdir(parents=True, exist_ok=True)

    before_cli: str | None = None
    after_cli: str | None = None
    before_web: str | None = None
    after_web: str | None = None
    process: subprocess.Popen[bytes] | None = None
    try:
        with tempfile.TemporaryDirectory(
            prefix="pocket-ledger-month-difference-drilldown-work-",
            dir=os.environ.get("TMPDIR") or None,
        ) as folder:
            work = Path(folder)
            cli = _installed_cli(work)
            db_path = work / "ledger.sqlite3"
            log_path = work / "web.log"
            _seed_ledger(cli, db_path)
            before_cli = _snapshot_database(db_path)

            cli_outputs = _check_cli(cli, db_path)
            for name, output in cli_outputs.items():
                (evidence_dir / name).write_text(output, encoding="utf-8")
            after_cli = _snapshot_database(db_path)
            require(before_cli == after_cli, "只读 CLI 命令修改了账本数据库")

            url = f"http://127.0.0.1:{_port()}"
            process = _start_server(cli, db_path, int(urllib.parse.urlparse(url).port or 0), log_path)
            try:
                _wait_for_server(process, url, log_path)
                before_web = _snapshot_database(db_path)
                api_outputs = _check_api(url)
                for name, output in api_outputs.items():
                    (evidence_dir / f"api-{name.replace('_', '-')}.json").write_text(
                        json.dumps(output, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8",
                    )
                _check_browser(url, evidence_dir)
            finally:
                _stop_server(process)
                process = None

            after_web = _snapshot_database(db_path)
            require(before_web == after_web, "只读 API 或网页交互修改了账本数据库")
    finally:
        if process is not None:
            _stop_server(process)

    require(
        before_cli is not None and after_cli is not None
        and before_web is not None and after_web is not None,
        "数据库快照未能完成",
    )
    screenshots = sorted(evidence_dir.glob("browser-*.png"))
    require(len(screenshots) == 6, f"浏览器关键页面截图数量错误：{screenshots}")
    print(
        "月差异钻取冒烟通过：多币种 CLI/API/浏览器明细、跨月退款、"
        "浏览器历史回退与只读行为均正确。"
    )
    print(f"合成测试数据验收证据（CLI/API/浏览器截图）：{evidence_dir}")
    for screenshot in screenshots:
        print(f"浏览器关键页面截图：{screenshot}")


if __name__ == "__main__":
    main()
