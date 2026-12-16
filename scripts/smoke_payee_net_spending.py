#!/usr/bin/env python3
"""通过真实网页服务验收收款方月度净支出与交易跳转。"""

from __future__ import annotations

import hashlib
import argparse
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urljoin, urlparse
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def request(base: str, path: str, method: str = "GET", payload: object | None = None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=5) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


def api(base: str, path: str, method: str = "GET", payload: object | None = None) -> dict:
    status, body = request(base, path, method, payload)
    result = json.loads(body) if body else {}
    if status >= 400:
        raise AssertionError(f"{method} {path} 返回 {status}：{result}")
    return result


def webpage(base: str, path: str) -> str:
    status, body = request(base, path)
    if status != 200:
        raise AssertionError(f"网页 {path} 返回 {status}")
    return body.decode("utf-8")


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def start_server(db_path: Path, port: int) -> subprocess.Popen:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.Popen(
        [sys.executable, "-m", "pocket_ledger", "serve", "--db", str(db_path),
         "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def wait_ready(process: subprocess.Popen, base: str) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError("口袋账本网页服务提前退出")
        try:
            status, _ = request(base, "/")
            if status == 200:
                return
        except OSError:
            pass
        time.sleep(0.1)
    raise AssertionError("口袋账本网页服务未能启动")


def stop_server(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def ledger_fingerprint(db_path: Path) -> dict[str, object]:
    database_uri = db_path.resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(database_uri, uri=True) as connection:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        check(integrity == "ok", f"SQLite 账本完整性检查失败：{integrity}")
        table_names = [
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        tables: dict[str, object] = {}
        for table_name in table_names:
            quoted_name = '"' + table_name.replace('"', '""') + '"'
            columns = connection.execute(f"PRAGMA table_info({quoted_name})").fetchall()
            column_names = [row[1] for row in columns]
            primary_key = [row[1] for row in sorted(columns, key=lambda row: row[5]) if row[5]]
            order_columns = primary_key or column_names
            order_by = ", ".join('"' + name.replace('"', '""') + '"' for name in order_columns)
            rows = connection.execute(f"SELECT * FROM {quoted_name} ORDER BY {order_by}").fetchall()
            tables[table_name] = {
                "columns": column_names,
                "rows": [
                    [({"blob_hex": value.hex()} if isinstance(value, bytes) else value) for value in row]
                    for row in rows
                ],
            }
    content = json.dumps(tables, ensure_ascii=False, separators=(",", ":"))
    return {
        "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        "tables": table_names,
        "table_sha256": {
            name: hashlib.sha256(
                json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            for name, value in tables.items()
        },
    }


class AnchorParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.anchors: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href is not None:
            self.anchors.append((self._href, "".join(self._text).strip()))
            self._href = None
            self._text = []


def page_anchors(html: str) -> list[tuple[str, str]]:
    parser = AnchorParser()
    parser.feed(html)
    return parser.anchors


def payee_api_path(payee: str, month: str) -> str:
    return "/api/payee-net-spending/detail?" + urlencode({"month": month, "payee": payee})


def payee_page_path(payee: str, month: str) -> str:
    return "/payee-net-spending/detail?" + urlencode({"month": month, "payee": payee})


def assert_summary(base: str, month: str, expected: dict[str, dict[str, int]]) -> None:
    result = api(base, f"/api/payee-net-spending?month={month}")
    check(result.get("month") == month, f"{month} 收款方汇总月份错误：{result!r}")
    payees = result.get("payees")
    check(isinstance(payees, list), f"{month} 收款方汇总缺少 payees 列表：{result!r}")
    records = {row.get("payee"): row for row in payees}
    check(set(records) == set(expected),
          f"{month} 收款方集合错误：实际 {sorted(records)}，预期 {sorted(expected)}")
    for name, amounts in expected.items():
        record = records.get(name)
        check(record is not None, f"{month} 收款方汇总缺少 {name}：{records!r}")
        actual = {field: record.get(field) for field in (
            "expense_cents", "refund_cents", "net_cents", "expense_count", "refund_count",
        )}
        check(actual == amounts, f"{month} {name} 汇总错误：{actual!r}，预期 {amounts!r}")


def assert_detail_api(
    base: str,
    month: str,
    payee: str,
    amounts: dict[str, int],
    expense_ids: set[int],
    refund_ids: set[int],
    linked_expense_id: int | None = None,
) -> dict:
    result = api(base, payee_api_path(payee, month))
    check(result.get("month") == month and result.get("payee") == payee,
          f"{month} {payee} 明细抬头错误：{result!r}")
    actual = {field: result.get(field) for field in (
        "expense_cents", "refund_cents", "net_cents", "expense_count", "refund_count",
    )}
    check(actual == amounts, f"{month} {payee} 明细汇总错误：{actual!r}，预期 {amounts!r}")
    expenses = result.get("expenses")
    refunds = result.get("refunds")
    check(isinstance(expenses, list) and isinstance(refunds, list),
          f"{month} {payee} 明细缺少支出或退款记录：{result!r}")
    check({item.get("id") for item in expenses} == expense_ids,
          f"{month} {payee} 原支出记录错误：{expenses!r}")
    check({item.get("id") for item in refunds} == refund_ids,
          f"{month} {payee} 退款记录错误：{refunds!r}")
    for item in [*expenses, *refunds]:
        for field in ("date", "description", "amount_cents", "category", "kind"):
            check(field in item, f"{month} {payee} 交易记录缺少 {field}：{item!r}")
    if linked_expense_id is not None:
        check(all(item.get("linked_expense_id") == linked_expense_id for item in refunds),
              f"{month} {payee} 退款未按 refund_links 关联原支出：{refunds!r}")
    return result


def transaction_ids_from_links(anchors: list[tuple[str, str]], base: str) -> set[int]:
    ids: set[int] = set()
    for href, _ in anchors:
        absolute = urljoin(base, href)
        parsed = urlparse(absolute)
        if parsed.netloc != urlparse(base).netloc:
            continue
        match = re.fullmatch(r"/transactions/(\d+)/?", parsed.path)
        if match:
            ids.add(int(match.group(1)))
    return ids


def matching_payee_link(
    anchors: list[tuple[str, str]], payee: str, month: str, base: str,
) -> str | None:
    for href, _ in anchors:
        absolute = urljoin(base, href)
        parsed = urlparse(absolute)
        query = parse_qs(parsed.query)
        if (
            parsed.netloc == urlparse(base).netloc
            and parsed.path.rstrip("/") == "/payee-net-spending/detail"
            and query.get("payee") == [payee]
            and query.get("month") == [month]
        ):
            return href
    return None


def http_navigation(base: str, expense_cases: list[dict], refunds: list[dict]) -> None:
    november_html = webpage(base, "/payee-net-spending?month=2026-11")
    november_links = page_anchors(november_html)
    transaction_targets: dict[tuple[str, str], set[int]] = {}
    for case in expense_cases:
        payee = case["payee"]
        href = matching_payee_link(november_links, payee, "2026-11", base)
        check(href is not None, f"收款方列表没有通往 {payee} 明细的链接")
        detail_path = urljoin(base, href)
        detail_html = webpage(base, detail_path.removeprefix(base))
        ids = transaction_ids_from_links(page_anchors(detail_html), base)
        expected_ids = {case["expense"]["id"], *(row["id"] for row in case["november_refunds"])}
        check(expected_ids <= ids,
              f"{payee} 11 月明细缺少原支出或关联退款跳转：实际 {sorted(ids)}，预期 {sorted(expected_ids)}")
        transaction_targets[("2026-11", payee)] = expected_ids

    december_html = webpage(base, "/payee-net-spending?month=2026-12")
    december_links = page_anchors(december_html)
    cross_case = expense_cases[-1]
    href = matching_payee_link(december_links, cross_case["payee"], "2026-12", base)
    check(href is not None, "12 月收款方列表没有跨月退款所属收款方")
    detail_html = webpage(base, urljoin(base, href).removeprefix(base))
    ids = transaction_ids_from_links(page_anchors(detail_html), base)
    expected_refund_ids = {row["id"] for row in refunds if row["case"] == cross_case and row["status"] == "received"}
    check(expected_refund_ids <= ids,
          f"跨月收款方 12 月明细缺少到账退款跳转：实际 {sorted(ids)}，预期 {sorted(expected_refund_ids)}")
    transaction_targets[("2026-12", cross_case["payee"])] = expected_refund_ids

    for (month, payee), ids in transaction_targets.items():
        for transaction_id in sorted(ids):
            target = f"/transactions/{transaction_id}"
            status, _ = request(base, target)
            check(status == 200, f"从 {month} {payee} 明细链接到 {target} 返回 {status}")


def launch_browser():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "真实 Chromium 验收需要 Playwright Python 包，请安装 playwright 并运行 `playwright install chromium`；"
            "仅在显式传入 --http-only 时才会跳过浏览器。"
        ) from error
    playwright = sync_playwright().start()
    try:
        executable = Path(playwright.chromium.executable_path).resolve()
        browsers_directory = Path("/root/.cache/ms-playwright").resolve()
        check(
            executable.is_file() and browsers_directory in executable.parents,
            "Playwright Chromium 未安装在 /root/.cache/ms-playwright，脚本不会下载浏览器或降级为 HTTP 验收。",
        )
        browser = playwright.chromium.launch(args=["--no-sandbox"])
    except Exception as error:
        playwright.stop()
        raise RuntimeError(
            "无法启动 Playwright Chromium，请运行 `playwright install chromium` 并确认系统浏览器依赖已安装；"
            "脚本不会自动降级为 HTTP 验收。"
        ) from error
    return playwright, browser


def browser_navigation(
    base: str,
    expense_cases: list[dict],
    refunds: list[dict],
    browser,
    artifacts_dir: Path,
) -> dict[str, object]:
    page = browser.new_page(locale="zh-CN")
    console_errors = 0
    page_errors = 0
    http_5xx: list[int] = []

    def record_console_error(message) -> None:
        nonlocal console_errors
        if message.type == "error":
            console_errors += 1

    def record_page_error(_error) -> None:
        nonlocal page_errors
        page_errors += 1

    def record_http_error(response) -> None:
        if response.status >= 500:
            http_5xx.append(response.status)

    page.on("console", record_console_error)
    page.on("pageerror", record_page_error)
    page.on("response", record_http_error)
    screenshots: list[str] = []
    try:
        page.goto(base + "/payee-net-spending?month=2026-11", wait_until="domcontentloaded")
        page.locator("#payee-table tbody tr").first.wait_for()
        screenshot_path = artifacts_dir / "payee-list-2026-11.png"
        page.screenshot(path=str(screenshot_path), full_page=True)
        screenshots.append(screenshot_path.name)
        cases = [("2026-11", case["payee"], {case["expense"]["id"], *(row["id"] for row in case["november_refunds"])})
                 for case in expense_cases]
        cross_case = expense_cases[-1]
        december_refunds = {
            row["id"] for row in refunds
            if row["case"] == cross_case and row["status"] == "received"
        }
        cases.append(("2026-12", cross_case["payee"], december_refunds))

        for month, payee, expected_ids in cases:
            if page.url != f"{base}/payee-net-spending?month={month}":
                page.goto(base + f"/payee-net-spending?month={month}", wait_until="domcontentloaded")
                if month == "2026-12":
                    screenshot_path = artifacts_dir / "payee-list-2026-12.png"
                    page.screenshot(path=str(screenshot_path), full_page=True)
                    screenshots.append(screenshot_path.name)
            exact_name = re.compile(r"^" + re.escape(payee) + r"$")
            payee_link = page.locator("#payee-table tbody .payee-name").filter(has_text=exact_name)
            check(payee_link.count() == 1, f"浏览器收款方列表没有唯一的 {payee} 明细链接")
            payee_link.click()
            parsed_url = urlparse(page.url)
            check(parsed_url.path == "/payee-net-spending/detail",
                  f"浏览器未能点击进入 {payee} 的收款方明细：{page.url}")
            check(parse_qs(parsed_url.query).get("month") == [month]
                  and parse_qs(parsed_url.query).get("payee") == [payee],
                  f"浏览器收款方明细月份错误：{page.url}")
            page.locator("#payee-expenses").wait_for()
            page.locator("#payee-refunds").wait_for()
            screenshot_path = artifacts_dir / f"payee-detail-{month}-{len(screenshots)}.png"
            page.screenshot(path=str(screenshot_path), full_page=True)
            screenshots.append(screenshot_path.name)

            links = page.locator("a").evaluate_all("items => items.map(item => item.getAttribute('href'))")
            linked_ids = {
                int(match.group(1))
                for href in links
                if href and (match := re.fullmatch(r"/transactions/(\d+)/?", urlparse(urljoin(base, href)).path))
            }
            check(expected_ids <= linked_ids,
                  f"浏览器 {month} {payee} 明细缺少交易跳转：实际 {sorted(linked_ids)}，预期 {sorted(expected_ids)}")
            for transaction_id in sorted(expected_ids):
                links = page.locator("a").evaluate_all(
                    "items => items.map(item => item.getAttribute('href'))"
                )
                target = f"/transactions/{transaction_id}"
                matches = [
                    index for index, href in enumerate(links)
                    if href and urlparse(urljoin(base, href)).path.rstrip("/") == target
                ]
                check(bool(matches), f"浏览器 {month} {payee} 明细没有交易 {transaction_id} 的链接")
                page.locator("a").nth(matches[0]).click()
                check(urlparse(page.url).path.rstrip("/") == target,
                      f"浏览器未能打开交易 {transaction_id}：{page.url}")
                page.goto(base + payee_page_path(payee, month), wait_until="domcontentloaded")
        check(console_errors == 0, "Chromium console.error 非零")
        check(page_errors == 0, "Chromium pageerror 非零")
        check(not http_5xx, f"Chromium HTTP 5xx 非零：{http_5xx!r}")
    finally:
        page.close()
    diagnostics = {
        "console_errors": console_errors,
        "page_errors": page_errors,
        "http_5xx": http_5xx,
    }
    return {"diagnostics": diagnostics, "screenshots": screenshots, "detail_pages_clicked": len(cases)}


def main() -> None:
    parser = argparse.ArgumentParser(description="收款方月度净支出 HTTP 与 Chromium 冒烟验收")
    parser.add_argument(
        "--http-only",
        action="store_true",
        help="显式跳过 Chromium，只执行 HTTP API、HTML 和链接验收",
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        help="验收报告和截图输出目录，默认使用系统临时目录",
    )
    args = parser.parse_args()

    scratch = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    scratch.mkdir(parents=True, exist_ok=True)
    if args.artifacts_dir is None:
        artifacts_dir = Path(tempfile.mkdtemp(prefix="payee-net-spending-smoke-artifacts-", dir=scratch))
    else:
        artifacts_dir = args.artifacts_dir.expanduser().resolve()
        artifacts_dir.mkdir(parents=True, exist_ok=True)
    report_path = artifacts_dir / "acceptance.json"
    log_path = artifacts_dir / "acceptance.log"
    fixture_dir = tempfile.TemporaryDirectory(prefix="payee-net-spending-smoke-fixture-", dir=scratch)
    db_path = Path(fixture_dir.name) / "ledger.sqlite3"
    report: dict[str, object] = {
        "schema_version": 1,
        "status": "running",
        "mode": "http-only" if args.http_only else "chromium",
        "fixture_data_only": True,
        "currency": "CNY",
        "screenshots": [],
    }
    process = None
    playwright = None
    browser = None
    failure: Exception | None = None
    try:
        if not args.http_only:
            playwright, browser = launch_browser()

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        process = start_server(db_path, port)
        wait_ready(process, base)

        expense_cases = [
            {"key": "full_refund", "payee": "全额退款商家", "amount": "-90.00", "date": "2026-11-10", "refund_amounts": [("2026-11-25", "90.00")]},
            {"key": "partial_refund", "payee": "部分退款商家", "amount": "-200.00", "date": "2026-11-12", "refund_amounts": [("2026-11-20", "50.00")]},
            {"key": "similar_name", "payee": "全额退款商家附属", "amount": "-12.34", "date": "2026-11-15", "refund_amounts": []},
            {"key": "cross_month_refund", "payee": "跨月退款商家", "amount": "-300.00", "date": "2026-11-30", "refund_amounts": [("2026-12-02", "80.00"), ("2026-12-05", "40.00")]},
        ]
        refunds: list[dict] = []
        for case in expense_cases:
            case["expense"] = api(base, "/api/transactions", "POST", {
                "date": case["date"],
                "description": case["payee"],
                "category": "冒烟验收",
                "amount": case["amount"],
            })["transaction"]
            case["november_refunds"] = []
            for tx_date, amount in case["refund_amounts"]:
                refund = api(base, f"/api/transactions/{case['expense']['id']}/refunds", "POST", {
                    "date": tx_date,
                    "amount": amount,
                    "description": f"{case['payee']}退款到账",
                    "status": "received",
                })["refund"]
                refund["case"] = case
                refund["status"] = "received"
                refunds.append(refund)
                if tx_date.startswith("2026-11"):
                    case["november_refunds"].append(refund)

        cross_case = expense_cases[-1]
        pending = api(base, f"/api/transactions/{cross_case['expense']['id']}/refunds", "POST", {
            "date": "2026-12-07",
            "amount": "25.00",
            "description": "跨月退款商家承诺退款",
            "status": "pending",
        })["refund"]
        refunds.append({**pending, "case": cross_case, "status": "pending"})

        from pocket_ledger.store import Ledger
        from pocket_ledger import receipt_attachments

        orphan_refund = Ledger(db_path).add_transaction(
            "2026-12-08", "未关联到账退款排除验收", 2300, "冒烟验收", kind="refund"
        )
        source_account = api(base, "/api/accounts", "POST", {
            "name": "冒烟来源账户", "opening_balance": "1000.00",
        })["account"]
        destination_account = api(base, "/api/accounts", "POST", {
            "name": "冒烟目标账户", "opening_balance": "0.00",
        })["account"]
        transfer = api(base, "/api/transfers", "POST", {
            "from_account_id": source_account["id"],
            "to_account_id": destination_account["id"],
            "amount": "17.89",
            "date": "2026-12-09",
            "note": "账户转账排除验收",
        })["transfer"]
        check(transfer["amount_cents"] == 1789, f"转账测试数据金额错误：{transfer!r}")
        transfer_listing = api(base, "/api/transfers?month=2026-12").get("transfers", [])
        check(any(row.get("id") == transfer["id"] for row in transfer_listing), "转账排除夹具未写入转账表")

        receipt_attachments.list_for_transaction(db_path, expense_cases[0]["expense"]["id"])
        before = ledger_fingerprint(db_path)
        november_expected = {
            "全额退款商家": {"expense_cents": 9000, "refund_cents": 9000, "net_cents": 0, "expense_count": 1, "refund_count": 1},
            "部分退款商家": {"expense_cents": 20000, "refund_cents": 5000, "net_cents": 15000, "expense_count": 1, "refund_count": 1},
            "全额退款商家附属": {"expense_cents": 1234, "refund_cents": 0, "net_cents": 1234, "expense_count": 1, "refund_count": 0},
            "跨月退款商家": {"expense_cents": 30000, "refund_cents": 0, "net_cents": 30000, "expense_count": 1, "refund_count": 0},
        }
        december_expected = {
            "跨月退款商家": {"expense_cents": 0, "refund_cents": 12000, "net_cents": -12000, "expense_count": 0, "refund_count": 2},
        }
        assert_summary(base, "2026-11", november_expected)
        assert_summary(base, "2026-12", december_expected)

        detail_expectations = {
            "全额退款商家": {"expense_cents": 9000, "refund_cents": 9000, "net_cents": 0, "expense_count": 1, "refund_count": 1},
            "部分退款商家": {"expense_cents": 20000, "refund_cents": 5000, "net_cents": 15000, "expense_count": 1, "refund_count": 1},
            "全额退款商家附属": {"expense_cents": 1234, "refund_cents": 0, "net_cents": 1234, "expense_count": 1, "refund_count": 0},
            "跨月退款商家": {"expense_cents": 30000, "refund_cents": 0, "net_cents": 30000, "expense_count": 1, "refund_count": 0},
        }
        for case in expense_cases:
            assert_detail_api(
                base, "2026-11", case["payee"], detail_expectations[case["payee"]],
                {case["expense"]["id"]}, {row["id"] for row in case["november_refunds"]},
            )

        received_december_ids = {
            row["id"] for row in refunds
            if row["case"] is cross_case and row["status"] == "received"
        }
        assert_detail_api(
            base, "2026-12", cross_case["payee"], december_expected[cross_case["payee"]],
            set(), received_december_ids, cross_case["expense"]["id"],
        )
        check(orphan_refund["id"] not in received_december_ids, "未关联到账退款夹具被错误列为已关联退款")

        if args.http_only:
            http_navigation(base, expense_cases, refunds)
            navigation = {"mode": "http-only", "screenshots": [], "detail_pages_clicked": 0}
        else:
            navigation = browser_navigation(base, expense_cases, refunds, browser, artifacts_dir)

        after = ledger_fingerprint(db_path)
        changed_tables = sorted(
            name for name in set(before["table_sha256"]) | set(after["table_sha256"])
            if before["table_sha256"].get(name) != after["table_sha256"].get(name)
        )
        check(after["sha256"] == before["sha256"],
              f"收款方页面读取改变账本 fingerprint：{before['sha256']} != {after['sha256']}；变化表：{changed_tables}")
        report.update({
            "status": "passed",
            "months": {
                "2026-11": {"payee_count": len(november_expected)},
                "2026-12": {"payee_count": len(december_expected)},
            },
            "exclusions_verified": {
                "similar_name_is_separate_payee": True,
                "unlinked_received_refund_excluded": True,
                "pending_refund_excluded": True,
                "account_transfer_excluded": True,
            },
            "navigation": {
                "diagnostics": navigation.get("diagnostics", {}),
                "detail_pages_clicked": navigation.get("detail_pages_clicked", 0),
            },
            "screenshots": navigation.get("screenshots", []),
            "ledger_fingerprint": {
                "before_sha256": before["sha256"],
                "after_sha256": after["sha256"],
                "unchanged": True,
            },
        })
    except Exception as error:
        failure = error
        report.update({"status": "failed", "error": {"type": type(error).__name__}})
    finally:
        if browser is not None:
            browser.close()
        if playwright is not None:
            playwright.stop()
        if process is not None:
            stop_server(process)
        for suffix in ("", "-wal", "-shm"):
            Path(str(db_path) + suffix).unlink(missing_ok=True)
        fixture_dir.cleanup()
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        log_lines = [
            f"status={report['status']}",
            f"mode={report['mode']}",
            f"report={report_path.name}",
        ]
        if "months" in report:
            months = report["months"]
            if isinstance(months, dict):
                log_lines.extend(
                    f"{month}_payee_count={details['payee_count']}"
                    for month, details in months.items()
                    if isinstance(details, dict) and "payee_count" in details
                )
        if failure is not None:
            log_lines.append(f"error_type={type(failure).__name__}")
        screenshots = report.get("screenshots", [])
        if screenshots:
            log_lines.extend(f"screenshot={name}" for name in screenshots)
        log_path.write_text("\n".join(log_lines) + "\n", encoding="utf-8")

    print(f"验收记录：{report_path}")
    print(f"验收日志：{log_path}")
    if failure is not None:
        raise failure
    screenshots = report.get("screenshots", [])
    print(
        "收款方净支出冒烟通过：全额、部分、相近名称、跨月退款以及未关联退款、待退款、账户转账排除均已验收。"
        f" 截图：{', '.join(screenshots) if screenshots else 'HTTP-only 模式未生成'}"
    )


if __name__ == "__main__":
    main()
