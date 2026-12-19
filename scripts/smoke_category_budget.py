"""通过真实 CLI 与网页 API 验证分类月预算概览。"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _environment() -> dict[str, str]:
    return {
        **os.environ,
        "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def _cli_command() -> list[str]:
    configured_cli = os.environ.get("POCKET_LEDGER_CLI")
    if configured_cli:
        resolved = shutil.which(configured_cli)
        executable = Path(resolved or configured_cli).expanduser()
        if not executable.is_file() or not os.access(executable, os.X_OK):
            raise SystemExit(f"POCKET_LEDGER_CLI 不是可执行文件：{configured_cli}")
        return [str(executable.resolve())]
    return [sys.executable, "-m", "pocket_ledger"]


def _run_cli(db_path: Path, *args: str) -> str:
    result = subprocess.run(
        [*_cli_command(), *args, "--db", str(db_path)],
        cwd=ROOT,
        env=_environment(),
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return result.stdout


def _api_json(
    base_url: str,
    path: str,
    method: str = "GET",
    payload: dict[str, object] | None = None,
) -> dict[str, object]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(base_url + path, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise AssertionError(f"API {method} {path} 失败：HTTP {error.code} {body}") from error


def _start_server(db_path: Path, port: int, log_path: Path) -> subprocess.Popen:
    with log_path.open("a", encoding="utf-8") as log:
        return subprocess.Popen(
            [
                *_cli_command(),
                "serve",
                "--db",
                str(db_path),
                "--port",
                str(port),
            ],
            cwd=ROOT,
            env=_environment(),
            stdout=log,
            stderr=subprocess.STDOUT,
        )


def _wait_for_server(process: subprocess.Popen, base_url: str, log_path: Path) -> None:
    for _ in range(200):
        if process.poll() is not None:
            details = log_path.read_text(encoding="utf-8")
            raise RuntimeError(f"网页进程提前退出：{details}")
        try:
            with urllib.request.urlopen(base_url + "/", timeout=0.5) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError):
            time.sleep(0.1)
    details = log_path.read_text(encoding="utf-8")
    raise RuntimeError(f"网页未能启动：{details}")


def _stop_server(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _category(data: dict[str, object], name: str) -> dict[str, object]:
    categories = data.get("categories")
    assert isinstance(categories, list), data
    matches = [item for item in categories if item.get("category") == name]
    assert len(matches) == 1, data
    item = matches[0]
    assert isinstance(item, dict), item
    return item


def _check_browser(base_url: str) -> None:
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        raise SystemExit(
            "--browser 需要预装 Playwright Python 包；不会自动安装。"
        ) from error

    browsers_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if not browsers_path or not Path(browsers_path).expanduser().is_dir():
        raise SystemExit(
            "--browser 需要 PLAYWRIGHT_BROWSERS_PATH 指向已有浏览器目录；不会下载浏览器。"
        )

    browser_errors: list[str] = []
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(
                executable_path=os.environ.get("PLAYWRIGHT_EXECUTABLE_PATH"),
                args=["--no-sandbox"],
            )
        except Exception as error:
            raise SystemExit(
                "无法启动 Playwright Chromium；请确认 PLAYWRIGHT_BROWSERS_PATH 中已安装 Chromium。"
            ) from error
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
            page.goto(f"{base_url}/?month=2099-02", wait_until="networkidle")

            food_budget = page.locator("#budgets .budget-item").filter(has_text="餐饮")
            expect(food_budget).to_have_count(1)
            expect(food_budget).to_contain_text("¥75.00 / ¥50.00")
            expect(food_budget).to_contain_text("超支提醒：超出 ¥25.00")

            transit_category = page.locator(
                '#categories [data-category-drilldown]'
            ).filter(has_text="交通")
            expect(transit_category).to_have_count(1)
            expect(transit_category).to_contain_text("实际 ¥25.80")
            expect(transit_category).to_contain_text("未设置预算")

            if browser_errors:
                raise AssertionError("浏览器检测到错误：\n" + "\n".join(browser_errors))
        finally:
            browser.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="分类月预算 CLI、API 与可选浏览器冒烟验证")
    parser.add_argument(
        "--browser",
        action="store_true",
        help="额外用 Playwright 和已安装的 Chromium 检查预算与分类面板",
    )
    arguments = parser.parse_args()

    month = "2099-02"
    budgeted_category = "餐饮"
    unbudgeted_category = "交通"
    with tempfile.TemporaryDirectory(prefix="category-budget-") as directory:
        work = Path(directory)
        db_path = work / "ledger.sqlite3"
        log_path = work / "web.log"
        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"
        server = _start_server(db_path, port, log_path)
        try:
            _wait_for_server(server, base_url, log_path)

            saved = _run_cli(
                db_path,
                "budget",
                "set",
                "--month",
                month,
                "--category",
                budgeted_category,
                "--amount",
                "100.00",
            )
            assert f"已保存 {month} {budgeted_category} 月预算 100.00 元" in saved, saved

            updated = _api_json(
                base_url,
                "/api/budgets",
                "POST",
                {"month": month, "category": budgeted_category, "amount": 50.00},
            )
            assert updated["budget"]["amount_cents"] == 5000, updated

            for day, description, amount, category in (
                ("2099-02-03", "午餐", "-45.00", budgeted_category),
                ("2099-02-18", "晚餐", "-20.00", budgeted_category),
                ("2099-02-10", "公交", "-5.80", unbudgeted_category),
            ):
                _run_cli(
                    db_path,
                    "transaction",
                    "add",
                    "--date",
                    day,
                    "--description",
                    description,
                    "--amount",
                    amount,
                    "--category",
                    category,
                )

            split_saved = _api_json(
                base_url,
                "/api/transactions",
                "POST",
                {
                    "date": "2099-02-24",
                    "description": "超市采购拆分",
                    "amount": "-30.00",
                    "category": "杂项",
                    "splits": [
                        {"category": budgeted_category, "amount_cents": 1000},
                        {"category": unbudgeted_category, "amount_cents": 2000},
                    ],
                },
            )
            split_transaction_id = split_saved["transaction"]["id"]
            split_detail = _api_json(
                base_url, f"/api/transactions/{split_transaction_id}"
            )
            parent_amount_cents = split_detail["transaction"]["amount_cents"]
            split_rows = split_detail["splits"]
            assert split_detail["transaction"]["signed_amount_cents"] == -3000, split_detail
            assert sum(item["amount_cents"] for item in split_rows) == parent_amount_cents, split_detail
            assert {
                item["category"]: item["amount_cents"] for item in split_rows
            } == {budgeted_category: 1000, unbudgeted_category: 2000}, split_detail

            other_month = _api_json(
                base_url,
                "/api/transactions",
                "POST",
                {
                    "date": "2099-03-02",
                    "description": "三月午餐",
                    "amount": "-12.00",
                    "category": budgeted_category,
                },
            )
            other_month_id = other_month["transaction"]["id"]

            overview = _api_json(base_url, f"/api/category-budgets?month={month}")
            food = _category(overview, budgeted_category)
            assert food["amount_cents"] == 5000, food
            assert food["spent_cents"] == 7500, food
            assert food["remaining_cents"] == -2500, food
            assert food["over_budget"] is True, food
            transit = _category(overview, unbudgeted_category)
            assert transit["budgeted"] is False, transit
            assert transit["spent_cents"] == 2580, transit
            assert transit["amount_cents"] is None, transit
            assert overview["summary"]["consumption"]["gross_expense_cents"] == 10080, overview

            food_query = urllib.parse.urlencode({"month": month, "category": budgeted_category})
            food_detail = _api_json(
                base_url, f"/api/category-budgets/transactions?{food_query}"
            )
            food_split = next(
                item for item in food_detail["transactions"]
                if item["id"] == split_transaction_id
            )
            assert food_split["gross_expense_cents"] == 1000, food_split
            assert other_month_id not in {
                item["id"] for item in food_detail["transactions"]
            }, food_detail

            query = urllib.parse.urlencode({"month": month, "category": "不存在的分类"})
            unknown_detail = _api_json(
                base_url, f"/api/category-budgets/transactions?{query}"
            )
            assert unknown_detail["transactions"] == [], unknown_detail

            budget_list = _run_cli(db_path, "budget", "list", "--month", month)
            assert (
                f"{budgeted_category}｜预算 50.00 元｜已用 75.00 元｜剩余 -25.00 元｜"
                "进度 150.0%｜超支提醒｜超支金额 25.00 元"
            ) in budget_list, budget_list
            assert f"{unbudgeted_category}｜实际消费 25.80 元｜未设置预算" in budget_list, budget_list

            summary = _run_cli(db_path, "transaction", "summary", "--month", month)
            assert (
                f"{budgeted_category}｜预算 50.00 元｜已用 75.00 元｜剩余 -25.00 元｜"
                "进度 150.0%｜超支提醒｜超支金额 25.00 元"
            ) in summary, summary
            assert (
                f"{unbudgeted_category}｜实际消费 25.80 元｜未设置预算"
            ) in summary, summary
            assert "总支出 100.80 元" in summary, summary
            assert "原始支出 100.80 元" in summary, summary
            print("分类月预算 CLI/API 冒烟通过：拆分、跨月隔离、超支、无预算及空明细均正确。")
            if arguments.browser:
                _check_browser(base_url)
                print("分类月预算浏览器冒烟通过：超支金额与无预算分类面板均正确。")
        finally:
            _stop_server(server)


if __name__ == "__main__":
    main()
