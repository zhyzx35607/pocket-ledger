#!/usr/bin/env python3
"""通过真实账本网页验收退款导入、关联、统计、解除、重启和导出。"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import atexit
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SAMPLE = ROOT / "examples" / "refund_example.csv"
EVIDENCE = ROOT / "artifacts" / "refunds"
DB_PATH = EVIDENCE / "smoke-ledger.sqlite3"


def cleanup_database() -> None:
    for suffix in ("", "-shm", "-wal", "-journal"):
        Path(str(DB_PATH) + suffix).unlink(missing_ok=True)


def request(base: str, path: str, method: str = "GET", payload: object | None = None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=4) as response:
            return response.status, response.read(), response.headers
    except HTTPError as error:
        return error.code, error.read(), error.headers


def api(base: str, path: str, method: str = "GET", payload: object | None = None) -> dict:
    status, body, _ = request(base, path, method, payload)
    result = json.loads(body) if body else {}
    if status >= 400:
        raise AssertionError(f"{method} {path} 返回 {status}：{result}")
    return result


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def start_server(db_path: Path, port: int) -> subprocess.Popen:
    # 与 README 的 pocket-ledger serve 命令一致；未安装入口时使用 README 同样支持的模块启动方式。
    executable = shutil.which("pocket-ledger")
    command = ([executable, "serve"] if executable else [sys.executable, "-m", "pocket_ledger", "serve"])
    command += ["--db", str(db_path), "--host", "127.0.0.1", "--port", str(port)]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait_ready(process: subprocess.Popen, base: str) -> None:
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError("pocket-ledger serve 提前退出")
        try:
            status, _, _ = request(base, "/")
            if status == 200:
                return
        except OSError:
            pass
        time.sleep(0.1)
    raise AssertionError("pocket-ledger serve 未能启动")


def stop_server(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def save_json(name: str, value: dict) -> None:
    (EVIDENCE / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def summary(base: str, month: str) -> dict:
    return api(base, f"/api/summary?month={month}")


def cents(summary_data: dict, section: str, key: str) -> int:
    return int(summary_data[section][key])


def main() -> None:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    atexit.register(cleanup_database)
    db_path = DB_PATH
    cleanup_database()

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    process = start_server(db_path, port)
    try:
        wait_ready(process, base)
        status, page, _ = request(base, "/")
        check(status == 200 and "口袋账本" in page.decode("utf-8"), "真实账本首页没有加载")
        (EVIDENCE / "首页.html").write_bytes(page)

        status, page, _ = request(base, "/refund-links")
        page_text = page.decode("utf-8")
        check(status == 200 and "退款关联" in page_text and "transactions-body" in page_text,
              "退款关联网页或交易列表没有加载")
        (EVIDENCE / "退款关联页.html").write_bytes(page)
        for asset in ("refund-links-ui.js", "refund-links-ui.css"):
            status, body, _ = request(base, f"/static/{asset}")
            check(status == 200, f"退款关联页面资源 {asset} 没有加载")
            if asset.endswith(".js"):
                script_text = body.decode("utf-8")
                check("搜索并关联原支出" in script_text and "解除关联" in script_text,
                      "页面脚本未接入关联和解除操作")
            (EVIDENCE / asset).write_bytes(body)

        imported = api(base, "/api/import", "POST", {"csv": SAMPLE.read_text(encoding="utf-8")})
        check(imported.get("imported") == 7, f"示例账单应导入 7 笔，实际为 {imported}")
        all_transactions = api(base, "/api/transactions").get("transactions", [])
        by_description = {item["description"]: item for item in all_transactions}
        source = by_description["咖啡机"]
        first_refund = by_description["咖啡机部分退款"]
        second_refund = by_description["咖啡机第二次退款"]
        check(source["kind"] == "expense" and source["amount_cents"] == 120000, "原支出金额或类型不正确")
        check(first_refund["kind"] == second_refund["kind"] == "refund", "部分退款没有作为退款导入")

        before_jan = summary(base, "2026-01")
        before_feb = summary(base, "2026-02")
        check(before_jan["consumption"] == {
            "gross_expense_cents": 150000, "refund_cents": 0, "net_expense_cents": 150000,
        }, "关联前的一月消费统计不正确")
        check(before_jan["cashflow"] == {
            "income_cents": 500000, "refund_cents": 20000,
            "expense_cents": 150000, "net_cents": 370000,
        }, "一月现金流没有把退款和普通收入分开")
        save_json("关联前一月.json", before_jan)

        for refund in (first_refund, second_refund):
            api(base, "/api/refund-links", "POST", {
                "refund_id": refund["id"], "expense_id": source["id"],
            })

        jan = summary(base, "2026-01")
        feb = summary(base, "2026-02")
        check(jan["consumption"] == {
            "gross_expense_cents": 150000, "refund_cents": 50000, "net_expense_cents": 100000,
        }, "两次部分退款没有按原支出月份扣减消费")
        check(jan["categories"] == [
            {"category": "家电", "gross_expense_cents": 120000, "refund_cents": 50000, "net_expense_cents": 70000},
            {"category": "食品", "gross_expense_cents": 30000, "refund_cents": 0, "net_expense_cents": 30000},
        ], "一月分类净支出不正确")
        check(jan["cashflow"] == before_jan["cashflow"], "关联退款改变了一月实际现金流")
        check(feb["cashflow"] == {
            "income_cents": 400000, "refund_cents": 30000,
            "expense_cents": 50000, "net_cents": 380000,
        }, "二月现金流没有按退款到账日期计算")
        check(feb["consumption"] == {
            "gross_expense_cents": 50000, "refund_cents": 0, "net_expense_cents": 50000,
        }, "跨月退款被重复扣减了二月消费")
        save_json("关联后一月.json", jan)
        save_json("关联后二月.json", feb)

        linked = api(base, "/api/transactions").get("transactions", [])
        linked_by_id = {str(item["id"]): item for item in linked}
        check(linked_by_id[str(first_refund["id"])]["linked_expense_id"] == source["id"], "第一笔退款详情未显示原支出")
        check(linked_by_id[str(second_refund["id"])]["linked_expense_id"] == source["id"], "第二笔退款没有关联到同一支出")
        check(source["amount_cents"] - first_refund["amount_cents"] - second_refund["amount_cents"] == 70000,
              "原始金额减两次退款后应剩余 700 元")

        candidates = api(base, f"/api/candidates?refund_id={first_refund['id']}&q={quote('咖啡机')}").get("candidates", [])
        coffee = next(item for item in candidates if str(item["id"]) == str(source["id"]))
        check(coffee["linked_refund_cents"] == 50000 and coffee["remaining_cents"] == 70000,
              "原支出候选没有显示累计退款和剩余净支出")

        for label, transaction in (("退款详情.html", first_refund), ("原支出详情.html", source)):
            status, detail, _ = request(base, f"/transactions/{transaction['id']}")
            detail_text = detail.decode("utf-8")
            check(status == 200 and "解除关联" in detail_text, f"{label}没有显示实际关联操作")
            if transaction["kind"] == "expense":
                check("累计退款 ¥500.00" in detail_text and "实际支出 ¥700.00" in detail_text,
                      "原支出详情没有显示累计退款和实际净支出")
            (EVIDENCE / label).write_bytes(detail)
        refund_detail = api(base, f"/api/transactions/{first_refund['id']}")
        check(refund_detail.get("linked_expense_id", refund_detail.get("transaction", {}).get("linked_expense_id")) == source["id"],
              "退款详情 API 没有回显关联关系")
        expense_detail = api(base, f"/api/transactions/{source['id']}").get("transaction", {})
        check(expense_detail.get("linked_refund_cents") == 50000 and expense_detail.get("net_expense_cents") == 70000,
              "原支出详情 API 没有回显累计退款和实际净支出")

        api(base, f"/api/refund-links?refund_id={first_refund['id']}", "DELETE")
        unlinked = summary(base, "2026-01")
        check(unlinked["consumption"]["refund_cents"] == 30000 and unlinked["consumption"]["net_expense_cents"] == 120000,
              "解除关联后没有恢复一月消费")
        check(unlinked["cashflow"] == before_jan["cashflow"], "解除关联时现金流不应变化")
        unlinked_by_id = {str(item["id"]): item for item in api(base, "/api/transactions").get("transactions", [])}
        check(unlinked_by_id[str(first_refund["id"])]["linked_expense_id"] is None, "解除后交易仍保留关联")
        api(base, "/api/refund-links", "POST", {"refund_id": first_refund["id"], "expense_id": source["id"]})
    finally:
        stop_server(process)

    process = start_server(db_path, port)
    try:
        wait_ready(process, base)
        persisted = api(base, "/api/transactions").get("transactions", [])
        persisted_by_id = {str(item["id"]): item for item in persisted}
        check(persisted_by_id[str(first_refund["id"])]["linked_expense_id"] == source["id"], "重启后第一次退款关联丢失")
        check(persisted_by_id[str(second_refund["id"])]["linked_expense_id"] == source["id"], "重启后第二次退款关联丢失")
        final_jan = summary(base, "2026-01")
        check(final_jan["consumption"]["net_expense_cents"] == 100000, "重启后净支出没有保持 1,000 元")
        status, exported, _ = request(base, "/api/export.csv")
        export_text = exported.decode("utf-8-sig")
        check(status == 200 and "关联原支出" in export_text, "CSV 导出没有包含退款关联")
        (EVIDENCE / "退款账本导出.csv").write_bytes(exported)
        save_json("重启后一月.json", final_jan)
    finally:
        stop_server(process)

    cleanup_database()
    (EVIDENCE / "验收记录.md").write_text(
        """# 退款关联网页验收\n\n"""
        "使用 README 中的 `pocket-ledger serve --db ...` 启动真实网页服务，并导入 `examples/refund_example.csv`。\n\n"
        "一月咖啡机原支出为 1,200 元；一月和二月分别到账 200 元、300 元退款。两笔都关联后，一月家电净支出为 700 元、一月总消费净额为 1,000 元；二月现金流仍显示 300 元退款，二月消费仍为 500 元。解除第一笔关联后，一月退款抵扣回到 300 元，净消费恢复至 1,200 元；重新关联并重启后关系仍保留。\n\n"
        "验收材料包含关联前后月度汇总、真实交易详情 HTML 和退款账本 CSV 导出。金额数据均为原创示例账单。\n",
        encoding="utf-8",
    )
    print("真实主账本退款网页冒烟通过；页面、汇总和 CSV 已保存到 artifacts/refunds/")


if __name__ == "__main__":
    main()
