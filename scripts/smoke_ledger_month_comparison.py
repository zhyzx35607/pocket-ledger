#!/usr/bin/env python3
"""通过已安装 CLI、HTTP API 和真实浏览器验收月度分类对比。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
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
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pocket_ledger import receipt_attachments


SAMPLE = ROOT / "examples" / "month_comparison" / "transactions.csv"
BASE_MONTH = "2026-01"
COMPARISON_MONTH = "2026-02"
EXPECTED_CURRENCIES = {
    "CNY": {
        "base_total_cents": 108000,
        "total_cents": 115000,
        "categories": ["娱乐", "交通", "日用", "通讯", "书籍", "餐饮"],
        "amounts": {
            "娱乐": (0, 20000),
            "交通": (12000, 25000),
            "日用": (5000, 5000),
            "通讯": (5000, 5000),
            "书籍": (6000, 0),
            "餐饮": (80000, 60000),
        },
    },
    "USD": {
        "base_total_cents": 3500,
        "total_cents": 4000,
        "categories": ["娱乐", "餐饮", "书籍"],
        "amounts": {
            "娱乐": (0, 1000),
            "餐饮": (2000, 3000),
            "书籍": (1500, 0),
        },
    },
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def resolved_path(value: str | os.PathLike[str]) -> Path:
    """Expand a configured path and make relative paths unambiguous."""
    path = Path(value).expanduser()
    return path.resolve() if not path.is_absolute() else path.resolve()


def browser_cache_candidates() -> list[Path]:
    """Return configured and Playwright's default browser cache locations."""
    candidates: list[Path] = []
    configured = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    # Playwright uses `0` as a special value for a package-local installation.
    # It is not a filesystem path, so let the normal fallback locations handle it.
    if configured and configured != "0":
        candidates.append(resolved_path(configured))
    cache_home = os.environ.get("XDG_CACHE_HOME", "").strip()
    if cache_home:
        candidates.append(resolved_path(Path(cache_home) / "ms-playwright"))
    candidates.append(resolved_path(Path.home() / ".cache" / "ms-playwright"))
    unique: list[Path] = []
    for candidate in candidates:
        if candidate not in unique:
            unique.append(candidate)
    return unique


def writable_temp_dir() -> Path:
    """Choose a writable temporary directory for subprocesses and browser data."""
    candidates: list[Path] = []
    configured = os.environ.get("TMPDIR", "").strip()
    if configured:
        candidates.append(resolved_path(configured))
    candidates.append(resolved_path(tempfile.gettempdir()))
    unique: list[Path] = []
    for candidate in candidates:
        if candidate in unique:
            continue
        unique.append(candidate)
    for candidate in unique:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(prefix=".pocket-ledger-smoke-", dir=candidate):
                pass
        except OSError:
            continue
        return candidate
    raise RuntimeError("找不到可写的临时目录")


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def child_environment(db_path: Path | None = None) -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["PYTHONNOUSERSITE"] = "1"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    if db_path is not None:
        environment["POCKET_LEDGER_DB"] = str(db_path)
        isolated_home = db_path.parent / "child-home"
    else:
        environment.pop("POCKET_LEDGER_DB", None)
        isolated_home = Path(environment.get("TMPDIR") or tempfile.gettempdir()) / "pocket-ledger-smoke-child-home"
    environment["HOME"] = str(isolated_home)
    environment["XDG_DATA_HOME"] = str(isolated_home / "data")
    environment["XDG_CONFIG_HOME"] = str(isolated_home / "config")
    environment["XDG_CACHE_HOME"] = str(isolated_home / "cache")
    return environment


def record_command(evidence: Path, name: str, command: list[str], cwd: Path) -> dict[str, Any]:
    metadata = {"argv": command, "cwd": str(cwd), "command": shlex.join(command)}
    (evidence / f"{name}.command.txt").write_text(metadata["command"] + "\n", encoding="utf-8")
    write_json(evidence / f"{name}.command.json", metadata)
    return metadata


