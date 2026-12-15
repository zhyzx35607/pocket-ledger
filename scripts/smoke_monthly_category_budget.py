"""通过真实网页 API 与 CLI 验证分类月预算进度。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _environment() -> dict[str, str]:
    return {
        **os.environ,
        "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def _run_cli(db_path: Path, *args: str) -> str:
    result = subprocess.run(
        [sys.executable, "-m", "pocket_ledger", *args, "--db", str(db_path)],
        cwd=ROOT,
        env=_environment(),
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return result.stdout


def _api_json(
    base_url: str,
    path: str,
    method: str = "GET",
    payload: dict[str, object] | None = None,
) -> dict[str, object]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(base_url + path, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise AssertionError(f"API {method} {path} 失败：HTTP {error.code} {body}") from error


def _start_server(db_path: Path, port: int, log_path: Path) -> subprocess.Popen:
    with log_path.open("a", encoding="utf-8") as log:
        return subprocess.Popen(
            [
                sys.executable,
                "-m",
                "pocket_ledger",
                "serve",
                "--db",
                str(db_path),
                "--port",
                str(port),
            ],
            cwd=ROOT,
            env=_environment(),
            stdout=log,
            stderr=subprocess.STDOUT,
        )


def _wait_for_server(process: subprocess.Popen, base_url: str, log_path: Path) -> None:
    for _ in range(200):
        if process.poll() is not None:
            details = log_path.read_text(encoding="utf-8")
            raise RuntimeError(f"网页进程提前退出：{details}")
        try:
            with urllib.request.urlopen(base_url + "/", timeout=0.5) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError):
            time.sleep(0.1)
    details = log_path.read_text(encoding="utf-8")
    raise RuntimeError(f"网页未能启动：{details}")


def _stop_server(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _budget(data: dict[str, object], category: str) -> dict[str, object]:
    budgets = data.get("budgets")
    assert isinstance(budgets, list), data
    matches = [item for item in budgets if item.get("category") == category]
    assert len(matches) == 1, data
    item = matches[0]
    assert isinstance(item, dict), item
    return item


def main() -> None:
    month = "2099-02"
    category = "餐饮"
    with tempfile.TemporaryDirectory(prefix="monthly-category-budget-") as directory:
        work = Path(directory)
        db_path = work / "ledger.sqlite3"
        log_path = work / "web.log"
        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"
        server = _start_server(db_path, port, log_path)
        try:
            _wait_for_server(server, base_url, log_path)

            _api_json(
                base_url,
                "/api/budgets",
                "POST",
                {"month": month, "category": category, "amount": "100.00"},
            )
            _api_json(
                base_url,
                "/api/transactions",
                "POST",
                {
                    "date": "2099-02-03",
                    "description": "午餐",
                    "amount": "-70.00",
                    "category": category,
                },
            )
            _api_json(
                base_url,
                "/api/transactions",
                "POST",
                {
                    "date": "2099-03-01",
                    "description": "三月午餐",
                    "amount": "-50.00",
                    "category": category,
                },
            )

            under_budget = _budget(_api_json(base_url, f"/api/category-budgets?month={month}"), category)
            assert under_budget["amount"] == 100, under_budget
            assert under_budget["spent"] == 70, under_budget
            assert under_budget["remaining"] == 30, under_budget
            assert under_budget["over_budget"] is False, under_budget

            summary = _run_cli(db_path, "transaction", "summary", "--month", month)
            assert f"{month} 月度交易摘要" in summary, summary
            assert "总支出 70.00 元" in summary, summary
            assert (
                f"{category}｜收入 0.00 元｜支出 70.00 元｜已退款 0.00 元｜"
                "待退款 0.00 元｜实际支出 70.00 元"
            ) in summary, summary
            assert "三月午餐" not in summary, summary

            budget_output = _run_cli(db_path, "budget", "list", "--month", month)
            assert (
                f"{category}｜预算 100.00 元｜已用 70.00 元｜剩余 30.00 元｜"
                "进度 70.0%｜进行中"
            ) in budget_output, budget_output

            _api_json(
                base_url,
                "/api/transactions",
                "POST",
                {
                    "date": "2099-02-20",
                    "description": "晚餐",
                    "amount": "-50.00",
                    "category": category,
                },
            )
            over_budget = _budget(_api_json(base_url, f"/api/category-budgets?month={month}"), category)
            assert over_budget["spent"] == 120, over_budget
            assert over_budget["remaining"] == -20, over_budget
            assert over_budget["progress"] == 1.2, over_budget
            assert over_budget["over_budget"] is True, over_budget

            over_budget_output = _run_cli(db_path, "budget", "list", "--month", month)
            assert "已用 120.00 元｜剩余 -20.00 元｜进度 120.0%｜超支提醒" in over_budget_output, over_budget_output
            final_summary = _run_cli(db_path, "transaction", "summary", "--month", month)
            assert "总支出 120.00 元" in final_summary, final_summary
            assert "三月午餐" not in final_summary, final_summary
            print("月度分类预算冒烟通过：真实 API/CLI 写入、月度分类汇总、剩余预算、超支提示和跨月隔离均正确。")
        finally:
            _stop_server(server)


if __name__ == "__main__":
    main()
