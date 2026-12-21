#!/usr/bin/env python3
"""通过正式 CLI 和 Chromium 验收重复交易只读核对流程。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from typing import Any

from smoke_ledger_month_comparison import (
    browser_cache_candidates,
    child_environment,
    default_ledger_fingerprints,
    free_port,
    installed_cli,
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
SEED = ROOT / "examples" / "duplicate_review" / "seed.py"
MONTH = "2026-12"


def database_counts(db: Path) -> dict[str, int]:
    uri = "file:" + str(db).replace("?", "%3F") + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        tables = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        ).fetchall()
        counts = {}
        for (name,) in tables:
            quoted_name = '"' + name.replace('"', '""') + '"'
            counts[name] = int(connection.execute(f"SELECT COUNT(*) FROM {quoted_name}").fetchone()[0])
    return counts


def run_cli(cli: Path, db: Path, evidence: Path, name: str, *arguments: str) -> str:
    return run_command(
        evidence,
        name,
        [str(cli), *arguments, "--db", str(db)],
        ROOT,
        child_environment(db),
    )


def candidate_transaction_ids(output: str) -> list[int]:
    groups = re.findall(r"^候选组 \d+｜.*$", output, flags=re.MULTILINE)
    require(len(groups) == 1, f"应恰有一组重复候选，实际 {len(groups)} 组")
    require(
        "候选组 1｜2026-12-01｜同日咖啡馆｜CNY 12.50" in groups[0],
        "重复候选的日期、商户或金额错误",
    )
    ids = [int(value) for value in re.findall(r"^  交易 #(\d+)｜", output, flags=re.MULTILINE)]
    require(len(ids) == 2 and len(set(ids)) == 2, "重复候选必须准确列出两笔不同原交易")
    require("本命令只读，未修改账本数据" in output, "CLI 未声明只读")
    return ids


def check_cli(cli: Path, db: Path, evidence: Path) -> dict[str, Any]:
    before = snapshot_database(db)
    counts_before = database_counts(db)
    list_before = run_cli(cli, db, evidence, "transactions-before", "transaction", "list")
    summary_before = run_cli(
        cli, db, evidence, "summary-before", "transaction", "summary", "--month", MONTH
    )
    report = run_cli(cli, db, evidence, "duplicate-review", "transaction", "duplicate-review")
    ids = candidate_transaction_ids(report)
    require("购物｜收入 0.00 元｜支出 49.50 元" in summary_before, "月度购物汇总错误")
    require("餐饮｜收入 0.00 元｜支出 25.00 元" in summary_before, "月度餐饮汇总错误")
    require("实际支出 74.50 元" in summary_before, "月度实际支出汇总错误")

    list_after = run_cli(cli, db, evidence, "transactions-after", "transaction", "list")
    summary_after = run_cli(
        cli, db, evidence, "summary-after", "transaction", "summary", "--month", MONTH
    )
    after = snapshot_database(db)
    counts_after = database_counts(db)
    require(list_before == list_after, "重复核对命令改变了 CLI 交易列表")
    require(summary_before == summary_after, "重复核对命令改变了月度摘要")
    require(before == after, "CLI 查询改变了账本 schema 或记录")
    require(counts_before == counts_after, "CLI 查询改变了账本表记录数量")
    write_json(evidence / "cli-database-counts.json", {
        "before": counts_before,
        "after": counts_after,
        "unchanged": counts_before == counts_after,
    })
    (evidence / "cli-database-before.json").write_text(before, encoding="utf-8")
    (evidence / "cli-database-after.json").write_text(after, encoding="utf-8")
    return {
        "candidate_transaction_ids": ids,
        "candidate_count": 1,
        "candidate_record_count": len(ids),
        "cli_database_unchanged": before == after,
        "cli_database_counts": counts_after,
        "transactions_unchanged": True,
        "monthly_summary_unchanged": True,
    }


def start_server(cli: Path, db: Path, evidence: Path, port: int) -> subprocess.Popen[bytes]:
    command = [str(cli), "serve", "--db", str(db), "--host", "127.0.0.1", "--port", str(port)]
    record_command(evidence, "serve", command, ROOT)
    with (evidence / "serve.stdout.txt").open("wb") as stdout, (evidence / "serve.stderr.txt").open("wb") as stderr:
        return subprocess.Popen(command, cwd=ROOT, env=child_environment(db), stdout=stdout, stderr=stderr)


def check_browser(url: str, evidence: Path, expected_ids: list[int]) -> dict[str, Any]:
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        raise RuntimeError("真实浏览器验收需要已安装 Playwright Python 包") from error

    observations: dict[str, Any] = {
        "console_errors": [],
        "page_errors": [],
        "request_failures": [],
        "http_5xx": [],
        "followed_transaction_ids": [],
        "source_transaction_navigation": [],
    }
    with sync_playwright() as playwright:
        configured = os.environ.get("PLAYWRIGHT_EXECUTABLE_PATH", "").strip()
        executables = [resolved_path(configured)] if configured else []
        executables.append(resolved_path(playwright.chromium.executable_path))
        for cache in browser_cache_candidates():
            executables.extend(sorted(cache.glob("chromium-*/chrome-linux*/chrome"), reverse=True))
        executable = next(
            (path for path in executables if path.is_file() and os.access(path, os.X_OK)), None
        )
        require(executable is not None, "未找到已安装的 Chromium")
        observations["browser_executable"] = str(executable)
        browser_environment = os.environ.copy()
        browser_environment["TMPDIR"] = "."
        original_cwd = Path.cwd()
        os.chdir(writable_temp_dir())
        try:
            browser = playwright.chromium.launch(
                executable_path=str(executable), args=["--no-sandbox"], env=browser_environment
            )
        finally:
            os.chdir(original_cwd)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 1100}, locale="zh-CN")
            page.on("console", lambda message: observations["console_errors"].append(message.text) if message.type == "error" else None)
            page.on("pageerror", lambda error: observations["page_errors"].append(str(error)))
            page.on("requestfailed", lambda request: observations["request_failures"].append(f"{request.url} {request.failure}"))
            page.on("response", lambda response: observations["http_5xx"].append(f"{response.status} {response.url}") if response.status >= 500 else None)
            page.goto(url + "/", wait_until="networkidle")
            expect(page.locator("#duplicate-review-link")).to_be_visible()
            page.screenshot(path=str(evidence / "home.png"), full_page=True)
            page.locator("#duplicate-review-link").click()
            expect(page).to_have_url(url + "/duplicate-review")
            expect(page.locator("#duplicate-review-readonly")).to_be_visible()
            expect(page.locator("#duplicate-review-candidates")).to_be_visible()
            expect(page.locator("#duplicate-review-heading")).to_have_text("待核对候选（1 组）")
            candidates = page.locator("article.duplicate-candidate")
            expect(candidates).to_have_count(1)
            candidate = candidates.first
            expect(candidate.locator("h3")).to_have_text("2026-12-01 · 同日咖啡馆")
            expect(candidate.locator(".duplicate-key")).to_contain_text("CNY 12.50")
            records = candidate.locator("article.duplicate-record")
            expect(records).to_have_count(2)
            links = records.locator('a[href^="/transactions/"]')
            observed_ids = [
                int(re.search(r"/transactions/(\d+)$", href).group(1))
                for href in links.evaluate_all("items => items.map(item => item.getAttribute('href'))")
            ]
            require(sorted(observed_ids) == sorted(expected_ids), "网页候选链接与 CLI 原交易编号不一致")
            page.screenshot(path=str(evidence / "duplicate-candidates.png"), full_page=True)
            for transaction_id in observed_ids:
                page.locator(f'a[href="/transactions/{transaction_id}"]').click()
                target_url = url + f"/transactions/{transaction_id}"
                expect(page).to_have_url(target_url)
                expect(page.locator("h1")).to_have_text("交易拆分")
                details = page.locator("dl.details").first
                detail_values = dict(zip(
                    details.locator("dt").all_text_contents(),
                    details.locator("dd").all_text_contents(),
                ))
                expected_details = {
                    "商户/摘要": "同日咖啡馆",
                    "日期": "2026-12-01",
                    "原始分类": "餐饮",
                }
                require(
                    all(detail_values.get(label) == value for label, value in expected_details.items()),
                    f"原交易详情与候选不一致：#{transaction_id}",
                )
                require(
                    detail_values.get("导入来源") in {"transactions.csv", "reimport.csv"},
                    f"原交易导入来源缺失或错误：#{transaction_id}",
                )
                observations["followed_transaction_ids"].append(transaction_id)
                observations["source_transaction_navigation"].append({
                    "transaction_id": transaction_id,
                    "link_href": f"/transactions/{transaction_id}",
                    "destination_url": page.url,
                    "destination_heading": "交易拆分",
                    "verified_details": {label: detail_values[label] for label in expected_details},
                    "import_source": detail_values["导入来源"],
                })
                page.screenshot(path=str(evidence / f"transaction-{transaction_id}.png"), full_page=True)
                page.go_back(wait_until="networkidle")
            observations["checks"] = [
                "首页重复核对入口",
                "单组候选及只读提示",
                "两条原交易链接与 CLI 编号一致",
                "逐条打开原交易详情并核对字段",
            ]
        finally:
            write_json(evidence / "browser-observations.json", observations)
            browser.close()
    for key in ("console_errors", "page_errors", "request_failures", "http_5xx"):
        require(not observations[key], f"浏览器出现 {key}，详见 browser-observations.json")
    require(sorted(observations["followed_transaction_ids"]) == sorted(expected_ids), "未逐笔打开候选原交易")
    return observations


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, help="命令日志、数据库快照和截图目录")
    arguments = parser.parse_args()
    temporary_root = writable_temp_dir()
    evidence = arguments.output_dir or Path(
        tempfile.mkdtemp(prefix="pocket-ledger-duplicate-review-evidence-", dir=temporary_root)
    )
    evidence = evidence.expanduser().resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    print(f"验收证据目录 {evidence}", flush=True)
    default_before = default_ledger_fingerprints()
    with tempfile.TemporaryDirectory(
        prefix="pocket-ledger-duplicate-review-work-", dir=temporary_root
    ) as temporary:
        work = Path(temporary)
        cli = installed_cli(work, evidence)
        db = work / "ledger.sqlite3"
        environment = child_environment(db)
        environment["POCKET_LEDGER_CLI"] = shlex.quote(str(cli))
        run_command(
            evidence,
            "seed",
            [sys.executable, str(SEED), "--db", str(db)],
            ROOT,
            environment,
            timeout=180,
        )
        cli_result = check_cli(cli, db, evidence)
        port = free_port()
        url = f"http://127.0.0.1:{port}"
        process = start_server(cli, db, evidence, port)
        try:
            wait_for_server(process, url)
            database_before = snapshot_database(db)
            (evidence / "database-before.json").write_text(database_before, encoding="utf-8")
            browser = check_browser(url, evidence, cli_result["candidate_transaction_ids"])
        finally:
            stop_server(process)
        database_after = snapshot_database(db)
        (evidence / "database-after.json").write_text(database_after, encoding="utf-8")
        require(database_before == database_after, "浏览器核对改变了账本 schema 或记录")
        require(default_before == default_ledger_fingerprints(), "默认账本文件发生变化")
        write_json(evidence / "summary.json", {
            "passed": True,
            "cli": str(cli),
            **cli_result,
            "database_unchanged_after_browser": True,
            "schema_and_rows_sha256_before": hashlib.sha256(database_before.encode()).hexdigest(),
            "schema_and_rows_sha256_after": hashlib.sha256(database_after.encode()).hexdigest(),
            "default_ledger_files_unchanged": True,
            "browser": browser,
        })
    print("CLI、Chromium 页面与两条原交易详情核对通过；账本保持不变。")
    print(f"日志与截图 {evidence}")


if __name__ == "__main__":
    main()