def run_command(
    evidence: Path,
    name: str,
    command: list[str],
    cwd: Path,
    environment: dict[str, str],
    timeout: int = 45,
) -> str:
    metadata = record_command(evidence, name, command, cwd)
    try:
        result = subprocess.run(
            command, cwd=cwd, env=environment, capture_output=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        (evidence / f"{name}.stdout.txt").write_bytes(error.stdout or b"")
        (evidence / f"{name}.stderr.txt").write_bytes(error.stderr or b"")
        metadata["timed_out"] = True
        write_json(evidence / f"{name}.command.json", metadata)
        raise
    (evidence / f"{name}.stdout.txt").write_bytes(result.stdout)
    (evidence / f"{name}.stderr.txt").write_bytes(result.stderr)
    metadata["exit_code"] = result.returncode
    write_json(evidence / f"{name}.command.json", metadata)
    require(result.returncode == 0, f"命令失败，详见 {evidence / (name + '.stderr.txt')}")
    return result.stdout.decode("utf-8")


def installed_cli(work: Path, evidence: Path) -> Path:
    configured = os.environ.get("POCKET_LEDGER_CLI")
    discovered = configured or shutil.which("pocket-ledger")
    if discovered:
        executable = Path(shutil.which(discovered) or discovered).expanduser().resolve()
        require(executable.is_file() and os.access(executable, os.X_OK), "POCKET_LEDGER_CLI 须为单个可执行文件路径")
        return executable

    venv = work / "venv"
    run_command(
        evidence, "install-venv",
        [sys.executable, "-m", "venv", "--system-site-packages", str(venv)],
        work, child_environment(), timeout=180,
    )
    source = work / "source"
    source.mkdir()
    shutil.copy2(ROOT / "pyproject.toml", source)
    shutil.copytree(ROOT / "pocket_ledger", source / "pocket_ledger", ignore=shutil.ignore_patterns("__pycache__"))
    run_command(
        evidence, "install-cli",
        [str(venv / "bin" / "python"), "-m", "pip", "install", "--no-deps", "--no-build-isolation", "."],
        source, child_environment(), timeout=180,
    )
    executable = venv / "bin" / "pocket-ledger"
    require(executable.is_file(), "临时环境中未找到已安装 CLI")
    return executable


def run_cli(cli: Path, db: Path, evidence: Path, name: str, *arguments: str) -> str:
    return run_command(
        evidence, name, [str(cli), *arguments, "--db", str(db)],
        db.parent, child_environment(db),
    )


def run_rejected_cli(cli: Path, db: Path, evidence: Path, name: str, *arguments: str) -> str:
    command = [str(cli), *arguments, "--db", str(db)]
    metadata = record_command(evidence, name, command, db.parent)
    result = subprocess.run(
        command, cwd=db.parent, env=child_environment(db), capture_output=True, timeout=45,
    )
    (evidence / f"{name}.stdout.txt").write_bytes(result.stdout)
    (evidence / f"{name}.stderr.txt").write_bytes(result.stderr)
    metadata["exit_code"] = result.returncode
    write_json(evidence / f"{name}.command.json", metadata)
    require(result.returncode != 0, f"命令本应拒绝但成功：{name}")
    return (result.stdout + result.stderr).decode("utf-8")


def record_id(output: str) -> str:
    match = re.search(r"#(\d+)", output)
    require(match is not None, f"CLI 未返回记录编号：{output}")
    return match.group(1)


def seed_ledger(cli: Path, db: Path, evidence: Path) -> None:
    imported = run_cli(
        cli, db, evidence, "seed-import", "import", str(SAMPLE),
        "--amount-direction", "expense_positive", "--map-date", "date",
        "--map-amount", "amount", "--map-description", "description",
        "--map-category", "category", "--yes",
    )
    require("导入完成：新增 10 笔" in imported, "正式 CSV 导入未写入全部 10 笔交易")
    listing = run_cli(cli, db, evidence, "seed-transaction-list", "transaction", "list")
    books_match = re.search(r"(?m)^#(\d+)\s+2026-01-15｜合成一月购书｜", listing)
    require(books_match is not None, "正式 CSV 导入后未找到购书交易")
    books_id = books_match.group(1)
    run_cli(
        cli, db, evidence, "seed-refund", "transaction", "refund", books_id,
        "--amount", "30.00", "--date", "2026-02-05",
        "--description", "合成跨月购书退款", "--yes",
    )
    account_ids = []
    for name, label in (("cash", "合成现金"), ("bank", "合成银行卡")):
        output = run_cli(
            cli, db, evidence, "seed-account-" + name,
            "account", "add", "--name", label, "--opening-balance", "1000",
        )
        account_ids.append(record_id(output))
    run_cli(
        cli, db, evidence, "seed-transfer", "transfer", "add",
        "--from-account", account_ids[0], "--to-account", account_ids[1],
        "--amount", "77.00", "--date", "2026-02-10", "--note", "合成账户调拨",
    )
    for index, (day, description, category, amount) in enumerate((
        ("2026-01-06", "合成一月美元餐饮", "餐饮", "-20.00"),
        ("2026-01-16", "合成一月美元购书", "书籍", "-15.00"),
        ("2026-02-06", "合成二月美元餐饮", "餐饮", "-30.00"),
        ("2026-02-13", "合成二月美元娱乐", "娱乐", "-10.00"),
    ), start=1):
        run_cli(
            cli, db, evidence, f"seed-usd-{index}", "transaction", "add",
            "--date", day, "--description", description,
            "--amount", amount, "--category", category, "--currency", "USD",
        )


def check_duplicate_review(cli: Path, db: Path, evidence: Path) -> None:
    before = snapshot_database(db)
    (evidence / "duplicate-review-database-before.json").write_text(before, encoding="utf-8")
    output = run_cli(cli, db, evidence, "duplicate-review", "transaction", "duplicate-review")
    require("暂无疑似重复交易候选" in output, "示例账本不应有重复交易候选")
    require("本命令只读，未修改账本数据" in output, "重复核对命令未声明只读")
    after = snapshot_database(db)
    (evidence / "duplicate-review-database-after.json").write_text(after, encoding="utf-8")
    require(before == after, "重复核对命令改变了合成账本的 schema 或表记录")


def snapshot_database(db: Path) -> str:
    uri = "file:" + urllib.parse.quote(str(db)) + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        connection.execute("BEGIN")
        schema = connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
        ).fetchall()
        tables = {}
        for kind, name, _, _ in schema:
            if kind == "table":
                quoted_name = '"' + name.replace('"', '""') + '"'
                rows = connection.execute(f"SELECT * FROM {quoted_name}").fetchall()
                tables[name] = sorted(rows, key=lambda row: json.dumps(row, ensure_ascii=False, default=str))
    return json.dumps({"schema": schema, "tables": tables}, ensure_ascii=False, sort_keys=True, indent=2, default=str) + "\n"


