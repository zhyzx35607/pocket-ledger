"""用真实 CLI 交易验证网页月预算与分类交易筛选。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _json(url: str, path: str, method: str = "GET", payload: dict | None = None) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url + path, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def _cli(db: Path, *args: str) -> str:
    result = subprocess.run(
        [sys.executable, "-m", "pocket_ledger", *args, "--db", str(db)],
        cwd=ROOT,
        env={
            **os.environ,
            "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        text=True,
        capture_output=True,
        check=True,
    )
    return result.stdout


def _start_server(db: Path, port: int, log_path: Path) -> subprocess.Popen:
    with log_path.open("a", encoding="utf-8") as log:
        return subprocess.Popen(
            [sys.executable, "-m", "pocket_ledger", "serve", "--db", str(db), "--port", str(port)],
            cwd=ROOT,
            env={
                **os.environ,
                "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
                "PYTHONDONTWRITEBYTECODE": "1",
            },
            stdout=log,
            stderr=subprocess.STDOUT,
        )


def _wait_for_server(process: subprocess.Popen, url: str, log_path: Path) -> None:
    for _ in range(200):
        if process.poll() is not None:
            raise RuntimeError(f"网页进程提前退出：{log_path.read_text(encoding='utf-8')}")
        try:
            with urllib.request.urlopen(url + "/", timeout=0.5) as response:
                assert response.status == 200
            return
        except (urllib.error.URLError, TimeoutError):
            time.sleep(0.1)
    raise RuntimeError(f"网页未能启动：{log_path.read_text(encoding='utf-8')}")


def _stop_server(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="category-budgets-") as temp:
        work = Path(temp)
        db = work / "ledger.sqlite3"
        log_path = work / "web.log"
        port = _port()
        process = _start_server(db, port, log_path)
        url = f"http://127.0.0.1:{port}"
        try:
            _wait_for_server(process, url, log_path)

            overview = urllib.request.urlopen(url + "/", timeout=10).read().decode("utf-8")
            assert "data-category-drilldown" in overview
            assert "#transactions" in overview

            for month, category, amount in (
                ("2099-02", "餐饮", 100),
                ("2099-02", "交通", 80),
                ("2099-03", "餐饮", 200),
            ):
                _json(url, "/api/budgets", "POST", {"month": month, "category": category, "amount": amount})
            for day, description, amount, category in (
                ("2099-02-03", "午餐", -70, "餐饮"),
                ("2099-02-15", "晚餐", -45, "餐饮"),
                ("2099-02-10", "打车", -25, "交通"),
                ("2099-02-20", "公交", -10, "交通"),
                ("2099-03-04", "三月早餐", -30, "餐饮"),
            ):
                _json(url, "/api/transactions", "POST", {
                    "date": day, "description": description, "amount": amount, "category": category,
                })

            budget_page = urllib.request.urlopen(
                url + "/category-budgets?month=2099-02", timeout=10
            ).read().decode("utf-8")
            assert 'id="month"' in budget_page
            assert 'id="budgetList"' in budget_page
            for asset, content_type in (
                ("app.js", "text/javascript"),
                ("style.css", "text/css"),
            ):
                assert f"/category-budgets/assets/{asset}" in budget_page
                with urllib.request.urlopen(
                    f"{url}/category-budgets/assets/{asset}", timeout=10
                ) as response:
                    body = response.read()
                    assert response.status == 200 and body
                    assert content_type in response.headers.get("Content-Type", "")
                    if asset == "app.js":
                        assert b"data-toggle-category-transactions" in body
                        assert b"data-category-detail" in body
                        assert b"/api/category-budgets/transactions?" in body

            # The existing POST endpoint creates and updates; DELETE removes the
            # same month/category pair through the real web application.
            _json(url, "/api/budgets", "POST", {"month": "2099-04", "category": "临时分类", "amount": 40})
            _json(url, "/api/budgets", "POST", {"month": "2099-04", "category": "临时分类", "amount": 55})
            april = _json(url, "/api/category-budgets?month=2099-04")
            assert [(item["category"], item["amount"]) for item in april["budgets"]] == [("临时分类", 55)]
            deleted = _json(
                url,
                "/api/budgets?month=2099-04&category=" + urllib.parse.quote("临时分类"),
                method="DELETE",
            )
            assert deleted["deleted"] is True
            assert _json(url, "/api/category-budgets?month=2099-04")["budgets"] == []

            budget_page_data = _json(url, "/api/category-budgets?month=2099-02")
            page_budgets = budget_page_data["budgets"]
            page_by_category = {item["category"]: item for item in page_budgets}
            assert (page_by_category["餐饮"]["spent"], page_by_category["餐饮"]["remaining"]) == (115, -15)
            assert page_by_category["餐饮"]["over_budget"] is True
            assert (page_by_category["交通"]["spent"], page_by_category["交通"]["remaining"]) == (35, 45)

            feb = _json(url, "/api/dashboard?month=2099-02")
            by_category = {item["category"]: item for item in feb["budgets"]}
            assert (by_category["餐饮"]["spent"], by_category["餐饮"]["remaining"]) == (115, -15)
            assert by_category["餐饮"]["progress"] == 1.15
            assert (by_category["交通"]["spent"], by_category["交通"]["remaining"]) == (35, 45)
            assert by_category["交通"]["progress"] == 0.4375
            assert "超支提醒" in _cli(db, "budget", "--month", "2099-02")

            filtered = _json(url, "/api/dashboard?month=2099-02&category=" + urllib.parse.quote("餐饮"))
            assert {item["description"] for item in filtered["transactions"]} == {"午餐", "晚餐"}
            assert {item["category"] for item in filtered["transactions"]} == {"餐饮"}

            march = _json(url, "/api/dashboard?month=2099-03")
            assert [(item["category"], item["spent"], item["remaining"]) for item in march["budgets"]] == [
                ("餐饮", 30, 170)
            ]
            assert {item["description"] for item in march["transactions"]} == {"三月早餐"}
            march_budget_page = _json(url, "/api/category-budgets?month=2099-03")
            assert [(item["category"], item["spent"], item["remaining"]) for item in march_budget_page["budgets"]] == [
                ("餐饮", 30, 170)
            ]

            # Updating the same month/category pair edits its persisted amount.
            _json(url, "/api/budgets", "POST", {"month": "2099-02", "category": "交通", "amount": 90})
            edited = _json(url, "/api/category-budgets?month=2099-02")["budgets"]
            edited_by_category = {item["category"]: item for item in edited}
            assert (edited_by_category["交通"]["amount"], edited_by_category["交通"]["remaining"]) == (90, 55)

            copied = _json(url, "/api/budgets/copy", "POST", {"month": "2099-03"})
            assert copied == {"copied": 1, "skipped": 1}
            march_page = _json(url, "/api/category-budgets?month=2099-03")["budgets"]
            march_by_category = {item["category"]: item for item in march_page}
            assert (march_by_category["餐饮"]["amount"], march_by_category["餐饮"]["spent"]) == (200, 30)
            assert (march_by_category["交通"]["amount"], march_by_category["交通"]["spent"]) == (90, 0)

            copied_by_cli = _cli(db, "budget", "copy", "--month", "2099-04")
            assert "复制 2 项，跳过 0 项" in copied_by_cli
            april = _json(url, "/api/category-budgets?month=2099-04")["budgets"]
            assert [(item["category"], item["amount"]) for item in april] == [("交通", 90), ("餐饮", 200)]

            deactivated = _json(url, "/api/budgets/active", "POST", {
                "month": "2099-03", "category": "交通", "active": False,
            })
            assert deactivated == {"active": False}
            march_dashboard = _json(url, "/api/dashboard?month=2099-03")
            assert [item["category"] for item in march_dashboard["budgets"]] == ["餐饮"]
            inactive_page = _json(url, "/api/category-budgets?month=2099-03")["budgets"]
            inactive_traffic = next(item for item in inactive_page if item["category"] == "交通")
            assert inactive_traffic["active"] is False and inactive_traffic["amount"] == 90
            march_overview = _cli(db, "overview", "--month", "2099-03")
            assert "餐饮｜预算 200.00 元" in march_overview
            assert "交通｜预算" not in march_overview

            _cli(db, "budget", "activate", "--month", "2099-03", "--category", "交通")
            restored = _json(url, "/api/dashboard?month=2099-03")
            assert [item["category"] for item in restored["budgets"]] == ["交通", "餐饮"]
            _cli(db, "budget", "deactivate", "--month", "2099-03", "--category", "餐饮")
            hidden = _json(url, "/api/dashboard?month=2099-03")
            assert [item["category"] for item in hidden["budgets"]] == ["交通"]
            activated = _json(url, "/api/budgets/active", "POST", {
                "month": "2099-03", "category": "餐饮", "active": True,
            })
            assert activated == {"active": True}
            restored = _json(url, "/api/dashboard?month=2099-03")
            assert [item["category"] for item in restored["budgets"]] == ["交通", "餐饮"]

            _stop_server(process)
            process = _start_server(db, port, log_path)
            _wait_for_server(process, url, log_path)
            persisted = _json(url, "/api/category-budgets?month=2099-02")["budgets"]
            persisted_by_category = {item["category"]: item for item in persisted}
            assert (persisted_by_category["餐饮"]["amount"], persisted_by_category["餐饮"]["spent"]) == (100, 115)
            assert (persisted_by_category["交通"]["amount"], persisted_by_category["交通"]["spent"]) == (90, 35)
            assert {item["description"] for item in _json(url, "/api/dashboard?month=2099-03")["transactions"]} == {"三月早餐"}
            print("预算冒烟通过：新增与编辑、复制、停用与恢复、删除、真实交易进度、超支、分类明细、跨月切换及重启持久化均正确。")
        finally:
            _stop_server(process)


if __name__ == "__main__":
    main()
