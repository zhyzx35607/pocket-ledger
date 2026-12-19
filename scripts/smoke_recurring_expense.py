#!/usr/bin/env python3
"""通过真实 CLI、localhost HTTP 和可选浏览器验证每月固定支出。"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
MONTH = "2028-02"
NEXT_MONTH = "2028-03"
START = "2028-01-31"
DUE = "2028-02-29"
NAME = "冒烟房租"
CATEGORY = "住房"
AMOUNT = "128.50"
AMOUNT_CENTS = 12850
MANUAL_NAME = "手动拆分采购"
MANUAL = (f"{MONTH}-10", MANUAL_NAME, -6000, "未分类")
GENERATED = (DUE, NAME, -AMOUNT_CENTS, CATEGORY)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def contains(output: str, *expected: str) -> None:
    for text in expected:
        require(text in output, f"缺少 {text!r}，实际内容：\n{output}")


def request(base: str, path: str, fields: dict[str, str] | None = None) -> str:
    data = urlencode(fields).encode("utf-8") if fields is not None else None
    headers = {"Content-Type": "application/x-www-form-urlencoded"} if data is not None else {}
    try:
        with urlopen(Request(base + path, data=data, headers=headers), timeout=10) as response:
            body = response.read().decode("utf-8")
            require(response.status == 200, f"{path} 返回 HTTP {response.status}")
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise AssertionError(f"{path} 返回 HTTP {error.code}：{body}") from error
    require("操作失败：" not in body, f"{path} 操作失败：{body}")
    return body


def api(base: str, path: str) -> dict:
    return json.loads(request(base, path))


class Smoke:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        configured = shlex.split(os.environ.get("POCKET_LEDGER_CLI", ""))
        self.env = os.environ.copy()
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"
        self.env["PYTHONIOENCODING"] = "utf-8"
        if configured:
            executable = os.path.expanduser(configured[0])
            configured[0] = shutil.which(executable) or str(Path(executable).resolve())
            self.command = configured
            self.cwd = db_path.parent
            self.env.pop("PYTHONPATH", None)
            self.env.pop("PYTHONHOME", None)
        else:
            self.command = [sys.executable, "-m", "pocket_ledger"]
            self.cwd = ROOT
            self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")

    def cli(self, *args: str) -> str:
        command = [*self.command, *args, "--db", str(self.db_path)]
        result = subprocess.run(
            command, cwd=self.cwd, env=self.env, capture_output=True,
            text=True, encoding="utf-8", timeout=45,
        )
        require(
            result.returncode == 0,
            f"CLI 退出码 {result.returncode}：{shlex.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )
        return result.stdout

    def rows(self, query: str, parameters: tuple = ()) -> list[dict]:
        with sqlite3.connect(self.db_path.as_uri() + "?mode=ro", uri=True) as connection:
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute(query, parameters).fetchall()]

    def snapshot(self) -> dict:
        tables = self.rows(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        return {
            table["name"]: self.rows(
                'SELECT * FROM "' + table["name"].replace('"', '""') + '" ORDER BY rowid'
            )
            for table in tables
        }

    def transactions(self, month: str = MONTH) -> list[dict]:
        return self.rows(
            "SELECT * FROM transactions WHERE date LIKE ? ORDER BY date, id", (month + "-%",)
        )

    def preview(self, pending: bool = True, month: str = MONTH, due: str = DUE) -> None:
        before = self.snapshot()
        output = self.cli("recurring", "preview", "--month", month)
        contains(
            output, f"{due}｜{NAME}｜{AMOUNT} 元｜{CATEGORY}｜",
            f"预计总额 {AMOUNT} 元", f"待生成合计 {AMOUNT if pending else '0.00'} 元",
            f"已存在并跳过 {0 if pending else 1} 笔", "此预览只读，不会写入真实交易",
            "待生成" if pending else "已存在交易 #",
        )
        require(self.snapshot() == before, "CLI 预览改变了账本、预算、拆分或账期")

    def confirm(self, month: str = MONTH, count: int = 1) -> None:
        output = self.cli("recurring", "confirm", "--month", month)
        contains(output, f"本次生成 {count} 笔，合计 {AMOUNT if count else '0.00'} 元")
        if count == 0:
            contains(output, "已存在交易 #", "跳过", "已存在并跳过 1 笔")

    @contextmanager
    def server(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        log_path = self.db_path.with_suffix(".server.log")
        with log_path.open("w", encoding="utf-8") as log:
            process = subprocess.Popen(
                [*self.command, "serve", "--host", "127.0.0.1", "--port", str(port),
                 "--db", str(self.db_path)],
                cwd=self.cwd, env=self.env, stdout=log, stderr=subprocess.STDOUT,
            )
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise AssertionError("服务提前退出：\n" + log_path.read_text(encoding="utf-8"))
                try:
                    request(base, f"/bills?month={MONTH}")
                    break
                except (URLError, TimeoutError):
                    time.sleep(0.1)
            else:
                raise AssertionError("服务启动超时：\n" + log_path.read_text(encoding="utf-8"))
            yield base
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def check_accounting(
    smoke: Smoke, base: str, expected: list[tuple], categories: dict[str, int],
    month: str = MONTH, budget: bool = False,
) -> None:
    dashboard = api(base, f"/api/dashboard?month={month}")
    report = api(base, f"/api/report?month={month}")
    columns = ("date", "description", "amount_cents", "category")
    for transactions in (smoke.transactions(month), dashboard["transactions"]):
        actual = [tuple(transaction[column] for column in columns) for transaction in transactions]
        require(sorted(actual) == sorted(expected), f"{month} 真实交易不正确：{actual!r}")
    require(report["category_totals"] == categories, f"{month} 分类重复或漏算：{report!r}")
    require(report["monthly_total_cents"] == sum(categories.values()), f"{month} 月支出总额不正确")
    if budget:
        matches = [item for item in dashboard["budgets"] if item["category"] == CATEGORY]
        require(len(matches) == 1, "住房预算丢失或重复")
        housing = matches[0]
        require(housing["amount_cents"] == 20000, "固定支出改变了已设置的预算额度")
        require(housing["spent_cents"] == categories.get(CATEGORY, 0), "预算未按拆分分类恰好计入一次")
        require(housing["remaining_cents"] == 20000 - categories.get(CATEGORY, 0), "剩余预算不正确")


def cli_smoke(smoke: Smoke) -> None:
    created = smoke.cli(
        "recurring", "add", "--name", NAME, "--amount", AMOUNT,
        "--category", CATEGORY, "--monthly", "--start", START,
    )
    contains(created, "已新增每月固定支出", NAME, f"{AMOUNT} 元", CATEGORY, START)
    require(not smoke.transactions(), "创建固定支出计划意外入账")
    smoke.preview()
    smoke.preview(month=NEXT_MONTH, due="2028-03-31")
    smoke.preview(month="2029-02", due="2029-02-28")
    smoke.cli(
        "transaction", "add", "--date", MANUAL[0], "--description", MANUAL_NAME,
        "--amount", "-60.00", "--category", "未分类",
    )
    manual = smoke.transactions()[0]
    manual_id = manual["id"]
    smoke.cli("split-set", str(manual_id), "--item", "住房=20.00", "--item", "餐饮=40.00", "--yes")
    smoke.cli("budget", "set", "--month", MONTH, "--category", CATEGORY, "--amount", "200.00")
    with smoke.server() as base:
        original_detail = api(base, f"/api/transactions/{manual_id}")
        check_accounting(smoke, base, [MANUAL], {CATEGORY: 2000, "餐饮": 4000}, budget=True)
        smoke.preview()
        smoke.preview()
        bills_before = smoke.rows("SELECT * FROM bills ORDER BY id")
        smoke.confirm()
        check_accounting(smoke, base, [MANUAL, GENERATED], {CATEGORY: 14850, "餐饮": 4000}, budget=True)
        before_retry = smoke.snapshot()
        smoke.confirm(count=0)
        require(smoke.snapshot() == before_retry, "重复确认改变了数据或重复入账")
        smoke.preview(pending=False)
        smoke.confirm(month=NEXT_MONTH)
        march = smoke.transactions(NEXT_MONTH)
        check_accounting(
            smoke, base, [("2028-03-31", NAME, -AMOUNT_CENTS, CATEGORY)],
            {CATEGORY: AMOUNT_CENTS}, month=NEXT_MONTH,
        )
        contains(smoke.cli("recurring", "undo", "--month", MONTH), "已撤销 1 笔真实交易")
        check_accounting(smoke, base, [MANUAL], {CATEGORY: 2000, "餐饮": 4000}, budget=True)
        require(smoke.transactions(NEXT_MONTH) == march, "撤销二月影响了其他月份交易")
        require(smoke.rows("SELECT * FROM bills ORDER BY id") == bills_before, "预览、确认或撤销改变了原始计划账期")
        require(api(base, f"/api/transactions/{manual_id}") == original_detail, "撤销改变了手工交易或其分类拆分")
        before_retry = smoke.snapshot()
        contains(smoke.cli("recurring", "undo", "--month", MONTH), "已撤销 0 笔真实交易")
        require(smoke.snapshot() == before_retry, "重复撤销改变了数据")
        smoke.preview()
        smoke.confirm()
        check_accounting(smoke, base, [MANUAL, GENERATED], {CATEGORY: 14850, "餐饮": 4000}, budget=True)
        require(api(base, f"/api/transactions/{manual_id}") == original_detail, "重新生成改变了手工交易或分类拆分")
    print("CLI 通过：只读预览、月末/闰年、确认、重复确认、跨月隔离、撤销重生成、预算及拆分。")


def create_fields() -> dict[str, str]:
    return {
        "name": NAME, "amount": AMOUNT, "category": CATEGORY,
        "kind": "expense", "cadence": "monthly", "next_due": START,
        "account_id": "", "source_transaction_id": "",
    }


def check_create_preview(body: str) -> None:
    contains(
        body, "预览新固定账单计划", "尚未创建计划，也未入账", NAME, START,
        CATEGORY, "首笔交易预览", "本计划首月预计总额", f"¥{AMOUNT}",
        "确认创建计划（不入账）", "取消创建",
    )


def http_smoke(smoke: Smoke) -> None:
    smoke.cli("transaction", "list")
    with smoke.server() as base:
        path = f"/bills?month={MONTH}"
        before = smoke.snapshot()
        for _attempt in range(2):
            body = request(base, f"/bills/create/preview?month={MONTH}", create_fields())
            check_create_preview(body)
            require(smoke.snapshot() == before, "网页计划预览保存了计划或真实交易")
            request(base, path)
            require(smoke.snapshot() == before, "取消创建改变了账本")
        request(base, f"/bills/create?month={MONTH}", create_fields())
        plans = smoke.rows("SELECT * FROM bills ORDER BY id")
        require(len(plans) == 1 and plans[0]["name"] == NAME, "网页未正确保存唯一计划")
        check_accounting(smoke, base, [], {})
        smoke.preview()
        before = smoke.snapshot()
        for fields in (None, {"month": MONTH}):
            body = request(base, f"/bills/backfill/preview?month={MONTH}", fields)
            contains(body, f"预览 {MONTH} 补记", DUE, NAME, CATEGORY,
                     "此页仅供预览，不会写入账本", f"待补记合计 ¥{AMOUNT}", "待补记")
            require(smoke.snapshot() == before, "网页月度预览写入了账本")
            request(base, path)
            require(smoke.snapshot() == before, "取消月度补记改变了账本")
        body = request(base, f"/bills/backfill/confirm?month={MONTH}", {"month": MONTH})
        contains(body, "已补记 1 笔交易")
        check_accounting(smoke, base, [GENERATED], {CATEGORY: AMOUNT_CENTS})
        smoke.preview(pending=False)
        before = smoke.snapshot()
        body = request(base, f"/bills/backfill/confirm?month={MONTH}", {"month": MONTH})
        contains(body, "已补记 0 笔交易")
        body = request(base, f"/bills/backfill/preview?month={MONTH}")
        contains(body, "待补记合计 ¥0.00", "已支付")
        require(smoke.snapshot() == before, "网页重复确认或已支付预览改变了账本")
        contains(smoke.cli("recurring", "undo", "--month", MONTH), "已撤销 1 笔真实交易")
        check_accounting(smoke, base, [], {})
        body = request(base, f"/bills/backfill/preview?month={MONTH}")
        contains(body, f"待补记合计 ¥{AMOUNT}", DUE)
        request(base, f"/bills/backfill/confirm?month={MONTH}", {"month": MONTH})
        check_accounting(smoke, base, [GENERATED], {CATEGORY: AMOUNT_CENTS})
    print("HTTP 通过：真实表单预览、取消、仅创建计划、月度确认、重复确认及 CLI 撤销互通。")


def browser_smoke(smoke: Smoke) -> None:
    try:
        from playwright.sync_api import Error as PlaywrightError, expect, sync_playwright
    except ImportError as error:
        raise SystemExit("--browser 需要预装 Playwright 和 Chromium；脚本不会安装或下载依赖。") from error

    smoke.cli("transaction", "list")
    with smoke.server() as base, sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(
                executable_path=os.environ.get("PLAYWRIGHT_EXECUTABLE_PATH"), args=["--no-sandbox"],
            )
        except PlaywrightError as error:
            raise SystemExit(
                "无法启动已安装的 Chromium；请检查 PLAYWRIGHT_BROWSERS_PATH 或 "
                "PLAYWRIGHT_EXECUTABLE_PATH。脚本不会下载浏览器。\n" + str(error)
            ) from error
        errors: list[str] = []
        try:
            page = browser.new_page(locale="zh-CN")
            page.set_default_timeout(10000)
            page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("response", lambda response: errors.append(f"HTTP {response.status} {response.url}")
                    if response.status >= 500 else None)
            page.goto(f"{base}/bills?month={MONTH}", wait_until="networkidle")
            before = smoke.snapshot()
            for cancel in (True, False):
                form = page.locator('form[action*="/create/preview"]')
                form.locator("#create-name").fill(NAME)
                form.locator("#create-kind").select_option("expense")
                form.locator("#create-category").fill(CATEGORY)
                form.locator("#create-amount").fill(AMOUNT)
                form.locator('[name="cadence"]').select_option("monthly")
                form.locator('[name="next_due"]').fill(START)
                with page.expect_navigation(wait_until="networkidle"):
                    form.get_by_role("button", name="预览固定账单计划", exact=True).click()
                expect(page.get_by_role("heading", name="预览新固定账单计划", exact=True)).to_be_visible()
                check_create_preview(page.content())
                require(smoke.snapshot() == before, "浏览器计划预览写入了数据")
                with page.expect_navigation(wait_until="networkidle"):
                    if cancel:
                        page.get_by_role("link", name="取消创建", exact=True).click()
                    else:
                        page.get_by_role("button", name="确认创建计划（不入账）", exact=True).click()
                if cancel:
                    require(smoke.snapshot() == before, "浏览器取消创建改变了数据")
            require(len(smoke.rows("SELECT * FROM bills")) == 1, "浏览器未恰好创建一个计划")
            check_accounting(smoke, base, [], {})
            for cancel in (True, False):
                before = smoke.snapshot()
                with page.expect_navigation(wait_until="networkidle"):
                    page.locator('form[action*="/backfill/preview"] button').click()
                expect(page.get_by_role("heading", name=f"预览 {MONTH} 补记", exact=True)).to_be_visible()
                contains(page.content(), NAME, DUE, CATEGORY, f"待补记合计 ¥{AMOUNT}")
                require(smoke.snapshot() == before, "浏览器月度预览改变了数据")
                with page.expect_navigation(wait_until="networkidle"):
                    if cancel:
                        page.get_by_role("link", name="返回账单", exact=True).click()
                    else:
                        page.get_by_role("button", name="确认补记待补账期", exact=True).click()
                if cancel:
                    require(smoke.snapshot() == before, "浏览器取消补记改变了数据")
            expect(page.get_by_text("已补记 1 笔交易", exact=True)).to_be_visible()
            check_accounting(smoke, base, [GENERATED], {CATEGORY: AMOUNT_CENTS})
            before = smoke.snapshot()
            with page.expect_navigation(wait_until="networkidle"):
                page.locator('form[action*="/backfill/preview"] button').click()
            contains(page.content(), "已支付", "待补记合计 ¥0.00")
            expect(page.get_by_role("button", name="确认补记待补账期", exact=True)).to_have_count(0)
            page.reload(wait_until="networkidle")
            require(smoke.snapshot() == before, "浏览器重访已支付预览重复入账")
            require(not errors, "浏览器出现控制台、页面或 HTTP 5xx 错误：\n" + "\n".join(errors))
        finally:
            browser.close()
    print("浏览器通过：实际填写表单、创建/补记前预览和取消、确认入账、重访及错误收集。")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", action="store_true", help="额外使用已安装的 Playwright/Chromium 验证实际网页操作")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="pocket-ledger-recurring-expense-") as directory:
        folder = Path(directory)
        cli_smoke(Smoke(folder / "cli.sqlite3"))
        http_smoke(Smoke(folder / "http.sqlite3"))
        if args.browser:
            browser_smoke(Smoke(folder / "browser.sqlite3"))
    print("每月固定支出端到端冒烟通过；临时账本、日志及服务进程已清理。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
