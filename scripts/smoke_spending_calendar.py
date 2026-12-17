"""用临时样例账本验证真实网页的月历、明细与逐日 CSV。"""

from __future__ import annotations

import calendar
import csv
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pocket_ledger.store import Ledger


def _run_cli(*arguments: str) -> str:
    result = subprocess.run(
        [sys.executable, "-m", "pocket_ledger", *arguments],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=30,
        check=True,
    )
    return result.stdout


def _request(base: str, path: str) -> tuple[bytes, dict[str, str]]:
    with urlopen(base + path, timeout=5) as response:
        return response.read(), dict(response.headers.items())


def _json(base: str, path: str) -> dict:
    body, _ = _request(base, path)
    return json.loads(body.decode("utf-8"))


def _previous_month(month: date) -> date:
    return month.replace(day=1) - timedelta(days=1)


def _start_server(db_path: Path, port: int) -> subprocess.Popen:
    process = subprocess.Popen(
        [sys.executable, "-m", "pocket_ledger", "serve", "--db", str(db_path),
         "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("网页服务提前退出")
        try:
            _request(base, "/spending-calendar")
            return process
        except HTTPError as error:
            process.terminate()
            process.wait(timeout=5)
            response = error.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"网页服务返回 HTTP {error.code}：{response}") from error
        except (OSError, URLError):
            time.sleep(0.1)
    process.terminate()
    process.wait(timeout=5)
    raise RuntimeError("网页服务未能在 10 秒内启动")


def _stop_server(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _make_sample_csv(path: Path, source_day: date, refund_day: date, today: date) -> None:
    rows = [
        [source_day.isoformat(), "跨月拆分购物", "100.00", "支出", "购物"],
        [source_day.replace(day=min(12, calendar.monthrange(source_day.year, source_day.month)[1])).isoformat(),
         "月度工资", "2000.00", "收入", "工资"],
        [refund_day.isoformat(), "购物部分退款", "20.00", "退款", "退款"],
        [today.isoformat(), "今日拆分消费", "60.00", "支出", "日常"],
        [today.isoformat(), "今日收入", "12.00", "收入", "其他收入"],
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["日期", "摘要", "金额", "类型", "分类"])
        writer.writerows(rows)


def _csv_rows(base: str, month: str) -> tuple[list[dict[str, str]], dict[str, str]]:
    body, headers = _request(base, f"/spending-calendar.csv?{urlencode({'month': month})}")
    rows = list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"))))
    return rows, headers


def _assert_csv_month(base: str, month: str, expected: dict[str, dict[str, int]]) -> dict[str, int]:
    rows, headers = _csv_rows(base, month)
    year, number = (int(part) for part in month.split("-"))
    if len(rows) != calendar.monthrange(year, number)[1]:
        raise AssertionError(f"{month} CSV 未包含全月日期：{len(rows)} 行")
    required = {"日期", "总支出", "已关联退款", "实际消费", "收入", "到账退款", "净额", "交易笔数"}
    if not rows or not required.issubset(rows[0]):
        raise AssertionError(f"CSV 表头不完整：{rows[0] if rows else '空文件'}")
    if "text/csv" not in headers.get("Content-Type", ""):
        raise AssertionError(f"CSV 下载响应类型错误：{headers.get('Content-Type')}")

    def cents(value: str) -> int:
        sign = -1 if value.startswith("-") else 1
        whole, fraction = value.lstrip("+-").split(".")
        return sign * (int(whole) * 100 + int(fraction))

    by_date = {row["日期"]: row for row in rows}
    for when, values in expected.items():
        row = by_date[when]
        for column, expected_value in values.items():
            actual = int(row[column]) if column == "交易笔数" else cents(row[column])
            if actual != expected_value:
                raise AssertionError(f"{when} CSV 的{column}应为 {expected_value}，实际为 {actual}")
    empty = next((row for row in rows if int(row["交易笔数"]) == 0), None)
    if empty is None:
        raise AssertionError(f"{month} 缺少无交易日期样例")
    if any(cents(empty[column]) != 0 for column in ("总支出", "已关联退款", "实际消费", "收入", "到账退款", "净额")):
        raise AssertionError(f"无交易日期未导出零值：{empty}")

    totals = {
        "总支出": sum(cents(row["总支出"]) for row in rows),
        "已关联退款": sum(cents(row["已关联退款"]) for row in rows),
        "实际消费": sum(cents(row["实际消费"]) for row in rows),
        "收入": sum(cents(row["收入"]) for row in rows),
        "到账退款": sum(cents(row["到账退款"]) for row in rows),
        "净额": sum(cents(row["净额"]) for row in rows),
        "交易笔数": sum(int(row["交易笔数"]) for row in rows),
    }
    return totals


def main() -> None:
    today = date.today()
    previous = _previous_month(today)
    previous_month = previous.strftime("%Y-%m")
    current_month = today.strftime("%Y-%m")
    source_day = previous.replace(day=min(5, calendar.monthrange(previous.year, previous.month)[1]))
    refund_day = today.replace(day=1)
    expected_source = {
        source_day.isoformat(): {"总支出": 10000, "已关联退款": 2000, "实际消费": 8000, "收入": 0, "到账退款": 0, "净额": -10000, "交易笔数": 1},
        source_day.replace(day=min(12, calendar.monthrange(previous.year, previous.month)[1])).isoformat(): {
            "总支出": 0, "已关联退款": 0, "实际消费": 0, "收入": 200000, "到账退款": 0, "净额": 200000, "交易笔数": 1,
        },
    }
    expected_current = {
        today.isoformat(): {"总支出": 6000, "已关联退款": 0, "实际消费": 6000, "收入": 1200, "到账退款": 0, "净额": -4800, "交易笔数": 3},
        refund_day.isoformat(): {"总支出": 0, "已关联退款": 0, "实际消费": 0, "收入": 0, "到账退款": 2000, "净额": 2000, "交易笔数": 1},
    }
    if today.day == 1:
        expected_current[today.isoformat()]
        expected_current[today.isoformat()]["到账退款"] = 2000
        expected_current[today.isoformat()]["净额"] = -2800
        expected_current[today.isoformat()]["交易笔数"] = 4
        expected_current.pop(refund_day.isoformat())

    server: subprocess.Popen | None = None
    with tempfile.TemporaryDirectory(
        prefix="pocket-ledger-calendar-", dir=os.environ.get("TMPDIR") or None
    ) as directory:
        work = Path(directory)
        db_path = work / "ledger.sqlite3"
        sample = work / "跨月样例.csv"
        _make_sample_csv(sample, source_day, refund_day, today)
        _run_cli("import", str(sample), "--yes", "--db", str(db_path))
        ledger = Ledger(db_path)
        items = ledger.transactions()
        by_description = {str(item["description"]): item for item in items}
        source_id = int(by_description["跨月拆分购物"]["id"])
        refund_id = int(by_description["购物部分退款"]["id"])
        split_id = int(by_description["今日拆分消费"]["id"])
        ledger.link_refund(refund_id, source_id)
        pending_refund = ledger.register_refund(
            source_id,
            500,
            date=today,
            description="购物待到账退款",
            pending=True,
        )
        _run_cli("split-set", str(split_id), "--db", str(db_path),
                 "--item", "餐饮=35.00", "--item", "日用品=25.00", "--yes")
        _run_cli("bill", "add", "--name", "未来固定账单", "--amount", "999.99",
                 "--cadence", "monthly", "--next-due", today.isoformat(), "--db", str(db_path))

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        server = _start_server(db_path, port)
        base = f"http://127.0.0.1:{port}"
        try:
            page, _ = _request(base, "/spending-calendar")
            html = page.decode("utf-8")
            for marker in ("id=\"month\"", "id=\"previousMonth\"", "id=\"nextMonth\"", "下载逐日汇总 CSV"):
                if marker not in html:
                    raise AssertionError(f"月历网页缺少入口：{marker}")
            for asset in ("/spending-calendar/assets/calendar.js", "/spending-calendar/assets/calendar.css"):
                _request(base, asset)

            previous_data = _json(base, f"/api/spending-calendar?month={previous_month}")
            current_data = _json(base, f"/api/spending-calendar?month={current_month}")
            if previous_data["month"] != previous_month or current_data["month"] != current_month:
                raise AssertionError("月历月份切换未返回指定月份")
            overview = _json(base, f"/api/dashboard?month={previous_month}")["summary"]
            if previous_data["summary"] != overview:
                raise AssertionError("月历月汇总与现有月度概览不一致")
            current_overview = _json(base, f"/api/dashboard?month={current_month}")["summary"]
            if current_data["summary"] != current_overview:
                raise AssertionError("本月月历汇总与现有月度概览不一致")

            previous_days = {row["date"]: row for row in previous_data["days"]}
            current_days = {row["date"]: row for row in current_data["days"]}
            for month_days in (previous_days, current_days):
                if not any(row["transaction_count"] == 0 for row in month_days.values()):
                    raise AssertionError("月历没有保留无交易的空日期")
            empty_date = next(
                row["date"]
                for row in previous_data["days"]
                if row["transaction_count"] == 0
            )
            empty_detail = _json(
                base, f"/api/spending-calendar/{empty_date}/transactions"
            )
            if empty_detail["date"] != empty_date or empty_detail["transactions"]:
                raise AssertionError(f"空白日期明细应为空：{empty_detail}")
            if any(
                empty_detail[key] != 0
                for key in (
                    "expense_cents",
                    "gross_expense_cents",
                    "income_cents",
                    "refund_received_cents",
                    "net_cents",
                    "transaction_count",
                )
            ):
                raise AssertionError(f"空白日期明细金额应为零：{empty_detail}")
            source_row = previous_days[source_day.isoformat()]
            if (source_row["gross_expense_cents"], source_row["refund_cents"],
                    source_row["expense_cents"], source_row["net_cents"], source_row["transaction_count"]) != (10000, 2000, 8000, -10000, 1):
                raise AssertionError(f"跨月原支出汇总错误：{source_row}")

            for row in previous_data["days"] + current_data["days"]:
                expected_net = row["income_cents"] + row["refund_received_cents"] - row["gross_expense_cents"]
                if row["net_cents"] != expected_net:
                    raise AssertionError(f"{row['date']} 日净额应为 {expected_net}，实际为 {row['net_cents']}")

            today_row = current_days[today.isoformat()]
            today_detail = _json(base, f"/api/spending-calendar/{today.isoformat()}/transactions")
            detail_items = today_detail["transactions"]
            if len(detail_items) != today_row["transaction_count"]:
                raise AssertionError("拆分行被重复计入当天交易笔数")
            expected_detail_names = {"今日拆分消费", "今日收入", "购物待到账退款"}
            if refund_day == today:
                expected_detail_names.add("购物部分退款")
            if {item["description"] for item in detail_items} != expected_detail_names:
                raise AssertionError(f"当天交易明细不匹配：{detail_items}")
            pending_items = [item for item in detail_items if item["id"] == pending_refund["id"]]
            if len(pending_items) != 1 or (
                pending_items[0]["kind"], pending_items[0]["status"], pending_items[0]["amount_cents"]
            ) != ("refund_pending", "pending", 500):
                raise AssertionError(f"待退款明细状态或金额错误：{pending_items}")
            if (today_detail["expense_cents"], today_detail["income_cents"],
                    today_detail["refund_received_cents"]) != (
                6000, 1200, expected_current[today.isoformat()]["到账退款"]
            ):
                raise AssertionError(f"待退款不应进入当天现金流：{today_detail}")
            if today_row["net_cents"] != 1200 + expected_current[today.isoformat()]["到账退款"] - 6000:
                raise AssertionError(f"同日收入、支出和到账退款净额错误：{today_row}")
            for item in detail_items:
                detail_page, _ = _request(base, f"/transactions/{item['id']}")
                if item["description"] not in detail_page.decode("utf-8"):
                    raise AssertionError(f"原交易详情页未打开交易 {item['id']}")
            refund_detail_page, _ = _request(base, f"/transactions/{refund_id}")
            if "购物部分退款" not in refund_detail_page.decode("utf-8"):
                raise AssertionError(f"日历退款交易未打开原交易详情页 {refund_id}")

            previous_totals = _assert_csv_month(base, previous_month, expected_source)
            current_totals = _assert_csv_month(base, current_month, expected_current)
            if previous_totals != {
                "总支出": 10000, "已关联退款": 2000, "实际消费": 8000,
                "收入": 200000, "到账退款": 0, "净额": 190000, "交易笔数": 2,
            }:
                raise AssertionError(f"上月 CSV 月合计错误：{previous_totals}")
            if current_totals != {
                "总支出": 6000, "已关联退款": 0, "实际消费": 6000,
                "收入": 1200, "到账退款": 2000, "净额": -2800, "交易笔数": 4,
            }:
                raise AssertionError(f"本月 CSV 月合计错误：{current_totals}")
            print(f"月历冒烟通过：{previous_month}、{current_month}，已核对空白日期明细、待退款现金流排除、拆分、跨月退款、固定账单排除、原交易详情与逐日 CSV。")
        finally:
            _stop_server(server)


if __name__ == "__main__":
    main()
