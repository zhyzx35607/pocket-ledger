"""真实 CLI 与网页年度汇总及 CSV 导出冒烟。"""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
CLI = os.environ.get("POCKET_LEDGER_CLI") or shutil.which("pocket-ledger") or ""


def command(*args: str) -> list[str]:
    return [CLI, *args] if CLI else [sys.executable, "-m", "pocket_ledger", *args]


def run_cli(db: Path, *args: str) -> str:
    env = os.environ.copy()
    cwd = ROOT
    if CLI:
        env.pop("PYTHONPATH", None)
        cwd = db.parent
    else:
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    result = subprocess.run(
        command(*args, "--db", str(db)), cwd=cwd, env=env,
        check=True, text=True, capture_output=True, timeout=30,
    )
    return result.stdout


def request(base: str, path: str) -> tuple[str, str]:
    with urlopen(base + path, timeout=10) as response:
        return response.headers.get("Content-Type", ""), response.read().decode("utf-8-sig")


def read_csv(content: str) -> list[dict[str, str]]:
    return list(csv.DictReader(content.splitlines()))


def start_server(db: Path) -> tuple[subprocess.Popen, str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = os.environ.copy()
    if CLI:
        env.pop("PYTHONPATH", None)
    else:
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    process = subprocess.Popen(
        command("serve", "--db", str(db), "--host", "127.0.0.1", "--port", str(port)),
        cwd=db.parent if CLI else ROOT,
        env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("年度汇总网页服务提前退出")
        try:
            request(base, "/annual-tax-summary")
            return process, base
        except (OSError, URLError):
            time.sleep(0.1)
    stop_server(process)
    raise RuntimeError("年度汇总网页服务未能启动")


def stop_server(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def main() -> None:
    scratch = ROOT / ".tmp"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="annual-summary-", dir=scratch) as directory:
        work = Path(directory)
        db = work / "账本.sqlite3"
        run_cli(db, "transaction", "add", "--date", "2025-02-10", "--description", "年度工资",
                "--amount", "5000.00", "--category", "薪资")
        run_cli(db, "transaction", "add", "--date", "2025-03-11", "--description", "项目劳务",
                "--amount", "800.00", "--category", "劳务")
        run_cli(db, "transaction", "add", "--date", "2025-04-12", "--description", "巷口咖啡",
                "--amount", "-12.50", "--category", "餐饮")
        run_cli(db, "transaction", "add", "--date", "2025-06-20", "--description", "办公显示器",
                "--amount", "-120.00", "--category", "办公")
        run_cli(db, "transaction", "add", "--date", "2026-01-08", "--description", "新年收入",
                "--amount", "300.00", "--category", "薪资")
        split_output = run_cli(
            db, "transaction", "add", "--date", "2024-12-20", "--description", "跨年拆分支出",
            "--amount", "-0.03", "--category", "原分类",
        )
        match = re.search(r"#(\d+)", split_output)
        assert match, split_output
        expense_id = match.group(1)
        run_cli(db, "split-set", expense_id, "--item", "办公=0.01", "--item", "餐饮=0.02", "--yes")
        run_cli(
            db, "transaction", "refund", expense_id,
            "--amount", "0.01", "--date", "2027-01-03",
            "--item", "办公=0.01", "--yes",
        )
        run_cli(
            db, "transaction", "refund", expense_id,
            "--amount", "0.01", "--date", "2027-01-04", "--pending",
            "--item", "餐饮=0.01", "--yes",
        )

        summary = run_cli(db, "annual-summary", "--year", "2025")
        assert "收入合计 5,800.00 元｜支出合计 132.50 元" in summary, summary
        assert "薪资｜收入 5,000.00 元｜支出 0.00 元" in summary, summary
        assert "餐饮｜收入 0.00 元｜支出 12.50 元" in summary, summary
        assert "新年收入" not in summary

        csv_path = work / "筛选明细.csv"
        filtered = run_cli(db, "annual-summary", "--year", "2025", "--category", "餐饮",
                           "--kind", "expense", "--export", str(csv_path))
        assert "收入合计 0.00 元｜支出合计 12.50 元" in filtered, filtered
        rows = read_csv(csv_path.read_text(encoding="utf-8-sig"))
        assert (
            len(rows) == 1 and "巷口咖啡" in rows[0].values()
            and "餐饮" in rows[0].values()
            and any("-12.50" in value for value in rows[0].values())
        ), rows

        split_csv_path = work / "拆分明细.csv"
        split_summary = run_cli(db, "annual-summary", "--year", "2024", "--export", str(split_csv_path))
        assert "收入合计 0.00 元｜支出合计 0.03 元" in split_summary, split_summary
        assert "已退款 0.01 元｜待退款 0.01 元｜实际消费 0.02 元" in split_summary, split_summary
        assert "办公｜收入 0.00 元｜支出 0.01 元" in split_summary, split_summary
        assert "餐饮｜收入 0.00 元｜支出 0.02 元" in split_summary, split_summary
        assert "办公｜收入 0.00 元｜支出 0.01 元｜已退款 0.01 元｜待退款 0.00 元｜实际消费 0.00 元" in split_summary, split_summary
        assert "餐饮｜收入 0.00 元｜支出 0.02 元｜已退款 0.00 元｜待退款 0.01 元｜实际消费 0.02 元" in split_summary, split_summary
        split_rows = read_csv(split_csv_path.read_text(encoding="utf-8-sig"))
        assert {row["分类"]: row["金额（元）"] for row in split_rows} == {"办公": "-0.01", "餐饮": "-0.02"}, split_rows
        assert all(row["交易编号"] == expense_id and row["来源金额（元）"] == "-0.03" for row in split_rows), split_rows
        refund_summary = run_cli(db, "annual-summary", "--year", "2027")
        assert "到账退款 0.01 元｜净现金流 0.01 元" in refund_summary, refund_summary

        process, base = start_server(db)
        try:
            page_type, page = request(base, "/annual-tax-summary")
            assert "年度" in page and "汇总" in page and "text/html" in page_type, page
            _, home = request(base, "/")
            assert "/annual-tax-summary" in home and "年度报税清单" in home, "首页未提供年度汇总导航入口"

            query = urlencode({"year": "2025"})
            api_type, body = request(base, f"/api/annual-tax-summary?{query}")
            annual = json.loads(body)
            assert "json" in api_type and annual["income_cents"] == 580000
            assert annual["expense_cents"] == 13250
            assert {item["category"] for item in annual["categories"]} == {"薪资", "劳务", "餐饮", "办公"}
            api_type, body = request(
                base, "/api/annual-tax-summary?" + urlencode(
                    {"year": "2025", "category": "餐饮", "kind": "expense"}
                ),
            )
            filtered_api = json.loads(body)
            assert "json" in api_type and len(filtered_api["transactions"]) == 1
            assert filtered_api["transactions"][0]["description"] == "巷口咖啡"

            csv_type, web_csv = request(
                base, "/annual-tax-summary.csv?" + urlencode(
                    {"year": "2025", "category": "餐饮", "kind": "expense"}
                ),
            )
            web_rows = read_csv(web_csv)
            assert "csv" in csv_type and len(web_rows) == 1
            assert (
                "巷口咖啡" in web_rows[0].values() and "餐饮" in web_rows[0].values()
                and any("-12.50" in value for value in web_rows[0].values())
            ), web_rows

            _, body = request(base, "/api/annual-tax-summary?year=2024")
            split_annual = json.loads(body)
            assert (
                split_annual["expense_cents"], split_annual["linked_refund_cents"],
                split_annual["pending_refund_cents"], split_annual["net_expense_cents"],
            ) == (3, 1, 1, 2), split_annual
            assert {item["category"]: item["expense_cents"] for item in split_annual["categories"]} == {"办公": 1, "餐饮": 2}
            assert {item["category"]: item["amount_cents"] for item in split_annual["transactions"]} == {"办公": -1, "餐饮": -2}
            assert all(item["id"] == int(expense_id) and item["source_amount_cents"] == -3 for item in split_annual["transactions"])
            _, split_web_csv = request(base, "/annual-tax-summary.csv?year=2024")
            assert read_csv(split_web_csv) == split_rows
            _, body = request(base, "/api/annual-tax-summary?year=2027")
            refund_annual = json.loads(body)
            assert refund_annual["refund_cents"] == refund_annual["net_cents"] == 1, refund_annual
            assert {item["kind"] for item in refund_annual["transactions"]} == {"refund", "refund_pending"}
        finally:
            stop_server(process)

    print("年度汇总冒烟通过：年度收支、餐饮筛选、拆分来源金额与 CLI/网页 CSV 一致；跨年到账及待退款归属正确。")


if __name__ == "__main__":
    main()
