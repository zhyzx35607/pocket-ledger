#!/usr/bin/env python3
"""启动真实网页应用，检查储蓄目标管理、账户转入和重启恢复。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]


def request(
    base: str, path: str, payload: dict | None = None, method: str | None = None,
) -> dict | str:
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = Request(
        base + path,
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
        method=method,
    )
    try:
        with urlopen(req, timeout=3) as response:
            body = response.read().decode("utf-8")
            return json.loads(body) if "application/json" in response.headers.get("Content-Type", "") else body
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise AssertionError(f"{path} 返回 HTTP {error.code}: {detail}") from error


def start_app(db_path: Path) -> tuple[subprocess.Popen, str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    process = subprocess.Popen(
        [sys.executable, "-m", "pocket_ledger", "serve", "--host", "127.0.0.1",
         "--port", str(port), "--db", str(db_path)],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )
    for _ in range(100):
        if process.poll() is not None:
            detail = process.stderr.read() if process.stderr else ""
            raise AssertionError(f"网页应用未能启动：{detail}")
        try:
            request(base, "/savings-goals")
            return process, base
        except (OSError, URLError):
            time.sleep(0.1)
    stop_app(process)
    raise AssertionError("等待储蓄目标页面启动超时")


def stop_app(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def home_goal_state(base: str, goal_id: int) -> dict:
    homepage = request(base, "/")
    assert isinstance(homepage, str)
    assert '<section class="panel" aria-label="储蓄目标进度">' in homepage
    assert 'id="savingsGoals"' in homepage
    assert "function drawSavingsGoals(goals)" in homepage
    assert "api('/api/savings-goals')" in homepage
    assert "money(saved / 100)" in homepage and "percent.toFixed(1)" in homepage
    data = request(base, "/api/savings-goals")
    assert isinstance(data, dict)
    return next(goal for goal in data["goals"] if goal["id"] == goal_id)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="smoke-savings-") as folder:
        db_path = Path(folder) / "ledger.sqlite3"
        process, base = start_app(db_path)
        try:
            homepage = request(base, "/")
            assert isinstance(homepage, str)
            assert 'href="/savings-goals"' in homepage and "管理储蓄目标" in homepage
            page = request(base, "/savings-goals")
            assert isinstance(page, str) and 'id="goal-form"' in page
            assert 'id="saved-total"' in page and 'id="progress-percent"' in page
            page_script = request(base, "/savings-goals/assets/app.js")
            assert isinstance(page_script, str) and "/api/savings-goals" in page_script
            source_account = request(base, "/api/accounts", {
                "name": "转出账户冒烟", "opening_balance": "500.00",
            })
            savings_account = request(base, "/api/accounts", {
                "name": "旅行储蓄冒烟", "opening_balance": "100.00",
            })
            assert isinstance(source_account, dict) and isinstance(savings_account, dict)
            source_account_id = source_account["account"]["id"]
            savings_account_id = savings_account["account"]["id"]
            created = request(base, "/api/savings-goals", {
                "name": "临时基金冒烟", "target_amount_cents": 100000,
                "target_date": "2027-05-31", "account_id": savings_account_id,
            })
            assert isinstance(created, dict)
            goal_id = created["goal"]["id"]
            assert created["goal"]["account_id"] == savings_account_id
            assert created["goal"]["saved_amount_cents"] == 10000
            initial_home_goal = home_goal_state(base, goal_id)
            assert initial_home_goal["saved_amount_cents"] == 10000
            assert initial_home_goal["target_amount_cents"] == 100000
            assert initial_home_goal["progress_percent"] == 10
            edited = request(base, f"/api/savings-goals/{goal_id}", {
                "name": "旅行基金冒烟", "target_amount_cents": 100000,
                "target_date": "2027-06-30", "account_id": savings_account_id,
            }, method="PATCH")
            assert edited["goal"]["name"] == "旅行基金冒烟"
            assert edited["goal"]["target_amount_cents"] == 100000
            assert edited["goal"]["target_date"] == "2027-06-30"
            assert edited["goal"]["account_id"] == savings_account_id
            assert edited["goal"]["account_name"] == "旅行储蓄冒烟"
            assert edited["goal"]["saved_amount_cents"] == 10000
            assert edited["goal"]["remaining_amount_cents"] == 90000

            request(base, "/api/transfers", {
                "from_account_id": source_account_id,
                "to_account_id": savings_account_id,
                "amount": "250.00", "date": "2026-12-11", "note": "旅行基金转入",
            })
            goal = home_goal_state(base, goal_id)
            assert goal["account_id"] == savings_account_id
            assert goal["account_name"] == "旅行储蓄冒烟"
            assert goal["saved_amount_cents"] == 35000
            assert goal["remaining_amount_cents"] == 65000
            assert goal["progress_percent"] == 35
            monthly = request(base, f"/api/savings-goals/{goal_id}/deposits")["monthly"]
            assert monthly == [{
                "month": "2026-12", "amount_cents": 25000, "count": 1,
                "balance_cents": 35000, "deposited_cents": 35000,
                "remaining_cents": 65000, "progress": 0.35,
            }]

            manual_goal_result = request(base, "/api/savings-goals", {
                "name": "手工记录冒烟", "target_amount_cents": 20000,
                "target_date": "2027-06-30",
            })
            assert isinstance(manual_goal_result, dict)
            manual_goal_id = manual_goal_result["goal"]["id"]
            request(base, f"/api/savings-goals/{manual_goal_id}/deposits", {
                "amount_cents": 5000, "date": "2026-12-11", "note": "手工存入",
            })
            manual_goal = next(
                item for item in request(base, "/api/savings-goals")["goals"]
                if item["id"] == manual_goal_id
            )
            assert manual_goal["saved_amount_cents"] == 5000
            assert manual_goal["remaining_amount_cents"] == 15000
            manual_deposits = request(
                base, f"/api/savings-goals/{manual_goal_id}/deposits"
            )["deposits"]
            assert len(manual_deposits) == 1
            assert manual_deposits[0]["amount_cents"] == 5000
            assert manual_deposits[0]["date"] == "2026-12-11"
            assert manual_deposits[0]["note"] == "手工存入"

            completed_result = request(
                base, f"/api/savings-goals/{manual_goal_id}/complete", {}, method="POST"
            )
            assert completed_result["goal"]["completed"] is True
            completed_goal = next(
                item for item in request(base, "/api/savings-goals")["goals"]
                if item["id"] == manual_goal_id
            )
            assert completed_goal["completed"] is True

            deletable_goal = request(base, "/api/savings-goals", {
                "name": "待删除冒烟", "target_amount_cents": 10000,
            })["goal"]
            deletable_goal_id = deletable_goal["id"]
            request(base, f"/api/savings-goals/{deletable_goal_id}/deposits", {
                "amount_cents": 1000, "date": "2026-12-11", "note": "删除联动检查",
            })
        finally:
            stop_app(process)

        process, base = start_app(db_path)
        try:
            reopened_page = request(base, "/savings-goals")
            assert isinstance(reopened_page, str) and 'id="progress-percent"' in reopened_page
            goal = home_goal_state(base, goal_id)
            assert goal["name"] == "旅行基金冒烟"
            assert goal["account_id"] == savings_account_id
            assert goal["saved_amount_cents"] == 35000
            assert goal["remaining_amount_cents"] == 65000
            assert goal["progress_percent"] == 35
            deposits = request(base, f"/api/savings-goals/{goal['id']}/deposits")
            assert deposits["monthly"] == [
                {
                    "month": "2026-12", "amount_cents": 25000, "count": 1,
                    "balance_cents": 35000, "deposited_cents": 35000,
                    "remaining_cents": 65000, "progress": 0.35,
                },
            ]
            completed_goal_result = request(
                base, f"/api/savings-goals/{goal_id}/complete", {}, method="POST"
            )
            assert completed_goal_result["goal"]["completed"] is True
            assert next(item for item in request(base, "/api/savings-goals")["goals"]
                        if item["id"] == goal_id)["completed"] is True

            persisted_manual_goal = next(
                item for item in request(base, "/api/savings-goals")["goals"]
                if item["id"] == manual_goal_id
            )
            assert persisted_manual_goal["saved_amount_cents"] == 5000
            assert persisted_manual_goal["remaining_amount_cents"] == 15000
            assert persisted_manual_goal["completed"] is True
            assert request(base, f"/api/savings-goals/{manual_goal_id}/deposits")["deposits"][0]["amount_cents"] == 5000

            request(base, f"/api/savings-goals/{goal_id}", method="DELETE")
            request(
                base, f"/api/savings-goals/{deletable_goal_id}", method="DELETE"
            )
            remaining_goal_ids = {
                item["id"] for item in request(base, "/api/savings-goals")["goals"]
            }
            assert goal_id not in remaining_goal_ids
            assert deletable_goal_id not in remaining_goal_ids
        finally:
            stop_app(process)

    print("储蓄目标网页冒烟通过：首页进度、创建关联、编辑、账户转入、重启复核、完成和删除。")
    print("首页转入前：已存 ¥100.00（10%）；转入 ¥250.00 并重开首页后：已存 ¥350.00（35%）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
