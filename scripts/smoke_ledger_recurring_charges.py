#!/usr/bin/env python3
"""通过正式 CLI、HTTP API 和真实浏览器验收月度重复扣款。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any

from smoke_ledger_month_comparison import (
    browser_cache_candidates,
    child_environment,
    default_ledger_fingerprints,
    free_port,
    get_json,
    record_command,
    require,
    resolved_path,
    run_command,
    snapshot_database,
    stop_server,
    wait_for_server,
    writable_temp_dir,
    write_json,
)


ROOT = Path(__file__).resolve().parents[1]
MONTHS = ["2026-10", "2026-11", "2026-12"]
EXPECTED_TOTALS = {
    "2026-12": {"CNY": 3989, "USD": 999},
    "2026-10": {"CNY": 6979, "USD": 999},
    "2000-01": {},
}


def money(cents: int, currency: str) -> str:
    sign = "-" if cents < 0 else ""
    value = abs(cents)
    return f"{currency} {sign}{value // 100:,}.{value % 100:02d}"


def check_report(report: dict[str, Any], manifest: dict[str, Any], month: str) -> None:
    require(report["month"] == month and report["min_months"] == 3, "报告月份或连续月份阈值错误")
    require(report["monthly_totals_by_currency_cents"] == EXPECTED_TOTALS[month], "分币种月度汇总错误")
    expected = {
        (item["merchant"], item["currency"], item["amount_cents"]): item
        for item in manifest["candidates"]
    }
    candidates = report["candidates"]
    require(len(candidates) == 3, "应恰有三个重复扣款候选")
    actual = {(item["merchant"], item["currency"], item["amount_cents"]) for item in candidates}
    require(actual == set(expected), "候选商家、币种或单笔金额错误")
    excluded = set(manifest["excluded_transaction_ids"])
    for candidate in candidates:
        key = (candidate["merchant"], candidate["currency"], candidate["amount_cents"])
        fixture = expected[key]
        require(candidate["months"] == MONTHS and candidate["month_count"] == 3, "连续自然月计数错误")
        require((candidate["first_month"], candidate["last_month"]) == (MONTHS[0], MONTHS[-1]), "候选起止月份错误")
        require(candidate["transaction_ids"] == fixture["transaction_ids"], "原交易编号或日期顺序错误")
        require(candidate["transactions"] == fixture["transactions"], "原交易字段未完整保留")
        require(not excluded.intersection(candidate["transaction_ids"]), "排除样例进入了候选")
        require(all(item["amount_cents"] < 0 for item in candidate["transactions"]), "原始支出金额必须保留负数")
    require(sum(len(item["transactions"]) for item in candidates) == 10, "同月第二笔原交易丢失")


def check_cli(db: Path, evidence: Path, manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    prefix = manifest["cli"]
    reports = {}
    for month in EXPECTED_TOTALS:
        output = run_command(
            evidence, "cli-json-" + month,
            [*prefix, "transaction", "recurring-charges", "--month", month, "--json", "--db", str(db)],
            ROOT, child_environment(db),
        )
        report = json.loads(output)
        check_report(report, manifest, month)
        reports[month] = report
    text = run_command(
        evidence, "cli-text",
        [*prefix, "transaction", "recurring-charges", "--month", "2026-12", "--db", str(db)],
        ROOT, child_environment(db),
    )
    for candidate in reports["2026-12"]["candidates"]:
        header = (
            f"{candidate['merchant']}｜每笔 {money(candidate['amount_cents'], candidate['currency'])}｜"
            "连续 3 个月｜2026-10 至 2026-12"
        )
        require(header in text, "CLI 文本候选与 JSON 不一致")
        require("发生月份 2026-10、2026-11、2026-12" in text, "CLI 文本缺少连续月份")
        for item in candidate["transactions"]:
            line = (
                f"原交易 #{item['id']}｜{item['date']}｜{item['description']}｜"
                f"{money(item['amount_cents'], item['currency'])}｜{item['category']}"
            )
            require(line in text, "CLI 文本原交易与 JSON 不一致")
    for currency, cents in EXPECTED_TOTALS["2026-12"].items():
        require(f"{currency}｜{money(cents, currency)}" in text, "CLI 文本分币种合计错误")
    return reports


def start_server(prefix: list[str], db: Path, evidence: Path, port: int) -> subprocess.Popen[bytes]:
    command = [*prefix, "serve", "--db", str(db), "--host", "127.0.0.1", "--port", str(port)]
    record_command(evidence, "serve", command, ROOT)
    with (evidence / "serve.stdout.txt").open("wb") as stdout, (evidence / "serve.stderr.txt").open("wb") as stderr:
        return subprocess.Popen(command, cwd=ROOT, env=child_environment(db), stdout=stdout, stderr=stderr)


def check_browser(url: str, evidence: Path, report: dict[str, Any]) -> dict[str, Any]:
    from playwright.sync_api import expect, sync_playwright

    observations: dict[str, Any] = {
        "console_errors": [], "page_errors": [], "request_failures": [], "http_5xx": [],
        "followed_transaction_ids": [], "source_transaction_navigation": [],
    }
    with sync_playwright() as playwright:
        configured = os.environ.get("PLAYWRIGHT_EXECUTABLE_PATH", "").strip()
        executables = [resolved_path(configured)] if configured else []
        executables.append(resolved_path(playwright.chromium.executable_path))
        for cache in browser_cache_candidates():
            executables.extend(sorted(cache.glob("chromium-*/chrome-linux*/chrome"), reverse=True))
        executable = next((path for path in executables if path.is_file() and os.access(path, os.X_OK)), None)
        require(executable is not None, "未找到已安装的 Chromium")
        observations["browser_executable"] = str(executable)
        browser_environment = os.environ.copy()
        browser_environment["TMPDIR"] = "."
        original_cwd = Path.cwd()
        os.chdir(writable_temp_dir())
        try:
            browser = playwright.chromium.launch(executable_path=str(executable), args=["--no-sandbox"], env=browser_environment)
        finally:
            os.chdir(original_cwd)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 1100}, locale="zh-CN")
            page.on("console", lambda message: observations["console_errors"].append(message.text) if message.type == "error" else None)
            page.on("pageerror", lambda error: observations["page_errors"].append(str(error)))
            page.on("requestfailed", lambda request: observations["request_failures"].append(f"{request.url} {request.failure}"))
            page.on("response", lambda response: observations["http_5xx"].append(f"{response.status} {response.url}") if response.status >= 500 else None)
            page.goto(url + "/", wait_until="networkidle")
            expect(page.locator("#recurring-charges-link")).to_be_visible()
            page.locator("#recurring-charges-link").click()
            expect(page.locator("#recurring-charges-month")).to_be_visible()
            page.goto(url + "/recurring-charges?month=2026-12", wait_until="networkidle")
            expect(page.locator("#recurring-charges-month")).to_have_value("2026-12")
            expect(page.locator("#recurring-charges-scope")).to_have_text(report["scope"])
            articles = page.locator("article.recurring-charge-candidate")
            expect(articles).to_have_count(3)
            expect(page.locator("#recurring-charges-totals strong")).to_have_text(["CNY 39.89", "USD 9.99"])
            page.screenshot(path=str(evidence / "december-candidates.png"), full_page=True)
            sources = []
            for index, candidate in enumerate(report["candidates"]):
                article = articles.nth(index)
                expect(article.locator("h3")).to_have_text(candidate["merchant"])
                summary = article.locator(".candidate-summary")
                for value in (
                    "每笔 " + money(candidate["amount_cents"], candidate["currency"]),
                    "连续 3 个月", "2026-10 至 2026-12", "最近扣款 " + candidate["transactions"][-1]["date"],
                ):
                    expect(summary).to_contain_text(value)
                article.locator("summary").click()
                rows = article.locator("tbody tr")
                expect(rows).to_have_count(len(candidate["transactions"]))
                for row_index, item in enumerate(candidate["transactions"]):
                    row = rows.nth(row_index)
                    expect(row.locator("td")).to_have_text([
                        item["date"], item["description"], item["category"],
                        money(item["amount_cents"], item["currency"]), item["note"], f"#{item['id']} 详情",
                    ])
                    expect(row.locator("a.transaction-link")).to_have_attribute("href", f"/transactions/{item['id']}")
                    sources.append((candidate, item))
            page.screenshot(path=str(evidence / "expanded-source-transactions.png"), full_page=True)
            for candidate, item in sources:
                link = page.locator(f'a.transaction-link[href="/transactions/{item["id"]}"]')
                link.locator("xpath=ancestor::details").evaluate("element => element.open = true")
                link.click()
                target_url = url + f"/transactions/{item['id']}"
                expect(page).to_have_url(target_url)
                expect(page.locator("h1")).to_have_text("交易拆分")
                details = page.locator("dl.details").first
                detail_values = dict(zip(
                    details.locator("dt").all_text_contents(),
                    details.locator("dd").all_text_contents(),
                ))
                expected_details = {
                    "商户/摘要": item["description"],
                    "日期": item["date"],
                    "原始分类": item["category"],
                }
                require(
                    all(detail_values.get(label) == value for label, value in expected_details.items()),
                    f"原交易详情与候选记录不一致：#{item['id']}",
                )
                observations["followed_transaction_ids"].append(item["id"])
                observations["source_transaction_navigation"].append({
                    "candidate": {
                        "merchant": candidate["merchant"],
                        "currency": candidate["currency"],
                        "amount_cents": candidate["amount_cents"],
                    },
                    "transaction_id": item["id"],
                    "link_href": f"/transactions/{item['id']}",
                    "destination_url": page.url,
                    "destination_heading": "交易拆分",
                    "verified_details": {
                        label: detail_values[label] for label in expected_details
                    },
                })
                if len(observations["followed_transaction_ids"]) == 1:
                    page.screenshot(path=str(evidence / "source-transaction-detail.png"), full_page=True)
                page.go_back(wait_until="networkidle")
            for month in ("2026-10", "2000-01"):
                page.locator("#recurring-charges-month").fill(month)
                page.locator("#recurring-charges-filters button").click()
                expect(page.locator("#recurring-charges-month")).to_have_value(month)
                expect(page.locator("article.recurring-charge-candidate")).to_have_count(3)
                totals = EXPECTED_TOTALS[month]
                if totals:
                    expect(page.locator("#recurring-charges-totals strong")).to_have_text([money(cents, currency) for currency, cents in totals.items()])
                else:
                    expect(page.locator("#recurring-charges-totals")).to_have_text("该月没有候选扣款交易。")
                page.screenshot(path=str(evidence / (month + "-totals.png")), full_page=True)
            observations["checks"] = ["首页入口", "三个历史候选", "分币种月度合计", "正数单笔扣款", "负数原交易全部字段", "同月多笔保留", "逐笔打开原交易详情", "切换月份", "空月份"]
        finally:
            write_json(evidence / "browser-observations.json", observations)
            browser.close()
    for key in ("console_errors", "page_errors", "request_failures", "http_5xx"):
        require(not observations[key], f"浏览器出现 {key}，详见 browser-observations.json")
    return observations


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, help="命令、输出、JSON 和截图目录")
    parser.add_argument("--browser", action="store_true", help="兼容参数，默认已运行真实浏览器")
    arguments = parser.parse_args()
    temporary_root = writable_temp_dir()
    evidence = arguments.output_dir or Path(tempfile.mkdtemp(prefix="pocket-ledger-recurring-charges-evidence-", dir=temporary_root))
    evidence = evidence.expanduser().resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    print(f"验收证据目录 {evidence}", flush=True)
    default_before = default_ledger_fingerprints()
    with tempfile.TemporaryDirectory(prefix="pocket-ledger-recurring-charges-work-", dir=temporary_root) as temporary:
        db = Path(temporary) / "ledger.sqlite3"
        manifest = json.loads(run_command(
            evidence, "seed", [sys.executable, str(ROOT / "examples/recurring_charges/seed.py"), "--db", str(db), "--evidence-dir", str(evidence)],
            ROOT, child_environment(db), timeout=180,
        ))
        write_json(evidence / "seed-manifest.json", manifest)
        cli_before = snapshot_database(db)
        (evidence / "cli-database-before.json").write_text(cli_before, encoding="utf-8")
        reports = check_cli(db, evidence, manifest)
        cli_after = snapshot_database(db)
        (evidence / "cli-database-after.json").write_text(cli_after, encoding="utf-8")
        require(cli_before == cli_after, "CLI 分析改变了账本 schema 或记录")
        port = free_port()
        url = f"http://127.0.0.1:{port}"
        process = start_server(manifest["cli"], db, evidence, port)
        try:
            wait_for_server(process, url)
            get_json(url, evidence, "prewarm-dashboard", "/api/dashboard", month="2026-12")
            before = snapshot_database(db)
            (evidence / "database-before.json").write_text(before, encoding="utf-8")
            for month, report in reports.items():
                api = get_json(url, evidence, "api-" + month, "/api/recurring-charges", month=month)
                require(api == report, "HTTP API 与 CLI JSON 不一致")
            browser = check_browser(url, evidence, reports["2026-12"])
        finally:
            stop_server(process)
        after = snapshot_database(db)
        (evidence / "database-after.json").write_text(after, encoding="utf-8")
        require(before == after, "API 或浏览器分析改变了账本 schema 或记录")
        require(default_before == default_ledger_fingerprints(), "默认账本文件发生变化")
        write_json(evidence / "summary.json", {
            "passed": True, "cli": manifest["cli"], "candidate_count": 3,
            "source_transaction_count": 10, "monthly_totals_by_currency_cents": EXPECTED_TOTALS,
            "cli_database_unchanged": True, "database_unchanged": True,
            "schema_and_rows_sha256_before": hashlib.sha256(before.encode()).hexdigest(),
            "schema_and_rows_sha256_after": hashlib.sha256(after.encode()).hexdigest(),
            "default_ledger_files_unchanged": True, "browser": browser,
        })
    print("通过 CLI、API、真实浏览器与十笔原账跳转，schema 和全部表记录保持一致。")
    print(f"日志与截图 {evidence}")


if __name__ == "__main__":
    main()
