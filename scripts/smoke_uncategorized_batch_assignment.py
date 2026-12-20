#!/usr/bin/env python3
"""用隔离安装的正式 CLI 和真实浏览器验证未分类交易批量归类。"""

from __future__ import annotations

import argparse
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
import traceback
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
KEYWORD = "星河咖啡"
FROM_DATE = "2025-03-10"
TO_DATE = "2025-03-20"
MONTH = "2025-03"
TARGET = "餐饮"
UNCATEGORIZED = "未分类"
FILTERS = {"keyword": KEYWORD, "from_date": FROM_DATE, "to_date": TO_DATE}
FIXTURES = (
    ("2025-03-10", "星河咖啡 早餐", -1234, "CNY", UNCATEGORIZED, True),
    ("2025-03-11", "周末星河咖啡外带", -1, "CNY", UNCATEGORIZED, True),
    ("2025-03-12", "星河咖啡 退款补款", 205, "CNY", UNCATEGORIZED, True),
    ("2025-03-14", "星河咖啡 海外门店", -10, "USD", UNCATEGORIZED, True),
    ("2025-03-15", "星河咖啡 旅行补给", -20, "USD", UNCATEGORIZED, True),
    ("2025-03-20", "星河咖啡 欧洲出差", -100101, "EUR", UNCATEGORIZED, True),
    ("2025-03-13", "星河咖 啡 相似摘要不匹配", -456, "CNY", UNCATEGORIZED, False),
    ("2025-03-14", "星河咖非 近似汉字不匹配", -789, "CNY", UNCATEGORIZED, False),
    ("2025-03-16", "星河咖啡 已归类", -888, "CNY", "差旅", False),
    ("2025-03-09", "星河咖啡 范围之前", -1111, "CNY", UNCATEGORIZED, False),
    ("2025-03-21", "星河咖啡 范围之后", -2222, "CNY", UNCATEGORIZED, False),
    ("2025-02-28", "星河咖啡 上月", -3333, "CNY", UNCATEGORIZED, False),
    ("2025-03-18", "纸笔采购与会计", -321, "CNY", "办公", False),
    ("2025-03-05", "分类锚点 餐饮", -987, "CNY", TARGET, False),
    ("2025-03-16", "普通地铁", -102, "CNY", UNCATEGORIZED, False),
)
ADDED_FIXTURE = (
    "2025-03-19", "星河咖啡 预览后新增", -7, "CNY", UNCATEGORIZED, True,
)


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )


class Evidence:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.results: dict[str, Any] = {
            "status": "running", "checks": [], "comparisons": [],
            "browser_errors": [], "synthetic_data_only": True,
        }

    def check(self, condition: bool, name: str, details: Any = None) -> None:
        self.results["checks"].append({
            "name": name, "passed": bool(condition), "details": details,
        })
        if not condition:
            raise AssertionError(f"{name}：{details}" if details is not None else name)

    def snapshot(self, name: str, db_path: Path) -> dict[str, Any]:
        uri = "file:" + urllib.parse.quote(str(db_path)) + "?mode=ro"
        snapshot: dict[str, Any] = {}
        with sqlite3.connect(uri, uri=True) as connection:
            connection.row_factory = sqlite3.Row
            tables = connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            for table in tables:
                quoted = '"' + table["name"].replace('"', '""') + '"'
                rows = [dict(row) for row in connection.execute(f"SELECT * FROM {quoted}")]
                snapshot[table["name"]] = sorted(
                    rows, key=lambda row: json.dumps(row, sort_keys=True, default=str),
                )
        _write_json(self.directory / f"{name}-database.json", snapshot)
        _write_json(self.directory / f"{name}-transactions.json", snapshot["transactions"])
        return snapshot

    def compare(
        self,
        name: str,
        before: dict[str, Any],
        after: dict[str, Any],
        changed_ids: list[int] | None = None,
    ) -> None:
        expected = json.loads(json.dumps(before))
        allowed = set(changed_ids or [])
        for transaction in expected["transactions"]:
            if transaction["id"] in allowed:
                transaction["category"] = TARGET
        before_rows = {row["id"]: row for row in before["transactions"]}
        after_rows = {row["id"]: row for row in after["transactions"]}
        changed = {
            str(transaction_id): {
                field: {"before": before_rows[transaction_id][field], "after": value}
                for field, value in after_rows[transaction_id].items()
                if before_rows[transaction_id].get(field) != value
            }
            for transaction_id in before_rows.keys() & after_rows.keys()
            if before_rows[transaction_id] != after_rows[transaction_id]
        }
        comparison = {
            "name": name, "passed": expected == after,
            "allowed_category_change_ids": sorted(allowed), "changed_rows": changed,
            "inserted_ids": sorted(after_rows.keys() - before_rows.keys()),
            "deleted_ids": sorted(before_rows.keys() - after_rows.keys()),
            "row_count_before": len(before_rows), "row_count_after": len(after_rows),
            "currency_totals_before_cents": _totals(list(before_rows.values())),
            "currency_totals_after_cents": _totals(list(after_rows.values())),
            "other_changed_tables": [
                table for table in before.keys() | after.keys()
                if table != "transactions" and before.get(table) != after.get(table)
            ],
        }
        self.results["comparisons"].append(comparison)
        _write_json(self.directory / "comparisons.json", self.results["comparisons"])
        self.check(expected == after, name, comparison)


