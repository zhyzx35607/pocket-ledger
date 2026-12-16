#!/usr/bin/env python3
"""通过真实交易入口验证拆分、退款、重启读取与撤销。"""

from __future__ import annotations

import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pocket_ledger.account_transfers.service import Ledger  # noqa: E402


MONTH = "2026-12"
TRANSACTION_CENTS = 12000
OPENING_BALANCE_CENTS = 50000
REFUND_CENTS = 1500
SPLITS = [
    {"category": "食品", "amount_cents": 7000, "note": "蔬菜水果与牛奶"},
    {"category": "日用品", "amount_cents": 3000, "note": "清洁用品"},
    {"category": "个护用品", "amount_cents": 2000, "note": "洗护用品"},
]
EDITED_SPLITS = [
    {"category": "食品", "amount_cents": 6000, "note": "核对小票后的食品金额"},
    {"category": "日用品", "amount_cents": 4000, "note": "补记清洁用品"},
    {"category": "个护用品", "amount_cents": 2000, "note": "洗护用品"},
]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def request_json(base: str, path: str, payload: dict | None = None,
                 method: str | None = None) -> dict:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request = Request(
        base + path,
        data=body,
        method=method or ("POST" if payload is not None else "GET"),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=5) as response:
        return json.load(response)


def require_bad_request(base: str, path: str, payload: dict) -> None:
    try:
        request_json(base, path, payload)
    except HTTPError as error:
        require(error.code == 400, f"无效录入应返回 400，实际为 {error.code}")
        return
    raise AssertionError("金额拆分合计不符时，录入接口应拒绝请求")


def start_server(db_path: Path) -> tuple[subprocess.Popen, str]:
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        [sys.executable, "-m", "pocket_ledger", "serve", "--host", "127.0.0.1",
         "--port", str(port), "--db", str(db_path)],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            detail = process.stderr.read() if process.stderr else ""
            raise AssertionError(f"账本服务未能启动：{detail}")
        try:
            with urlopen(base + "/", timeout=1):
                return process, base
        except (URLError, TimeoutError):
            time.sleep(0.1)
    stop_server(process)
    raise AssertionError("等待账本服务启动超时")


def stop_server(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3)


def report(base: str) -> dict:
    return request_json(base, f"/api/report?month={MONTH}")


def check_state(base: str, transaction_id: int, account_id: int,
                splits: list[dict], refund_id: int | None = None) -> dict:
    detail = request_json(base, f"/api/transactions/{transaction_id}")
    monthly_report = report(base)
    dashboard = request_json(base, f"/api/dashboard?month={MONTH}")
    account = next(item for item in request_json(base, "/api/accounts")["accounts"]
                   if item["id"] == account_id)
    refunded = REFUND_CENTS if refund_id is not None else 0
    expected_categories = ({item["category"]: item["amount_cents"] for item in splits}
                           if splits else {"未分类": TRANSACTION_CENTS})
    require(detail["transaction"]["signed_amount_cents"] == -TRANSACTION_CENTS,
            "拆分操作改变了原始交易金额")
    actual_splits = [{key: row[key] for key in ("category", "amount_cents", "note")}
                     for row in detail["splits"]]
    require(actual_splits == splits, "拆分金额、分类或说明未正确保存")
    require(detail["remaining_cents"] == (0 if splits else TRANSACTION_CENTS),
            "尚未分配金额不正确")
    require(monthly_report["monthly_total_cents"] == TRANSACTION_CENTS,
            "拆分或退款改变了原始月支出总额")
    require(monthly_report["category_totals"] == expected_categories,
            "分类统计未按当前拆分金额计算")
    require(sum(monthly_report["category_totals"].values()) == TRANSACTION_CENTS,
            "分类合计与原始交易金额不一致")
    with urlopen(f"{base}/transactions/{transaction_id}", timeout=5) as response:
        detail_page = response.read().decode("utf-8")
    require("分类明细" in detail_page and "¥120.00" in detail_page
            and 'id="split-total"' in detail_page
            and 'id="split-status" role="status"' in detail_page
            and "金额匹配，可保存" in detail_page,
            "交易详情页未显示分类明细、拆分合计和金额匹配状态")
    for split in splits:
        expected_row = (
            f'class="split-category" value="{split["category"]}" required></label>'
            f'<label>金额（元）<input class="split-amount" type="number" min="0.01" '
            f'step="0.01" value="{split["amount_cents"] / 100:.2f}" required>'
        )
        require(expected_row in detail_page,
                f"交易详情页未正确展示{split['category']}的拆分金额")
    expected_balance = OPENING_BALANCE_CENTS - TRANSACTION_CENTS + refunded
    require(account["current_balance_cents"] == expected_balance,
            "账户余额出现拆分或退款重复计数")
    expected_cashflow = {"income_cents": 0, "refund_cents": refunded,
                         "expense_cents": TRANSACTION_CENTS,
                         "net_cents": refunded - TRANSACTION_CENTS}
    require(dashboard["summary"]["cashflow"] == expected_cashflow,
            "月度现金流重复计算了拆分或退款")
    require(dashboard["summary"]["consumption"] == {
        "gross_expense_cents": TRANSACTION_CENTS, "refund_cents": refunded,
        "pending_refund_cents": 0,
        "net_expense_cents": TRANSACTION_CENTS - refunded,
    }, "月度净消费未正确抵扣关联退款")
    transactions = dashboard["transactions"]
    require(len(transactions) == (2 if refund_id is not None else 1),
            "拆分产生了额外交易记录")
    original = next(item for item in transactions if item["id"] == transaction_id)
    require(original["amount_cents"] == -TRANSACTION_CENTS,
            "交易列表未保留原始总额")
    refund_detail = detail["refund_detail"]
    require(refund_detail["linked_refund_cents"] == refunded,
            "关联退款金额出现遗漏或重复")
    require(refund_detail["remaining_net_expense_cents"] == TRANSACTION_CENTS - refunded,
            "退款后的剩余净支出不正确")
    linked_ids = [item["id"] for item in refund_detail["linked_refunds"]]
    require(linked_ids == ([refund_id] if refund_id is not None else []),
            "原有退款关联未保留")
    if refund_id is not None:
        require("已关联 1 笔退款" in detail_page and "¥15.00" in detail_page
                and "按拆分金额比例" in detail_page and "现金流一次" in detail_page,
                "详情页未说明当前关联退款的分类与现金流口径")
    return {
        "原交易金额_分": original["amount_cents"],
        "分类支出合计_分": monthly_report["category_totals"],
        "账户余额_分": account["current_balance_cents"],
        "月度现金流": dashboard["summary"]["cashflow"],
        "月度消费": dashboard["summary"]["consumption"],
        "交易笔数": len(transactions),
        "关联退款笔数": len(linked_ids),
    }


