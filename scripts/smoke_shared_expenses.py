#!/usr/bin/env python3
"""用真实本地网页应用验证聚餐和旅行活动的分摊与结算。"""

from __future__ import annotations

import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
MEMBER_NAMES = ["安安", "贝贝", "晨晨", "冬冬"]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def get_json(base: str, path: str) -> dict:
    with urlopen(base + path, timeout=4) as response:
        return json.load(response)


def send_json(base: str, path: str, payload: dict, method: str = "POST") -> dict:
    request = Request(
        base + path,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method=method,
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=4) as response:
        return json.load(response)


def get_text(base: str, path: str) -> str:
    with urlopen(base + path, timeout=4) as response:
        return response.read().decode("utf-8")


def start_app(db_path: Path) -> tuple[subprocess.Popen, str]:
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        [
            sys.executable, "-m", "pocket_ledger", "serve",
            "--host", "127.0.0.1", "--port", str(port), "--db", str(db_path),
        ],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if process.poll() is not None:
            detail = process.stderr.read() if process.stderr else ""
            raise AssertionError(f"网页应用未能启动：{detail}")
        try:
            with urlopen(base + "/", timeout=1):
                return process, base
        except (URLError, TimeoutError):
            time.sleep(0.1)
    stop_app(process)
    raise AssertionError("等待网页应用启动超时")


def stop_app(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3)


def settle_all(base: str, activity: dict) -> dict:
    activity_id = str(activity["id"])
    for _ in range(12):
        if not activity["transfers"]:
            break
        transfer = activity["transfers"][0]
        result = send_json(
            base,
            f"/api/shared-expenses/{activity_id}/transfers/{transfer['id']}/settle",
            {},
        )
        activity = result["activity"]
        require(activity["net_total_cents"] == 0, "每次标记结清后，成员净额总和仍须为零")
    require(not activity["transfers"], "转账建议应全部完成")
    require(activity["all_settled"], "活动应显示全部结清")
    require(all(row["net_cents"] == 0 for row in activity["balances"]), "结清后每位成员净额应为零")
    return activity


def ledger_snapshot(base: str, transaction_id: int) -> dict:
    return {
        "transactions": get_json(base, "/api/transactions"),
        "transaction": get_json(base, f"/api/transactions/{transaction_id}"),
        "report": get_json(base, "/api/report?month=2026-12"),
    }