def default_ledger_fingerprints() -> dict[str, str | None]:
    selected = os.environ.get("POCKET_LEDGER_DB")
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    db = Path(selected).expanduser() if selected else data_home / "pocket-ledger" / "ledger.sqlite3"
    fingerprints = {}
    for suffix in ("", "-wal", "-shm", "-journal"):
        path = Path(str(db) + suffix)
        fingerprints[suffix] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    return fingerprints


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def start_server(cli: Path, db: Path, evidence: Path, port: int) -> subprocess.Popen[bytes]:
    command = [str(cli), "serve", "--db", str(db), "--host", "127.0.0.1", "--port", str(port)]
    record_command(evidence, "serve", command, db.parent)
    with (evidence / "serve.stdout.txt").open("wb") as stdout, (evidence / "serve.stderr.txt").open("wb") as stderr:
        return subprocess.Popen(command, cwd=db.parent, env=child_environment(db), stdout=stdout, stderr=stderr)


def wait_for_server(process: subprocess.Popen[bytes], url: str) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        require(process.poll() is None, "网页服务提前退出，请查看 serve.stderr.txt")
        try:
            with urllib.request.urlopen(url + "/", timeout=1) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError):
            time.sleep(0.1)
    raise AssertionError("网页服务启动超时")


def stop_server(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def check_cli(cli: Path, db: Path, evidence: Path) -> str:
    output = run_cli(
        cli, db, evidence, "compare-months", "transaction", "compare-months",
        "--months", BASE_MONTH, COMPARISON_MONTH,
    )
    expected_rows = [
        "总计 | 1,080.00 元 | 1,150.00 元 | 增加 70.00 元 | 上升 6.5%",
        "娱乐 | 0.00 元 | 200.00 元 | 增加 200.00 元 | 新增支出",
        "交通 | 120.00 元 | 250.00 元 | 增加 130.00 元 | 上升 108.3%",
        "日用 | 50.00 元 | 50.00 元 | 无变化 | 无变化",
        "通讯 | 50.00 元 | 50.00 元 | 无变化 | 无变化",
        "书籍 | 60.00 元 | 0.00 元 | 减少 60.00 元 | 下降 100.0%",
        "餐饮 | 800.00 元 | 600.00 元 | 减少 200.00 元 | 下降 25.0%",
    ]
    positions = []
    for row in expected_rows:
        require(row in output, f"CLI 分类金额错误，缺少 {row!r}")
        positions.append(output.index(row))
    require(positions == sorted(positions), "CLI 分类未按差额降序和分类名排序")
    require("收入和账户转账排除" in output, "CLI 缺少转账排除口径")
    require("inf" not in output.lower() and "nan" not in output.lower(), "CLI 零基期出现无效百分比")
    details = run_cli(
        cli, db, evidence, "compare-books", "transaction", "compare-months",
        "--months", BASE_MONTH, COMPARISON_MONTH, "--category", "书籍",
    )
    for text in ("合成一月购书", "原支出 90.00 元｜退款抵扣 30.00 元｜分类净贡献 60.00 元", "2026-02-05｜合成跨月购书退款｜30.00 元", "无分类交易"):
        require(text in details, f"CLI 购书退款明细缺少 {text!r}")

    cases = (
        ("compare-same-month", BASE_MONTH, BASE_MONTH, "总计 | 1,080.00 元 | 1,080.00 元 | 无变化 | 无变化"),
        ("compare-empty", "2000-01", "2000-02", "总计 | 0.00 | 0.00 | 无变化 | 无变化"),
        ("compare-new-spend", "2000-01", COMPARISON_MONTH, "总计 | 0.00 元 | 1,150.00 元 | 增加 1,150.00 元 | 新增支出"),
        ("compare-removed-spend", COMPARISON_MONTH, "2000-01", "总计 | 1,150.00 元 | 0.00 元 | 减少 1,150.00 元 | 下降 100.0%"),
    )
    for name, base, month, expected in cases:
        case = run_cli(cli, db, evidence, name, "transaction", "compare-months", "--months", base, month)
        require(expected in case, f"CLI 边界场景错误：{name}")
    default = run_cli(cli, db, evidence, "compare-default", "transaction", "compare-months")
    today = date.today()
    previous_month = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    require(f"{previous_month} → {today:%Y-%m}" in default, "CLI 默认月份错误")
    require(f"数据读取截至 {today.isoformat()}" in default, "CLI 当前月缺少截至日期")
    transfers = run_cli(cli, db, evidence, "transfer-list", "transfer", "list", "--month", COMPARISON_MONTH)
    require("77.00 元｜合成账户调拨" in transfers, "转账 fixture 未建立")
    return output


def get_json(url: str, evidence: Path, name: str, endpoint: str, **parameters: str) -> dict[str, Any]:
    request_url = url + endpoint + "?" + urllib.parse.urlencode(parameters)
    (evidence / f"{name}.url.txt").write_text(request_url + "\n", encoding="utf-8")
    with urllib.request.urlopen(request_url, timeout=10) as response:
        require(response.status == 200, f"API 返回 HTTP {response.status}")
        body = response.read()
    (evidence / f"{name}.json").write_bytes(body)
    return json.loads(body.decode("utf-8"))


def check_api(url: str, evidence: Path) -> dict[str, Any]:
    endpoint = "/api/month-category-comparison"
    comparison = get_json(url, evidence, "api-comparison", endpoint, base_month=BASE_MONTH, month=COMPARISON_MONTH)
    require((comparison["base_total_cents"], comparison["total_cents"], comparison["delta_cents"]) == (108000, 115000, 7000), "API 两月总额错误")
    require(comparison["currency"] == "CNY", "API 示例币种应为 CNY")
    require([item["category"] for item in comparison["categories"]] == EXPECTED_CATEGORIES, "API 分类排序错误")
    for item in comparison["categories"]:
        base, current = EXPECTED_AMOUNTS[item["category"]]
        require((item["base_cents"], item["current_cents"], item["delta_cents"]) == (base, current, current - base), f"API 分类金额错误：{item['category']}")
    require(comparison["categories"][0]["change_percent"] is None, "零基期变化率应为空")

    details = get_json(url, evidence, "api-books", endpoint + "/transactions", base_month=BASE_MONTH, month=COMPARISON_MONTH, category="书籍")
    require(len(details["base_transactions"]) == 1 and details["comparison_transactions"] == [], "API 书籍明细月份归属错误")
    book = details["base_transactions"][0]
    require((book["gross_expense_cents"], book["refund_cents"], book["amount_cents"]) == (9000, 3000, 6000), "API 书籍退款抵扣错误")
    require(len(book["refunds"]) == 1, "API 书籍退款重复或缺失")
    refund = book["refunds"][0]
    require((refund["date"], refund["description"], refund["amount_cents"]) == ("2026-02-05", "合成跨月购书退款", 3000), "API 缺少实际退款到账日期")

    cases = (
        ("api-empty", "2000-01", "2000-02", 0, 0),
        ("api-same-month", BASE_MONTH, BASE_MONTH, 108000, 108000),
        ("api-new-spend", "2000-01", COMPARISON_MONTH, 0, 115000),
        ("api-removed-spend", COMPARISON_MONTH, "2000-01", 115000, 0),
    )
    for name, base_month, month, base_total, total in cases:
        result = get_json(url, evidence, name, endpoint, base_month=base_month, month=month)
        require((result["base_total_cents"], result["total_cents"], result["delta_cents"]) == (base_total, total, total - base_total), f"API 边界场景错误：{name}")
        if name == "api-empty":
            require(result["categories"] == [] and result["currency"] is None, "空月份 API 应无分类、无币种")
        if name == "api-same-month":
            require(all(item["delta_cents"] == 0 for item in result["categories"]), "同月比较的分类差额应为零")
    return details


def money(cents: int) -> str:
    return f"{cents // 100:,}.{cents % 100:02d}"


def check_browser(url: str, evidence: Path, details: dict[str, Any]) -> dict[str, Any]:
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        raise RuntimeError("真实浏览器验收需要已安装 Playwright Python 包（browser-smoke extra）") from error

    browser_errors: list[str] = []
    observations: dict[str, Any] = {}
    caches = browser_cache_candidates()
    with sync_playwright() as playwright:
        configured_executable = os.environ.get("PLAYWRIGHT_EXECUTABLE_PATH", "").strip()
        executable_candidates: list[Path] = []
        if configured_executable:
            executable_candidates.append(resolved_path(configured_executable))
        executable_candidates.append(resolved_path(playwright.chromium.executable_path))
        for cache in caches:
            if cache.is_dir():
                executable_candidates.extend(sorted(cache.glob("chromium-*/chrome-linux*/chrome"), reverse=True))
        executable = next(
            (candidate for candidate in executable_candidates if candidate.is_file() and os.access(candidate, os.X_OK)),
            None,
        )
        require(executable is not None, f"找不到可复用的 Chromium，可检查缓存路径 {caches}")
        observations["browser_executable"] = str(executable)
        observations["browser_cache_candidates"] = [str(cache) for cache in caches]
        browser_environment = os.environ.copy()
        # Chromium's Linux singleton socket has a short path limit. Keep its
        # temporary files inside the configured root while using a short path.
        browser_temp = writable_temp_dir()
        browser_environment["TMPDIR"] = "."
        original_cwd = Path.cwd()
        os.chdir(browser_temp)
        try:
            browser = playwright.chromium.launch(
                executable_path=str(executable), args=["--no-sandbox"], env=browser_environment,
            )
        finally:
            os.chdir(original_cwd)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 1100}, locale="zh-CN")
            page.on("console", lambda message: browser_errors.append(message.text) if message.type == "error" else None)
            page.on("pageerror", lambda error: browser_errors.append(str(error)))
            page.on("requestfailed", lambda request: browser_errors.append(f"{request.url}: {request.failure}"))
            page.on("response", lambda response: browser_errors.append(f"HTTP {response.status}: {response.url}") if response.status >= 500 else None)

            def select_months(base: str, month: str) -> None:
                page.locator("#baseMonth").fill(base)
                page.locator("#comparisonMonth").fill(month)
                page.locator("#compareButton").click()
                expect(page.locator("#comparisonResults")).to_have_attribute("aria-busy", "false")
                expect(page.locator("#baseTotalLabel")).to_have_text(base + " 分类净支出")
                expect(page.locator("#comparisonTotalLabel")).to_have_text(month + " 分类净支出")

            page.goto(url + "/", wait_until="networkidle")
            page.locator("#month-category-comparison-link").click()
            expect(page.locator("#baseMonth")).to_be_visible()
            select_months("2000-01", "2000-02")
            expect(page.locator("#baseTotal")).to_have_text("0.00")
            expect(page.locator("#comparisonTotal")).to_have_text("0.00")
            expect(page.locator("#totalDelta")).to_have_text("0.00")
            expect(page.locator("#comparisonResults")).to_contain_text("这两个月暂无分类消费")
            page.screenshot(path=str(evidence / "empty-months.png"), full_page=True)

            select_months(BASE_MONTH, COMPARISON_MONTH)
            expect(page.locator("#baseTotal")).to_have_text("¥1,080.00")
            expect(page.locator("#comparisonTotal")).to_have_text("¥1,150.00")
            expect(page.locator("#totalDelta")).to_have_text("+¥70.00")
            expect(page.locator("#totalChange")).to_have_text("较基准月增加 6.5%")
            expect(page.locator("#increaseSummary")).to_contain_text("娱乐 +¥200.00、交通 +¥130.00")
            rows = page.locator("#comparisonResults [data-category]")
            expect(rows).to_have_count(len(EXPECTED_CATEGORIES))
            categories = rows.evaluate_all("rows => rows.map(row => row.dataset.category)")
            require(categories == EXPECTED_CATEGORIES, "网页分类排序与 CLI/API 不一致")
            for category, (base, current) in EXPECTED_AMOUNTS.items():
                cells = page.locator(f'[data-category="{category}"]').locator("td")
                expect(cells.nth(1)).to_have_text(money(base))
                expect(cells.nth(2)).to_have_text(money(current))
            expect(page.locator('[data-category="娱乐"] td').nth(4)).to_have_text("—")
            observations["totals"] = [page.locator(selector).inner_text() for selector in ("#baseTotal", "#comparisonTotal", "#totalDelta", "#totalChange")]
            observations["category_rows"] = rows.evaluate_all("rows => rows.map(row => Array.from(row.cells, cell => cell.textContent))")
            page.screenshot(path=str(evidence / "comparison.png"), full_page=True)

            page.locator('[data-category="餐饮"]').click()
            container = page.locator("#categoryTransactions")
            expect(container).to_contain_text("合成一月餐饮")
            expect(container).to_contain_text("合成二月餐饮")
            page.locator('[data-category="书籍"]').click()
            expect(container).to_contain_text("合成一月购书")
            expect(container).to_contain_text("合成跨月购书退款")
            sections = container.locator(".month-transactions")
            expect(sections).to_have_count(2)
            book = details["base_transactions"][0]
            original = sections.nth(0).locator("tbody tr:not(.refund-row)")
            expect(original).to_have_count(1)
            expect(original.locator("td").nth(1)).to_have_text("2026-01-15")
            expect(original.locator("td").nth(3)).to_have_text("90.00")
            expect(original.locator("td").nth(4)).to_have_text("30.00")
            expect(original.locator("td").nth(5)).to_have_text("60.00")
            expect(original.locator("a")).to_have_attribute("href", f"/transactions/{book['id']}")
            refund = sections.nth(0).locator("tr.refund-row")
            expect(refund).to_have_count(1)
            expect(refund.locator("td").nth(1)).to_have_text("2026-02-05")
            expect(refund.locator("td").nth(4)).to_have_text("30.00")
            expect(refund).to_contain_text(f"到账退款（关联原消费 #{book['id']}）")
            expect(sections.nth(1)).to_contain_text("该月此分类暂无交易")
            observations["books_detail"] = container.inner_text()
            page.screenshot(path=str(evidence / "books-refund-detail.png"), full_page=True)

            select_months(BASE_MONTH, BASE_MONTH)
            expect(page.locator("#totalDelta")).to_have_text("¥0.00")
            expect(page.locator("#totalChange")).to_have_text("与基准月持平")
            for delta in page.locator("#comparisonResults [data-category] td:nth-child(4)").all():
                expect(delta).to_have_text("¥0.00")

            select_months("2000-01", COMPARISON_MONTH)
            expect(page.locator("#baseTotal")).to_have_text("¥0.00")
            expect(page.locator("#comparisonTotal")).to_have_text("¥1,150.00")
            expect(page.locator("#totalChange")).to_have_text("较基准月新增支出")
            page.screenshot(path=str(evidence / "new-spend.png"), full_page=True)

            today = date.today().isoformat()
            select_months("2000-01", today[:7])
            expect(page.locator("#periodStatus")).to_contain_text(f"截至 {today}")
            expect(page.locator("#periodStatus")).to_contain_text("自然月尚未结束")
            observations["current_month_status"] = page.locator("#periodStatus").inner_text()
            observations["checks"] = ["首页入口", "切换月份", "空月份", "总额与变化率", "分类金额与排序", "零基期", "分类明细", "跨月到账退款", "同月比较", "单月有消费", "当前月截至日期"]
        finally:
            observations["errors"] = browser_errors
            write_json(evidence / "browser-observations.json", observations)
            browser.close()
    require(not browser_errors, "浏览器出现错误，详见 browser-observations.json")
    return observations


