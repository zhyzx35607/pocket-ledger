#!/usr/bin/env python3
"""用临时账本和真实浏览器验收分类预算逐笔交易明细。"""

from __future__ import annotations

import argparse
import atexit
import json
import os
import re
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
from typing import Any

from playwright.sync_api import Page, expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = Path(tempfile.gettempdir()) / "pocket-ledger-budget-transaction-detail-browser-verification"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def start_server(db_path: Path, port: int, log_file) -> subprocess.Popen:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.Popen(
        [sys.executable, "-m", "pocket_ledger", "serve", "--db", str(db_path), "--port", str(port)],
        cwd=ROOT,
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )


def stop_server(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def wait_for_server(process: subprocess.Popen, base_url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"网页服务提前退出：{log_path.read_text(encoding='utf-8')}")
        try:
            with urllib.request.urlopen(base_url + "/", timeout=0.5) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError):
            time.sleep(0.1)
    raise RuntimeError(f"网页服务未能启动：{log_path.read_text(encoding='utf-8')}")


def request_json(base_url: str, path: str, method: str = "GET", payload: dict | None = None) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(base_url + path, data=body, method=method)
    if body is not None:
        request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def cli(db_path: Path, *args: str) -> str:
    result = subprocess.run(
        [sys.executable, "-m", "pocket_ledger", *args, "--db", str(db_path)],
        cwd=ROOT,
        env={
            **os.environ,
            "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        text=True,
        capture_output=True,
        check=True,
    )
    return result.stdout


def save_json(name: str, value: Any) -> None:
    (EVIDENCE / name).write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def save_page(page: Page, name: str) -> None:
    (EVIDENCE / f"{name}.html").write_text(page.content(), encoding="utf-8")
    page.screenshot(path=str(EVIDENCE / f"{name}.png"), full_page=True)


def record_failed_request(request, browser_errors: list[str]) -> None:
    failure = request.failure or "unknown failure"
    if (
        failure == "net::ERR_ABORTED"
        and urllib.parse.urlparse(request.url).path == "/export.csv"
    ):
        return
    browser_errors.append(f"requestfailed: {request.url}: {failure}")


def run_cli_logged(db_path: Path, cli_log: list[str], *args: str) -> str:
    output = cli(db_path, *args)
    cli_log.append("$ python -m pocket_ledger " + " ".join(args) + f" --db {db_path}\n{output}")
    return output


def create_transaction(base_url: str, payload: dict[str, Any]) -> dict[str, Any]:
    return request_json(base_url, "/api/transactions", "POST", payload)["transaction"]


def main() -> None:
    parser = argparse.ArgumentParser(description="真实浏览器分类预算交易明细验收")
    parser.add_argument("--artifacts-dir", type=Path, help="验收材料输出目录")
    arguments = parser.parse_args()

    global EVIDENCE
    EVIDENCE = arguments.artifacts_dir or Path(
        os.environ.get("POCKET_LEDGER_BROWSER_ARTIFACTS", EVIDENCE)
    )
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    server_log_path = EVIDENCE / "server.log"
    cli_log: list[str] = []
    browser_errors: list[str] = []
    process: subprocess.Popen | None = None

    with tempfile.TemporaryDirectory(prefix="budget-transaction-detail-") as temp:
        db_path = Path(temp) / "ledger.sqlite3"
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        with server_log_path.open("w", encoding="utf-8") as server_log:
            process = start_server(db_path, port, server_log)
            atexit.register(stop_server, process)
            try:
                wait_for_server(process, base_url, server_log_path)

                for month, category, amount in (
                    ("2099-02", "餐饮", 100),
                    ("2099-02", "交通", 100),
                    ("2099-02", "娱乐", 50),
                    ("2099-03", "餐饮", 100),
                    ("2099-03", "娱乐", 50),
                ):
                    request_json(
                        base_url,
                        "/api/budgets",
                        "POST",
                        {"month": month, "category": category, "amount": amount},
                    )

                split_expense = create_transaction(base_url, {
                    "date": "2099-02-03",
                    "description": "二月拆分聚餐",
                    "amount": -100,
                    "category": "综合消费",
                    "splits": [
                        {"category": "餐饮", "amount_cents": 6000, "note": "聚餐"},
                        {"category": "交通", "amount_cents": 4000, "note": "往返"},
                    ],
                })
                create_transaction(base_url, {
                    "date": "2099-02-08",
                    "description": "二月午餐",
                    "amount": -30,
                    "category": "餐饮",
                })

                received_output = run_cli_logged(
                    db_path,
                    cli_log,
                    "transaction", "refund", str(split_expense["id"]),
                    "--amount", "20", "--date", "2099-03-04",
                    "--item", "餐饮=20", "--yes",
                )
                pending_output = run_cli_logged(
                    db_path,
                    cli_log,
                    "transaction", "refund", str(split_expense["id"]),
                    "--amount", "10", "--date", "2099-03-05",
                    "--item", "餐饮=10", "--pending", "--yes",
                )
                received_match = re.search(r"已登记已到账 #(\d+)", received_output)
                pending_match = re.search(r"已登记待退款 #(\d+)", pending_output)
                if not received_match or not pending_match:
                    raise AssertionError("CLI 未返回预期的到账退款与待退款编号")
                received_refund_id = int(received_match.group(1))
                pending_refund_id = int(pending_match.group(1))

                february_budgets = request_json(
                    base_url, "/api/category-budgets?month=2099-02"
                )
                february_food = request_json(
                    base_url,
                    "/api/category-budgets/transactions?" + urllib.parse.urlencode({
                        "month": "2099-02", "category": "餐饮",
                    }),
                )
                february_empty = request_json(
                    base_url,
                    "/api/category-budgets/transactions?" + urllib.parse.urlencode({
                        "month": "2099-02", "category": "娱乐",
                    }),
                )
                march_budgets = request_json(
                    base_url, "/api/category-budgets?month=2099-03"
                )
                march_food = request_json(
                    base_url,
                    "/api/category-budgets/transactions?" + urllib.parse.urlencode({
                        "month": "2099-03", "category": "餐饮",
                    }),
                )
                for name, value in (
                    ("api-category-budgets-2099-02.json", february_budgets),
                    ("api-category-transactions-food-2099-02.json", february_food),
                    ("api-category-transactions-empty-2099-02.json", february_empty),
                    ("api-category-budgets-2099-03.json", march_budgets),
                    ("api-category-transactions-food-2099-03.json", march_food),
                ):
                    save_json(name, value)

                february_by_category = {
                    item["category"]: item for item in february_budgets["budgets"]
                }
                food_detail = february_food["transactions"]
                if february_by_category["餐饮"]["spent_cents"] != 7000:
                    raise AssertionError(
                        "到账退款应抵扣原消费月份，待退款不能降低餐饮净支出，应为 7000 分"
                    )
                if sum(item["gross_expense_cents"] for item in food_detail) != 9000:
                    raise AssertionError("餐饮分类的逐笔支出合计应为 9000 分")
                if sum(item["refund_cents"] for item in food_detail) != 2000:
                    raise AssertionError("餐饮分类的到账退款分配合计应为 2000 分")
                if sum(item["amount_cents"] for item in food_detail) != 7000:
                    raise AssertionError("餐饮分类明细净贡献合计应为 7000 分")
                split_row = next(item for item in food_detail if item["id"] == split_expense["id"])
                if split_row["gross_expense_cents"] != 6000:
                    raise AssertionError("拆分消费的餐饮分类支出应为 6000 分")
                if split_row["refund_cents"] != 2000 or split_row["amount_cents"] != 4000:
                    raise AssertionError("跨月到账退款应在拆分消费的餐饮分类分配 2000 分")
                if [refund["id"] for refund in split_row["refunds"]] != [received_refund_id]:
                    raise AssertionError("分类明细应仅列出关联的已到账退款")
                if pending_refund_id in {
                    refund["id"] for item in food_detail for refund in item["refunds"]
                }:
                    raise AssertionError("待退款不能作为预算抵扣明细列出")
                if february_empty["transactions"] or march_food["transactions"]:
                    raise AssertionError("空分类及退款到账月份不应产生原消费分类明细")

                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(args=["--no-sandbox"])
                    page = browser.new_page(
                        viewport={"width": 1440, "height": 1050}, locale="zh-CN"
                    )
                    page.on(
                        "console",
                        lambda message: browser_errors.append(f"console.error: {message.text}")
                        if message.type == "error" else None,
                    )
                    page.on("pageerror", lambda error: browser_errors.append(f"pageerror: {error}"))
                    page.on(
                        "requestfailed",
                        lambda request: record_failed_request(request, browser_errors),
                    )
                    page.on(
                        "response",
                        lambda response: browser_errors.append(
                            f"HTTP {response.status}: {response.url}"
                        ) if response.status >= 500 else None,
                    )
                    try:
                        page.goto(f"{base_url}/category-budgets?month=2099-02")
                        expect(page.locator("#month")).to_have_value("2099-02")
                        food_card = page.locator(".category-card").filter(has_text="餐饮")
                        food_button = food_card.locator(
                            '[data-toggle-category-transactions="餐饮"]'
                        )
                        expect(food_button).to_be_visible()
                        food_button.click()
                        food_panel = food_card.locator('[data-category-detail="餐饮"]')
                        expect(food_panel).to_be_visible()
                        expect(food_panel.locator("[data-expense-id]")).to_have_count(2)
                        expect(food_panel.locator("[data-refund-id]")).to_have_count(1)
                        expect(food_panel).to_contain_text("明细合计 ¥70.00 · 预算汇总 ¥70.00 · 一致")

                        source_row = food_panel.locator(
                            f'[data-expense-id="{split_expense["id"]}"]'
                        )
                        expect(source_row).to_contain_text("¥60.00")
                        expect(source_row.locator("a[data-expense-detail]")).to_have_attribute(
                            "href", f"/transactions/{split_expense['id']}"
                        )
                        refund_row = food_panel.locator(
                            f'[data-refund-id="{received_refund_id}"]'
                        )
                        expect(refund_row).to_contain_text("2099-03-04")
                        expect(refund_row).to_contain_text("¥20.00")
                        expect(refund_row.locator("a[data-refund-detail]")).to_have_attribute(
                            "href", f"/transactions/{received_refund_id}?ledger=refund"
                        )
                        expect(food_panel.locator(f'[data-refund-id="{pending_refund_id}"]')).to_have_count(0)
                        save_page(page, "browser-detail-food-february")

                        entertainment_card = page.locator(".category-card").filter(has_text="娱乐")
                        entertainment_card.locator(
                            '[data-toggle-category-transactions="娱乐"]'
                        ).click()
                        entertainment_panel = entertainment_card.locator(
                            '[data-category-detail="娱乐"]'
                        )
                        expect(entertainment_panel).to_be_visible()
                        expect(entertainment_panel).to_contain_text("暂无交易")
                        save_page(page, "browser-empty-category-february")

                        page.locator("#month").fill("2099-03")
                        page.locator("#month").dispatch_event("change")
                        expect(page.locator("#month")).to_have_value("2099-03")
                        march_card = page.locator(".category-card").filter(has_text="餐饮")
                        march_button = march_card.locator(
                            '[data-toggle-category-transactions="餐饮"]'
                        )
                        march_button.click()
                        march_panel = march_card.locator('[data-category-detail="餐饮"]')
                        expect(march_panel).to_be_visible()
                        expect(march_panel).to_contain_text("暂无交易")
                        expect(march_panel.locator("[data-expense-id]")).to_have_count(0)
                        save_page(page, "browser-month-switch-march")

                    finally:
                        browser.close()

                save_json("browser-errors.json", browser_errors)
                (EVIDENCE / "cli.log").write_text("\n".join(cli_log), encoding="utf-8")
                if browser_errors:
                    raise AssertionError(
                        "浏览器检测到运行错误：" + "；".join(browser_errors)
                    )
                print(f"分类预算交易明细浏览器冒烟通过，验收材料：{EVIDENCE}")
            finally:
                stop_server(process)
                (EVIDENCE / "cli.log").write_text("\n".join(cli_log), encoding="utf-8")
                if not (EVIDENCE / "browser-errors.json").exists():
                    save_json("browser-errors.json", browser_errors)


if __name__ == "__main__":
    main()