def check_activity(activity: dict, expected_net: dict[str, int]) -> None:
    members = {member["name"]: member["id"] for member in activity["members"]}
    require(len(members) == 4 and set(members) == set(MEMBER_NAMES), "活动成员列表不正确")
    require(activity["net_total_cents"] == 0, "成员净额总和必须为零分")
    balances = {row["member_name"]: row for row in activity["balances"]}
    require({name: balances[name]["net_cents"] for name in MEMBER_NAMES} == expected_net,
            "成员净额与预期不一致")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix=".smoke-shared-expenses-", dir=ROOT) as temp:
        db_path = Path(temp) / "本地账本.sqlite3"
        app, base = start_app(db_path)
        try:
            # 页面、脚本和样式均通过真实服务提供。
            home_page = get_text(base, "/")
            page = get_text(base, "/shared-expenses")
            javascript = get_text(base, "/shared-expenses/assets/app.js")
            stylesheet = get_text(base, "/shared-expenses/assets/style.css")
            require('href="/shared-expenses"' in home_page and "聚餐旅行结算" in home_page,
                    "主账本首页没有活动账单导航入口")
            require("聚餐与旅行结算" in page and 'id="share-text"' in page,
                    "活动页面或分享文本区域没有提供")
            require("current.share_text" in javascript and "share-text" in javascript,
                    "页面没有绑定服务生成的分享文本")
            require(".activity-list" in stylesheet, "活动页面样式资源没有提供")

            # 建立一笔个人账本哨兵交易及已有分类拆分，之后逐字比较快照。
            personal = send_json(base, "/api/transactions", {
                "date": "2026-12-09", "description": "个人账本哨兵",
                "amount": "-12.34", "category": "餐饮",
            })["transaction"]
            transaction_id = int(personal["id"])
            send_json(base, f"/api/transactions/{transaction_id}/splits", {
                "splits": [
                    {"category": "午餐", "amount_cents": 700, "note": "保持不变"},
                    {"category": "饮料", "amount_cents": 534, "note": "保持不变"},
                ],
            })
            before_ledger = ledger_snapshot(base, transaction_id)

            created = send_json(base, "/api/shared-expenses", {
                "name": "周末聚餐与旅行", "member_names": MEMBER_NAMES[:3], "currency": "CNY",
            })["activity"]
            activity_id = str(created["id"])
            added = send_json(base, f"/api/shared-expenses/{activity_id}/members", {
                "name": MEMBER_NAMES[3],
            })["activity"]
            members = {member["name"]: member["id"] for member in added["members"]}
            anna, beibei, chen, dong = (members[name] for name in MEMBER_NAMES)

            first = send_json(base, f"/api/shared-expenses/{activity_id}/expenses", {
                "title": "民宿", "payer_id": anna, "amount_cents": 10001,
                "split_mode": "equal", "participants": list(members.values()),
            })["activity"]["expenses"][-1]
            send_json(base, f"/api/shared-expenses/{activity_id}/expenses", {
                "title": "晚餐", "payer_id": beibei, "amount_cents": 750,
                "split_mode": "custom",
                "shares": {anna: 100, beibei: 200, chen: 250, dong: 200},
            })
            current = send_json(base, f"/api/shared-expenses/{activity_id}/expenses", {
                "title": "门票", "payer_id": chen, "amount_cents": 367,
                "split_mode": "equal", "participants": list(members.values()),
            })["activity"]

            check_activity(current, {"安安": 7308, "贝贝": -2042, "晨晨": -2475, "冬冬": -2791})
            expenses = {expense["title"]: expense for expense in current["expenses"]}
            require(expenses["民宿"]["shares"] == {anna: 2501, beibei: 2500, chen: 2500, dong: 2500},
                    "100.01 元等额分摊没有准确分配到分")
            require(expenses["门票"]["shares"] == {anna: 92, beibei: 92, chen: 92, dong: 91},
                    "3.67 元等额分摊的余分不正确")
            require(sum(expense["amount_cents"] for expense in current["expenses"]) == 11118,
                    "三笔活动开销合计不正确")
            initial_transfers = [
                (row["from_name"], row["to_name"], row["amount_cents"])
                for row in current["transfers"]
            ]
            require(initial_transfers == [
                ("贝贝", "安安", 2042), ("晨晨", "安安", 2475), ("冬冬", "安安", 2791),
            ], "初始转账建议或金额不正确")

            # 先完成原账单，再把 100.01 改为 100.02，旧结清记录必须清空并重算建议。
            settled_before_edit = settle_all(base, current)
            require(len(settled_before_edit["settled_transfers"]) == 3,
                    "原账单的三笔转账没有逐笔结清")
            edited = send_json(base, f"/api/shared-expenses/{activity_id}/expenses", {
                "expense_id": first["id"], "title": "民宿", "payer_id": anna,
                "amount_cents": 10002, "split_mode": "equal",
                "participants": list(members.values()),
            })
            current = edited["activity"]
            require(current["settled_transfers"] == [], "修改垫付后旧结清记录应清空")
            require(not current["all_settled"], "修改垫付后活动应重新显示待结清状态")
            check_activity(current, {"安安": 7309, "贝贝": -2043, "晨晨": -2475, "冬冬": -2791})
            updated_expense = next(item for item in current["expenses"] if item["id"] == first["id"])
            require(updated_expense["amount_cents"] == 10002 and
                    updated_expense["shares"] == {anna: 2501, beibei: 2501, chen: 2500, dong: 2500},
                    "修改至 100.02 元后等额分摊没有重新计算到分")
            edited_transfers = [
                (row["from_name"], row["to_name"], row["amount_cents"])
                for row in current["transfers"]
            ]
            require(edited_transfers == [
                ("贝贝", "安安", 2043), ("晨晨", "安安", 2475), ("冬冬", "安安", 2791),
            ], "改价后转账建议未按新金额重算")

            settled = settle_all(base, current)
            require(len(settled["settled_transfers"]) == 3, "改价后的三笔转账没有全部结清")
            final_detail = get_json(base, f"/api/shared-expenses/{activity_id}")
            require(final_detail["activity"]["id"] == activity_id, "活动详情接口没有返回刚才的活动")
            require("全部结清" in final_detail["share_text"] and "已结清" in final_detail["share_text"],
                    "分享文本没有反映最终结清状态")
            for transfer_text in (
                "贝贝 转给 安安 20.43 元（已结清）",
                "晨晨 转给 安安 24.75 元（已结清）",
                "冬冬 转给 安安 27.91 元（已结清）",
            ):
                require(transfer_text in final_detail["share_text"],
                        f"分享文本没有显示最新结清金额：{transfer_text}")
            final_share_text = final_detail["share_text"]
        finally:
            stop_app(app)

        # 重启同一 SQLite 数据库，确认活动、最终结清记录和个人账本都持久化。
        app, base = start_app(db_path)
        try:
            persisted = get_json(base, f"/api/shared-expenses/{activity_id}")
            activity = persisted["activity"]
            require(activity["all_settled"] and activity["transfers"] == [],
                    "重启后活动应保持全部结清")
            require(len(activity["settled_transfers"]) == 3 and
                    all(row["net_cents"] == 0 for row in activity["balances"]),
                    "重启后结清记录或成员净额没有持久化")
            require(persisted["share_text"] == final_share_text, "重启后的分享文本没有保持不变")
            after_ledger = ledger_snapshot(base, transaction_id)
            require(after_ledger == before_ledger, "共享活动改动了个人交易、拆分或分类统计")
            listed = get_json(base, "/api/shared-expenses")["activities"]
            require(any(item["id"] == activity_id and item["all_settled"] for item in listed),
                    "重启后活动列表未保留已结清活动")
            require("全部结清" in persisted["share_text"], "分享文本与活动页面最终状态不一致")
        finally:
            stop_app(app)

    print("通过：真实网页/API、四人三笔开销、分摊到分、改价重算、结清、重启持久化及个人账本隔离均正常。")


if __name__ == "__main__":
    main()