def main() -> None:
    parser = argparse.ArgumentParser(description="默认运行真实 CLI、API 和浏览器的月度分类对比冒烟验收")
    parser.add_argument("--output-dir", type=Path, help="命令日志、API JSON 和截图目录")
    parser.add_argument("--browser", action="store_true", help="兼容参数，默认已运行真实浏览器")
    arguments = parser.parse_args()
    temporary_root = writable_temp_dir()
    evidence = arguments.output_dir or Path(tempfile.mkdtemp(prefix="pocket-ledger-month-comparison-evidence-", dir=temporary_root))
    evidence = evidence.expanduser().resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    print(f"验收证据目录：{evidence}", flush=True)
    default_before = default_ledger_fingerprints()
    with tempfile.TemporaryDirectory(prefix="pocket-ledger-month-comparison-work-", dir=temporary_root) as temporary:
        work = Path(temporary).resolve()
        cli = installed_cli(work, evidence)
        mixed_currency_error = check_mixed_currency_rejection(cli, work, evidence)
        db = work / "ledger.sqlite3"
        seed_ledger(cli, db, evidence)
        # The web transaction list initializes this optional table lazily. Create
        # it during fixture setup so the before/after snapshot only covers
        # mutations performed by the comparison flow itself.
        receipt_attachments.attachment_counts(db)
        port = free_port()
        url = f"http://127.0.0.1:{port}"
        process = start_server(cli, db, evidence, port)
        try:
            wait_for_server(process, url)
            # The dashboard calls receipt_attachments.attachment_counts(), which
            # initializes its optional table and index lazily. Prewarm it before
            # taking the baseline so the snapshot compares the complete schema.
            get_json(url, evidence, "prewarm-dashboard", "/api/dashboard", month=BASE_MONTH)
            before = snapshot_database(db)
            (evidence / "database-before.json").write_text(before, encoding="utf-8")
            check_duplicate_review(cli, db, evidence)
            output = check_cli(cli, db, evidence)
            details = check_api(url, evidence)
            browser = check_browser(url, evidence, details)
        finally:
            stop_server(process)
        after = snapshot_database(db)
        (evidence / "database-after.json").write_text(after, encoding="utf-8")
        require(before == after, "比较操作改变了合成账本的 schema 或表记录")
        require(default_before == default_ledger_fingerprints(), "默认账本文件发生变化")
        digest = hashlib.sha256(before.encode("utf-8")).hexdigest()
        write_json(evidence / "summary.json", {
            "passed": True,
            "cli": str(cli),
            "base_month": BASE_MONTH,
            "comparison_month": COMPARISON_MONTH,
            "base_total_cents": 108000,
            "total_cents": 115000,
            "delta_cents": 7000,
            "database_unchanged": True,
            "duplicate_review_read_only": True,
            "mixed_currency_rejected": True,
            "mixed_currency_error": mixed_currency_error.strip(),
            "schema_and_rows_sha256_before": digest,
            "schema_and_rows_sha256_after": hashlib.sha256(after.encode("utf-8")).hexdigest(),
            "default_ledger_files_unchanged": True,
            "browser_executable": browser["browser_executable"],
            "browser_checks": browser["checks"],
        })
        print(output, end="")
    print("通过：真实 CLI、API、浏览器、正式 CSV 导入、多币种拒绝与只读核对；比较未改变账本。")
    print(f"日志与截图：{evidence}")


if __name__ == "__main__":
    main()