def main() -> None:
    results = {}
    with tempfile.TemporaryDirectory(prefix=".smoke-transaction-splits-", dir=ROOT) as folder:
        db_path = Path(folder) / "ledger.sqlite3"
        process, base = start_server(db_path)
        try:
            with urlopen(base + "/", timeout=5) as response:
                entry_page = response.read().decode("utf-8")
            require('class="transaction-splits"' in entry_page
                    and "按分类拆分" in entry_page and "添加分类" in entry_page
                    and 'output id="transactionSplitTotal"' in entry_page
                    and 'id="transactionSplitStatus" role="status"' in entry_page
                    and "拆分金额与交易金额一致，可以保存。" in entry_page,
                    "交易录入页未显示实时拆分合计和金额匹配状态")
            account = request_json(base, "/api/accounts", {
                "name": "拆分验收账户", "opening_balance": "500.00",
            })["account"]
            account_id = int(account["id"])
            require_bad_request(base, "/api/transactions", {
                "date": f"{MONTH}-12",
                "description": "空拆分不应保存",
                "amount": "-120.00",
                "category": "未分类",
                "account_id": account_id,
                "splits": [],
            })
            require_bad_request(base, "/api/transactions", {
                "date": f"{MONTH}-12",
                "description": "无效拆分不应保存",
                "amount": "-120.00",
                "category": "未分类",
                "account_id": account_id,
                "splits": [
                    {"category": "食品", "amount_cents": 7000},
                    {"category": "日用品", "amount_cents": 4999},
                ],
            })
            empty_dashboard = request_json(base, f"/api/dashboard?month={MONTH}")
            require(not empty_dashboard["transactions"], "无效拆分留下了交易记录")
            empty_report = report(base)
            require(empty_report["monthly_total_cents"] == 0
                    and not empty_report["category_totals"], "无效拆分影响了月度统计")
            account = next(item for item in request_json(base, "/api/accounts")["accounts"]
                           if item["id"] == account_id)
            require(account["current_balance_cents"] == OPENING_BALANCE_CENTS,
                    "无效拆分影响了账户余额")
            created = request_json(base, "/api/transactions", {
                "date": f"{MONTH}-12",
                "description": "混合消费拆分冒烟",
                "amount": "-120.00",
                "category": "未分类",
                "account_id": account_id,
                "splits": SPLITS,
            })
            transaction_id = int(created["transaction"]["id"])
            results["录入时拆分为70_30_20元"] = check_state(
                base, transaction_id, account_id, SPLITS)

            ledger = Ledger(db_path)
            refund = ledger.add_transaction(
                f"{MONTH}-13", "关联退款验收", REFUND_CENTS,
                "退款", account_id, kind="refund",
            )
            refund_id = int(refund["id"])
            ledger.link_refund(refund_id, transaction_id)
            results["关联15元退款"] = check_state(
                base, transaction_id, account_id, SPLITS, refund_id)
            request_json(base, f"/api/transactions/{transaction_id}/splits", {
                "splits": EDITED_SPLITS,
            })
            results["重新编辑为60_40_20元"] = check_state(
                base, transaction_id, account_id, EDITED_SPLITS, refund_id)
            stop_server(process)
            process, base = start_server(db_path)
            results["重启读取"] = check_state(
                base, transaction_id, account_id, EDITED_SPLITS, refund_id)
            request_json(base, f"/api/transactions/{transaction_id}/splits", method="DELETE")
            results["取消拆分"] = check_state(
                base, transaction_id, account_id, [], refund_id)
        finally:
            stop_server(process)

    print(json.dumps(results, ensure_ascii=False, indent=2))
    print("通过：120 元真实交易拆为 70、30、20 元，余额与现金流保持正确；退款、编辑、重启和取消拆分均已核对。")


if __name__ == "__main__":
    main()
