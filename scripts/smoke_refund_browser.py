#!/usr/bin/env python3
"""用真实浏览器操作退款关联页面并保存验收材料。"""

from __future__ import annotations

import atexit
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "examples" / "refund_example.csv"
EVIDENCE = ROOT / "artifacts" / "refunds"
DB_PATH = EVIDENCE / "browser-smoke.sqlite3"


def cleanup_database() -> None:
    for suffix in ("", "-shm", "-wal", "-journal"):
        Path(str(DB_PATH) + suffix).unlink(missing_ok=True)


def start_server(port: int) -> subprocess.Popen:
    executable = shutil.which("pocket-ledger")
    command = ([executable, "serve"] if executable else [sys.executable, "-m", "pocket_ledger", "serve"])
    command += ["--db", str(DB_PATH), "--host", "127.0.0.1", "--port", str(port)]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def stop_server(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def wait_ready(process: subprocess.Popen, page: Page, url: str) -> None:
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError("口袋账本服务提前退出")
        try:
            response = page.request.get(url)
            if response.status == 200:
                return
        except Exception:
            time.sleep(0.1)
    raise AssertionError("口袋账本服务未能启动")


def visible_amount(page: Page, selector: str, expected: str) -> None:
    expect(page.locator(selector)).to_have_text(expected)


def transaction_ids(page: Page) -> dict[str, str]:
    transactions = page.evaluate("""async () => {
      const response = await fetch('/api/transactions');
      const result = await response.json();
      return Array.isArray(result) ? result : result.transactions || [];
    }""")
    return {item["description"]: str(item["id"]) for item in transactions}


def save_page(page: Page, name: str) -> None:
    (EVIDENCE / f"{name}.html").write_text(page.content(), encoding="utf-8")
    page.screenshot(path=str(EVIDENCE / f"{name}.png"), full_page=True)


def associate_from_detail(page: Page, base: str, refund_id: str) -> None:
    page.goto(f"{base}/transactions/{refund_id}")
    expect(page.get_by_role("heading", name="交易详情")).to_be_visible()
    page.get_by_role("button", name="搜索并关联原支出").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    page.locator("#candidate-search").fill("咖啡机")
    candidate = page.locator(".candidate").filter(has_text="咖啡机")
    expect(candidate).to_be_visible()
    candidate.get_by_role("button", name="关联").click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_role("status")).to_contain_text("已关联")


def check_summary(page: Page, month: str, values: dict[str, str]) -> None:
    page.locator("#month").fill(month)
    page.locator("#month").dispatch_event("change")
    for selector, expected in values.items():
        visible_amount(page, selector, expected)