def _money(cents: int, *, grouped: bool = False) -> str:
    sign = "-" if cents < 0 else ""
    whole, fraction = divmod(abs(cents), 100)
    integer = f"{whole:,}" if grouped else str(whole)
    return f"{sign}{integer}.{fraction:02d}"


def _totals(rows: list[dict[str, Any]]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for row in rows:
        currency = row["currency"]
        totals[currency] = totals.get(currency, 0) + row["amount_cents"]
    return dict(sorted(totals.items()))


def _matches(fixtures: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        (row for row in fixtures if row["matches"]),
        key=lambda row: (row["date"], row["id"]), reverse=True,
    )


def _child_environment() -> dict[str, str]:
    environment = os.environ.copy()
    for variable in ("PYTHONPATH", "PYTHONHOME", "PYTHONPYCACHEPREFIX"):
        environment.pop(variable, None)
    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    environment.update({
        "TMPDIR": str(temporary_root), "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PIP_CACHE_DIR": str(temporary_root / "cache" / "pip"),
        "XDG_CACHE_HOME": str(temporary_root / "cache"),
    })
    return environment


def _installed_cli(work: Path, evidence: Evidence) -> Path:
    configured = os.environ.get("POCKET_LEDGER_CLI")
    if configured:
        cli = Path(shutil.which(configured) or configured).expanduser().resolve()
        evidence.check(
            cli.is_file() and os.access(cli, os.X_OK),
            "configured installed CLI is executable", str(cli),
        )
        return cli
    source = work / "source"
    source.mkdir()
    shutil.copy2(ROOT / "pyproject.toml", source / "pyproject.toml")
    shutil.copytree(
        ROOT / "pocket_ledger", source / "pocket_ledger",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    venv = work / "venv"
    commands = (
        [sys.executable, "-m", "venv", str(venv)],
        [str(venv / "bin" / "python"), "-m", "pip", "install", "--no-deps", str(source)],
    )
    with (evidence.directory / "installation.log").open("w", encoding="utf-8") as log:
        for command in commands:
            log.write("$ " + shlex.join(command) + "\n")
            log.flush()
            subprocess.run(
                command, cwd=work, env=_child_environment(), stdout=log,
                stderr=subprocess.STDOUT, check=True, timeout=180,
            )
    cli = venv / "bin" / "pocket-ledger"
    evidence.check(cli.is_file(), "official package installed in isolated venv", str(cli))
    return cli


def _run_cli(
    cli: Path, db_path: Path, evidence: Evidence, *arguments: str,
    success: bool = True,
) -> subprocess.CompletedProcess[str]:
    command = [str(cli), *arguments, "--db", str(db_path)]
    result = subprocess.run(
        command, cwd=db_path.parent, env=_child_environment(), capture_output=True,
        text=True, timeout=45,
    )
    with (evidence.directory / "cli.log").open("a", encoding="utf-8") as log:
        log.write(
            f"$ {shlex.join(command)}\nexit={result.returncode}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}\n"
        )
    evidence.check(
        (result.returncode == 0) if success else (result.returncode != 0),
        "CLI expected exit status", {
            "arguments": list(arguments), "exit_code": result.returncode,
            "stdout": result.stdout, "stderr": result.stderr,
        },
    )
    return result


def _add_fixture(
    cli: Path, db_path: Path, evidence: Evidence, fixture: tuple[Any, ...],
) -> dict[str, Any]:
    day, description, amount_cents, currency, category, matches = fixture
    result = _run_cli(
        cli, db_path, evidence, "transaction", "add", "--date", day,
        "--description", description, "--amount", _money(amount_cents),
        "--currency", currency, "--category", category,
    )
    match = re.search(r"已记录真实交易 #(\d+)", result.stdout)
    evidence.check(match is not None, "official CLI returned transaction ID", result.stdout)
    return {
        "id": int(match.group(1)), "date": day, "description": description,
        "amount_cents": amount_cents, "currency": currency,
        "category": category, "matches": matches,
    }


def _batch_arguments() -> list[str]:
    return [
        "transaction", "categorize-batch", "--keyword", KEYWORD,
        "--from-date", FROM_DATE, "--to-date", TO_DATE,
    ]


def _cli_preview(
    cli: Path, db_path: Path, evidence: Evidence,
    expected: list[dict[str, Any]], name: str,
) -> str:
    before = evidence.snapshot(name + "-before", db_path)
    output = _run_cli(cli, db_path, evidence, *_batch_arguments()).stdout
    (evidence.directory / f"{name}.txt").write_text(output, encoding="utf-8")
    actual_ids = [int(value) for value in re.findall(r"^#(\d+)｜", output, re.MULTILINE)]
    evidence.check(
        actual_ids == [row["id"] for row in expected],
        name + " exact ordered matching IDs", actual_ids,
    )
    for row in expected:
        expected_line = (
            f"#{row['id']}｜{row['date']}｜{row['description']}｜"
            f"{row['currency']} {_money(row['amount_cents'], grouped=True)}｜"
            f"当前分类：{UNCATEGORIZED}"
        )
        evidence.check(expected_line in output, name + " exact row and cents", expected_line)
    expected_totals = {
        currency: f"{currency} {_money(cents, grouped=True)}"
        for currency, cents in _totals(expected).items()
    }
    actual_totals = dict(re.findall(r"^合计（([^）]+)）：(.+)$", output, re.MULTILINE))
    evidence.check(actual_totals == expected_totals, name + " separate currency totals", actual_totals)
    for text in (
        f"匹配交易：{len(expected)} 笔", f"日期范围：{FROM_DATE} 至 {TO_DATE}",
        "此预览为只读；确认时请指定 --category、--confirm 和此预览令牌。",
    ):
        evidence.check(text in output, name + " preview explanation", text)
    if not expected:
        evidence.check("暂无符合条件的未分类交易" in output, name + " empty state")
    token = re.search(r"^预览令牌：(.+)$", output, re.MULTILINE)
    evidence.check(token is not None, name + " returned preview token")
    after = evidence.snapshot(name + "-after", db_path)
    evidence.compare(name + " is read-only", before, after)
    return token.group(1)


def _check_cli(cli: Path, db_path: Path, evidence: Evidence) -> None:
    fixtures = [_add_fixture(cli, db_path, evidence, row) for row in FIXTURES]
    _write_json(evidence.directory / "cli-fixtures.json", fixtures)
    token = _cli_preview(cli, db_path, evidence, _matches(fixtures), "cli-initial-preview")
    fixtures.append(_add_fixture(cli, db_path, evidence, ADDED_FIXTURE))
    before_stale = evidence.snapshot("cli-before-stale-confirm", db_path)
    stale = _run_cli(
        cli, db_path, evidence, *_batch_arguments(), "--category", TARGET,
        "--confirm", "--preview-token", token, success=False,
    )
    evidence.check(
        "批量归类预览已失效，账本未修改" in stale.stdout + stale.stderr,
        "CLI stale preview rejected with actionable explanation",
    )
    evidence.compare(
        "CLI stale confirmation does not mutate any table", before_stale,
        evidence.snapshot("cli-after-stale-confirm", db_path),
    )
    expected = _matches(fixtures)
    token = _cli_preview(cli, db_path, evidence, expected, "cli-fresh-preview")
    before_confirm = evidence.snapshot("cli-before-confirm", db_path)
    confirmed = _run_cli(
        cli, db_path, evidence, *_batch_arguments(), "--category", TARGET,
        "--confirm", "--preview-token", token,
    )
    evidence.check(
        f"已将 {len(expected)} 笔未分类交易归入“{TARGET}”" in confirmed.stdout,
        "CLI confirms exact expected update count", confirmed.stdout,
    )
    after_confirm = evidence.snapshot("cli-after-confirm", db_path)
    evidence.compare(
        "CLI confirmation changes only expected categories", before_confirm,
        after_confirm, [row["id"] for row in expected],
    )
    empty_token = _cli_preview(cli, db_path, evidence, [], "cli-zero-preview")
    empty_confirm = _run_cli(
        cli, db_path, evidence, *_batch_arguments(), "--category", TARGET,
        "--confirm", "--preview-token", empty_token,
    )
    evidence.check("已将 0 笔" in empty_confirm.stdout, "CLI zero-match confirmation updates zero")
    evidence.compare(
        "CLI zero-match confirmation is read-only", after_confirm,
        evidence.snapshot("cli-after-zero-confirm", db_path),
    )


def _port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return int(connection.getsockname()[1])


def _start_server(
    cli: Path, db_path: Path, port: int, evidence: Evidence,
) -> subprocess.Popen[bytes]:
    with (evidence.directory / "server.log").open("wb") as log:
        return subprocess.Popen(
            [str(cli), "serve", "--db", str(db_path), "--host", "127.0.0.1", "--port", str(port)],
            cwd=db_path.parent, env=_child_environment(), stdout=log, stderr=subprocess.STDOUT,
        )


def _wait_for_server(process: subprocess.Popen[bytes], url: str) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("安装后的 serve 提前退出；请查看 server.log")
        try:
            with urllib.request.urlopen(url + "/", timeout=1) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError):
            time.sleep(0.1)
    raise RuntimeError("安装后的 serve 未能在 20 秒内启动；请查看 server.log")


def _stop_server(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def _check_preview_data(
    data: dict[str, Any], expected: list[dict[str, Any]], evidence: Evidence, name: str,
) -> None:
    rows = data.get("transactions", [])
    evidence.check(
        data.get("count") == len(expected)
        and [row["id"] for row in rows] == [row["id"] for row in expected],
        name + " exact matching IDs and count", data,
    )
    for actual, fixture in zip(rows, expected):
        evidence.check(
            all(actual[field] == fixture[field] for field in (
                "id", "date", "description", "amount_cents", "currency", "category",
            )) and Decimal(str(actual["amount"])) * 100 == fixture["amount_cents"],
            name + " exact transaction fields and cents", actual,
        )
    totals = _totals(expected)
    reported_totals = data.get("totals_by_currency", {})
    try:
        totals_match = set(reported_totals) == set(totals) and all(
            Decimal(str(reported_totals[currency])) * 100 == cents
            for currency, cents in totals.items()
        )
    except (TypeError, ValueError):
        totals_match = False
    evidence.check(
        data.get("totals_by_currency_cents") == totals
        and totals_match,
        name + " exact per-currency totals without mixing", data,
    )
    evidence.check(isinstance(data.get("token"), str) and bool(data["token"]), name + " token exists")
    evidence.check(
        TARGET in data.get("categories", []) and UNCATEGORIZED not in data["categories"],
        name + " existing target categories available", data.get("categories"),
    )


def _browser_preview(
    page: Any, expected: list[dict[str, Any]], evidence: Evidence, name: str,
) -> dict[str, Any]:
    from playwright.sync_api import expect

    form = page.locator("#uncategorizedPreviewForm")
    for field, value in FILTERS.items():
        form.locator(f'[name="{field}"]').fill(value)
    with page.expect_response(
        lambda response: response.url.endswith("/api/uncategorized-category/preview")
        and response.request.method == "POST"
    ) as pending:
        form.get_by_role("button", name="预览交易", exact=True).click()
    response = pending.value
    evidence.check(response.status == 200, name + " preview HTTP status", response.status)
    data = response.json()
    _write_json(evidence.directory / f"{name}-response.json", data)
    _check_preview_data(data, expected, evidence, name)
    expect(page.locator("#uncategorizedPreview")).to_be_visible()
    summary = f"匹配 {len(expected)} 笔未分类交易"
    if expected:
        summary += "；合计 " + "、".join(
            f"{currency} {_money(cents, grouped=True)}"
            for currency, cents in _totals(expected).items()
        )
    expect(page.locator("#uncategorizedSummary")).to_have_text(summary)
    rendered = page.locator("#uncategorizedRows tr")
    expect(rendered).to_have_count(len(expected) or 1)
    for index, fixture in enumerate(expected):
        cells = rendered.nth(index).locator("td")
        expect(cells.nth(0)).to_have_text(fixture["date"])
        expect(cells.nth(1)).to_have_text(fixture["description"])
        amount, currency = cells.nth(2).inner_text().rsplit(" ", 1)
        evidence.check(
            currency == fixture["currency"] and Decimal(amount) * 100 == fixture["amount_cents"],
            name + " rendered exact cents and currency", cells.nth(2).inner_text(),
        )
    if not expected:
        expect(rendered).to_have_text("没有匹配的未分类交易")
        expect(page.locator("#confirmUncategorized")).to_be_disabled()
    page.screenshot(path=str(evidence.directory / f"{name}.png"), full_page=True)
    return data


def _check_browser(
    cli: Path, db_path: Path, fixtures: list[dict[str, Any]], url: str, evidence: Evidence,
) -> None:
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        raise RuntimeError("请先安装 Playwright Python 包和 Chromium；脚本不会下载浏览器。") from error

    errors = evidence.results["browser_errors"]
    responses: list[dict[str, Any]] = []

    def record_response(response: Any) -> None:
        responses.append({"url": response.url, "status": response.status})
        if response.status >= 500:
            errors.append(f"HTTP {response.status}: {response.url}")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("PLAYWRIGHT_EXECUTABLE_PATH") or None,
            args=["--no-sandbox"], env=_child_environment(),
        )
        page = browser.new_page(locale="zh-CN", viewport={"width": 1440, "height": 1100})
        page.set_default_timeout(10000)
        page.on("console", lambda message: errors.append(f"console.error: {message.text}")
                if message.type == "error" else None)
        page.on("pageerror", lambda error: errors.append(f"pageerror: {error}"))
        page.on("response", record_response)
        page.on("requestfailed", lambda request: errors.append(f"requestfailed: {request.url}: {request.failure}"))
        try:
            page.goto(f"{url}/?month={MONTH}", wait_until="networkidle", timeout=20000)
            month_fixtures = [row for row in fixtures if row["date"].startswith(MONTH)]
            expect(page.locator("#transactionRows [data-category]")).to_have_count(len(month_fixtures))
            before = evidence.snapshot("browser-initial", db_path)
            expected = _matches(fixtures)
            _browser_preview(page, expected, evidence, "browser-initial-preview")
            evidence.compare(
                "browser preview is read-only", before,
                evidence.snapshot("browser-after-preview", db_path),
            )
            page.locator("#uncategorizedCategory").select_option(TARGET)
            expect(page.locator("#confirmUncategorized")).to_be_enabled()
            page.locator("#cancelUncategorized").click()
            expect(page.locator("#uncategorizedPreview")).to_be_hidden()
            expect(page.locator("#uncategorizedRows tr")).to_have_count(0)
            evidence.compare(
                "canceling browser preview is read-only", before,
                evidence.snapshot("browser-after-cancel", db_path),
            )
            page.screenshot(path=str(evidence.directory / "browser-canceled.png"), full_page=True)

            stale_data = _browser_preview(page, expected, evidence, "browser-stale-preview")
            fixtures.append(_add_fixture(cli, db_path, evidence, ADDED_FIXTURE))
            before_stale = evidence.snapshot("browser-before-stale-confirm", db_path)
            stale_response = page.request.post(
                url + "/api/uncategorized-category/confirm",
                data={**FILTERS, "token": stale_data["token"], "category": TARGET},
            )
            stale_body = stale_response.json()
            _write_json(evidence.directory / "browser-stale-confirm-response.json", {
                "status": stale_response.status, "body": stale_body,
                "transport": "Playwright APIRequestContext using the real UI preview token",
            })
            if stale_response.status >= 500:
                errors.append(f"HTTP {stale_response.status}: {stale_response.url}")
            evidence.check(
                stale_response.status == 400 and "失效" in stale_body.get("error", ""),
                "browser-issued stale preview token rejected after matching fixture change", stale_body,
            )
            evidence.compare(
                "stale browser-token confirmation does not mutate any table", before_stale,
                evidence.snapshot("browser-after-stale-confirm", db_path),
            )
            page.locator("#cancelUncategorized").click()

            expected = _matches(fixtures)
            _browser_preview(page, expected, evidence, "browser-fresh-preview")
            before_confirm = evidence.snapshot("browser-before-confirm", db_path)
            page.locator("#uncategorizedCategory").select_option(TARGET)
            with page.expect_response(
                lambda response: response.url.endswith("/api/uncategorized-category/confirm")
                and response.request.method == "POST"
            ) as confirmation, page.expect_response(
                lambda response: "/api/dashboard?" in response.url
            ) as refreshed:
                page.locator("#confirmUncategorized").click()
            confirm_response = confirmation.value
            confirm_body = confirm_response.json()
            _write_json(evidence.directory / "browser-confirm-response.json", {
                "status": confirm_response.status, "body": confirm_body,
            })
            evidence.check(
                confirm_response.status == 200 and confirm_body == {"updated": len(expected)},
                "browser confirms exact expected update count", confirm_body,
            )
            evidence.check(refreshed.value.status == 200, "main dashboard refreshed after confirmation")
            expect(page.locator("#message")).to_have_text(f"{len(expected)} 笔交易已归类")
            expect(page.locator("#uncategorizedPreview")).to_be_hidden()
            month_fixtures = [row for row in fixtures if row["date"].startswith(MONTH)]
            expect(page.locator("#transactionRows [data-category]")).to_have_count(len(month_fixtures))
            matching_ids = {row["id"] for row in expected}
            for fixture in month_fixtures:
                category = TARGET if fixture["id"] in matching_ids else fixture["category"]
                expect(page.locator(f'#transactionRows [data-category="{fixture["id"]}"]')).to_have_value(category)
            _write_json(evidence.directory / "browser-refreshed-main-list.json", page.locator(
                "#transactionRows [data-category]"
            ).evaluate_all("inputs => inputs.map(input => ({id: Number(input.dataset.category), category: input.value}))"))
            after_confirm = evidence.snapshot("browser-after-confirm", db_path)
            evidence.compare(
                "browser confirmation changes only expected categories", before_confirm,
                after_confirm, sorted(matching_ids),
            )
            page.screenshot(path=str(evidence.directory / "browser-confirmed.png"), full_page=True)

            _browser_preview(page, [], evidence, "browser-zero-preview")
            evidence.compare(
                "browser zero-match preview is read-only", after_confirm,
                evidence.snapshot("browser-after-zero-preview", db_path),
            )
            page.locator("#cancelUncategorized").click()
            evidence.compare(
                "browser zero-match cancel is read-only", after_confirm,
                evidence.snapshot("browser-final", db_path),
            )
            page.wait_for_load_state("networkidle")
        except BaseException:
            try:
                page.screenshot(path=str(evidence.directory / "browser-failure.png"), full_page=True)
                (evidence.directory / "browser-failure.html").write_text(page.content(), encoding="utf-8")
            except Exception:
                pass
            raise
        finally:
            browser.close()
            _write_json(evidence.directory / "browser-responses.json", responses)
            _write_json(evidence.directory / "browser-errors.json", errors)
    evidence.check(not errors, "zero browser console errors, page errors, request failures or HTTP 5xx", errors)


def main() -> None:
    sys.dont_write_bytecode = True
    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    parser = argparse.ArgumentParser(description="验证未分类交易批量归类的 CLI、API 和真实浏览器")
    parser.add_argument(
        "--artifacts", type=Path,
        default=temporary_root / "uncategorized-batch-assignment",
        help="保留 JSON、数据库对比、截图和日志的目录（默认位于 TMPDIR）",
    )
    arguments = parser.parse_args()
    artifacts = arguments.artifacts.expanduser().resolve()
    artifacts.mkdir(parents=True, exist_ok=True)
    temporary_root.mkdir(parents=True, exist_ok=True)
    evidence = Evidence(artifacts)
    for log_name in ("cli.log", "installation.log", "server.log"):
        (artifacts / log_name).write_text("", encoding="utf-8")
    _write_json(artifacts / "browser-errors.json", [])
    started = time.monotonic()
    process: subprocess.Popen[bytes] | None = None
    print(f"证据目录：{artifacts}", flush=True)
    try:
        with tempfile.TemporaryDirectory(
            prefix="pocket-ledger-batch-work-", dir=temporary_root,
        ) as directory:
            work = Path(directory)
            cli = _installed_cli(work, evidence)
            evidence.results["installed_cli"] = str(cli)
            evidence.results["temporary_root"] = str(temporary_root)
            _check_cli(cli, work / "cli.sqlite3", evidence)
            browser_db = work / "browser.sqlite3"
            fixtures = [_add_fixture(cli, browser_db, evidence, row) for row in FIXTURES]
            _write_json(artifacts / "browser-fixtures.json", fixtures)
            port = _port()
            url = f"http://127.0.0.1:{port}"
            process = _start_server(cli, browser_db, port, evidence)
            evidence.results["server"] = {"pid": process.pid, "url": url}
            try:
                _wait_for_server(process, url)
                _check_browser(cli, browser_db, fixtures, url, evidence)
            finally:
                _stop_server(process)
                evidence.results["server"].update({
                    "stopped": process.poll() is not None, "returncode": process.returncode,
                })
                evidence.check(process.poll() is not None, "installed serve process stopped")
        evidence.results["status"] = "passed"
        print(
            "未分类批量归类冒烟通过：正式安装 CLI/serve、真实 Playwright、精确匹配、"
            "独立币种分值、只读预览/取消、过期拒绝、精确确认、列表刷新及零浏览器错误。"
        )
    except BaseException as error:
        evidence.results["status"] = "failed"
        evidence.results["error"] = str(error)
        (artifacts / "failure.txt").write_text(traceback.format_exc(), encoding="utf-8")
        raise
    finally:
        if process is not None and process.poll() is None:
            _stop_server(process)
            evidence.results["server"].update({
                "stopped": process.poll() is not None, "returncode": process.returncode,
            })
        evidence.results["elapsed_seconds"] = round(time.monotonic() - started, 3)
        _write_json(artifacts / "checks.json", evidence.results)
        _write_json(artifacts / "comparisons.json", evidence.results["comparisons"])
        _write_json(artifacts / "browser-errors.json", evidence.results["browser_errors"])
        print(f"JSON、截图与日志：{artifacts}", flush=True)


if __name__ == "__main__":
    main()
