#!/usr/bin/env python3
"""启动真实网页应用，检查储蓄目标存入和重启后的进度持久化。"""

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


def request(base: str, path: str, payload: dict | None = None) -> dict | str:
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = Request(base + path, data=data,
                  headers={"Content-Type": "application/json"} if data else {})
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


def main() -> int:
    with tempfile.TemporaryDirectory(prefix=".smoke-savings-", dir=ROOT) as folder:
        db_path = Path(folder) / "ledger.sqlite3"
        process, base = start_app(db_path)
        try:
            page = request(base, "/savings-goals")
            assert isinstance(page, str) and "储蓄目标" in page
            created = request(base, "/api/savings-goals", {
                "name": "旅行基金冒烟", "target_amount_cents": 100000,
                "target_date": "2027-06-30",
            })
            assert isinstance(created, dict)
            goal_id = created.get("goal", created).get("id")
            if goal_id is None:
                goals = request(base, "/api/savings-goals")["goals"]
                goal_id = next(goal["id"] for goal in goals if goal["name"] == "旅行基金冒烟")
            goal_path = f"/api/savings-goals/{goal_id}"
            request(base, goal_path + "/deposits", {
                "amount_cents": 25000, "date": "2026-12-10", "note": "每月存入",
            })
            deposits = request(base, goal_path + "/deposits")
            assert deposits["deposits"][0]["amount_cents"] == 25000
            december = next(item for item in deposits["monthly"] if item["month"] == "2026-12")
            assert december["amount_cents"] == 25000
            goal = next(item for item in request(base, "/api/savings-goals")["goals"]
                        if item["id"] == goal_id)
            assert goal["saved_amount_cents"] == 25000
            assert goal["remaining_amount_cents"] == 75000
            assert goal["progress_percent"] == 25
        finally:
            stop_app(process)

        process, base = start_app(db_path)
        try:
            goal = next(item for item in request(base, "/api/savings-goals")["goals"]
                        if item["name"] == "旅行基金冒烟")
            assert goal["saved_amount_cents"] == 25000
            assert goal["remaining_amount_cents"] == 75000
            deposits = request(base, f"/api/savings-goals/{goal['id']}/deposits")
            assert deposits["monthly"][0]["amount_cents"] == 25000
        finally:
            stop_app(process)

    print("储蓄目标网页冒烟通过：已创建旅行目标、记录 250.00 元存入，月汇总和 25% 进度在重启后保留。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