def main() -> None:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    atexit.register(cleanup_database)
    cleanup_database()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    process = start_server(port)

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=["--no-sandbox"])
            page = browser.new_page(viewport={"width": 1440, "height": 1000}, locale="zh-CN")
            wait_ready(process, page, base)
            page.goto(f"{base}/refund-links")
            expect(page.get_by_role("heading", name=re.compile(r"退款关联原支出，\s*实际花费一目了然。"))).to_be_visible()

            page.locator("#csv-file").set_input_files(str(SAMPLE))
            assert "咖啡机第二次退款" in page.locator("#csv-text").input_value()
            page.get_by_role("button", name="导入账单").click()
            expect(page.locator("#notice")).to_contain_text("已导入 7 笔交易")
            expect(page.locator("#transactions-body")).to_contain_text("咖啡机部分退款")
            ids = transaction_ids(page)
            source_id = ids["咖啡机"]
            first_refund_id = ids["咖啡机部分退款"]
            second_refund_id = ids["咖啡机第二次退款"]

            check_summary(page, "2026-01", {
                "#ordinary-income": "¥5,000.00",
                "#cash-refunds": "¥200.00",
                "#cash-expenses": "¥1,500.00",
                "#cash-net": "¥3,700.00",
                "#net-expense": "¥1,500.00",
            })
            (EVIDENCE / "浏览器关联前.json").write_text(json.dumps({
                "month": "2026-01",
                "ordinary_income": page.locator("#ordinary-income").inner_text(),
                "cash_refunds": page.locator("#cash-refunds").inner_text(),
                "cash_expenses": page.locator("#cash-expenses").inner_text(),
                "net_cashflow": page.locator("#cash-net").inner_text(),
                "net_expense": page.locator("#net-expense").inner_text(),
            }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            refund_row = page.locator("#transactions-body tr").filter(has_text="咖啡机部分退款")
            refund_row.get_by_role("button", name="搜索并关联原支出").click()
            dialog = page.get_by_role("dialog")
            expect(dialog).to_be_visible()
            page.locator("#candidate-search").fill("咖啡机")
            candidate = page.locator(".candidate").filter(has_text="咖啡机")
            expect(candidate).to_be_visible()
            candidate.get_by_role("button", name="关联").click()
            expect(dialog).to_be_hidden()
            expect(refund_row).to_contain_text("累计退款 ¥200.00")

            associate_from_detail(page, base, second_refund_id)
            page.goto(f"{base}/refund-links")
            check_summary(page, "2026-01", {
                "#ordinary-income": "¥5,000.00",
                "#cash-refunds": "¥200.00",
                "#cash-expenses": "¥1,500.00",
                "#cash-net": "¥3,700.00",
                "#gross-expense": "¥1,500.00",
                "#linked-refunds": "¥500.00",
                "#net-expense": "¥1,000.00",
            })
            categories = page.locator("#categories").inner_text()
            assert "家电" in categories and "¥700.00" in categories
            assert "食品" in categories and "¥300.00" in categories
            save_page(page, "浏览器关联后一月")

            check_summary(page, "2026-02", {
                "#ordinary-income": "¥4,000.00",
                "#cash-refunds": "¥300.00",
                "#cash-expenses": "¥500.00",
                "#cash-net": "¥3,800.00",
                "#net-expense": "¥500.00",
            })
            save_page(page, "浏览器关联后二月")

            page.goto(f"{base}/transactions/{source_id}")
            expect(page.locator("body")).to_contain_text("原额 ¥1,200.00 · 累计退款 ¥500.00 · 实际支出 ¥700.00")
            page.goto(f"{base}/transactions/{first_refund_id}")
            page.get_by_role("button", name="解除关联").click()
            expect(page.get_by_role("heading", name="交易详情")).to_be_visible()
            expect(page.locator("body")).to_contain_text("尚未关联原支出")
            page.goto(f"{base}/refund-links")
            check_summary(page, "2026-01", {"#linked-refunds": "¥300.00", "#net-expense": "¥1,200.00"})
            save_page(page, "浏览器解除后")

            associate_from_detail(page, base, first_refund_id)
            page.goto(f"{base}/refund-links")
            check_summary(page, "2026-01", {"#linked-refunds": "¥500.00", "#net-expense": "¥1,000.00"})
            save_page(page, "浏览器重新关联后")

            with page.expect_download() as download_info:
                page.locator('a[href="/api/export.csv"]').click()
            download_info.value.save_as(str(EVIDENCE / "浏览器退款账本导出.csv"))
            stop_server(process)
            process = start_server(port)
            wait_ready(process, page, base)
            page.goto(f"{base}/refund-links")
            linked_row = page.locator("#transactions-body tr").filter(has_text="咖啡机部分退款")
            expect(linked_row).to_contain_text("累计退款 ¥500.00")
            expect(linked_row).to_contain_text("实际支出 ¥700.00")
            check_summary(page, "2026-01", {"#net-expense": "¥1,000.00"})
            save_page(page, "浏览器重启后")
            browser.close()
    finally:
        stop_server(process)

    cleanup_database()
    print("真实浏览器退款关联冒烟通过，截图、页面和 CSV 已保存到 artifacts/refunds/")


if __name__ == "__main__":
    main()
