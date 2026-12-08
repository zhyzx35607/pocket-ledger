"""已安装 pocket-ledger CLI 与网页账户转账端到端冒烟。"""

from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from datetime import date
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

CLI = shutil.which("pocket-ledger") or ""


def cli(*args: str) -> str:
    result = subprocess.run(
        [CLI, *args], check=True, text=True, capture_output=True, timeout=15
    )
    return result.stdout


def request(base: str, path: str, payload: dict | None = None) -> dict | str:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    with urlopen(Request(base + path, data=data, headers=headers), timeout=3) as response:
        body = response.read().decode("utf-8")
    return json.loads(body) if "json" in response.headers.get("Content-Type", "") else body


def wait_for_server(process: subprocess.Popen, base: str) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if process.poll() is not None:
            output = process.stdout.read() if process.stdout else ""
            raise RuntimeError(f"已安装网页入口提前退出（{process.returncode}）：{output}")
        try:
            request(base, "/transfers")
            return
        except (OSError, URLError):
            time.sleep(0.1)
    raise RuntimeError("已安装网页入口在 10 秒内未能启动")


def main() -> None:
    if not CLI or Path(CLI).resolve().parent != Path(sys.prefix, "bin").resolve():
        raise RuntimeError("冒烟必须使用当前虚拟环境中已安装的 pocket-ledger 命令")

    month = date.today().strftime("%Y-%m")
    transfer_date = date.today().isoformat()
    with tempfile.TemporaryDirectory(prefix="pocket-ledger-transfer-smoke-") as folder:
        db = Path(folder) / "ledger.sqlite3"
        db_arg = ("--db", str(db))
        source = cli("account", "add", "--name", "CLI 零钱", "--opening-balance", "100.00", *db_arg)
        target = cli("account", "add", "--name", "CLI 银行卡", "--opening-balance", "5.00", *db_arg)
        source_id = int(re.search(r"#(\d+)", source).group(1))
        target_id = int(re.search(r"#(\d+)", target).group(1))
        cli(
            "transfer", "add", "--from-account", str(source_id), "--to-account", str(target_id),
            "--amount", "12.34", "--date", transfer_date, "--note", "CLI 创建", *db_arg,
        )
        listing = cli("transfer", "list", "--month", month, *db_arg)
        if "CLI 创建" not in listing or "12.34" not in listing:
            raise AssertionError(f"已安装 CLI 未能查看它创建的转账：{listing}")

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        process = subprocess.Popen(
            [CLI, "serve", *db_arg, "--host", "127.0.0.1", "--port", str(port)],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        base = f"http://127.0.0.1:{port}"
        try:
            wait_for_server(process, base)
            page = request(base, "/transfers")
            script = request(base, "/transfer-static/app.js")
            if "账户与转账" not in page or "transferForm" not in script:
                raise AssertionError("已安装网页入口未提供转账页面或表单脚本")

            visible_accounts = request(base, "/api/accounts")["accounts"]
            if not any(account["id"] == source_id for account in visible_accounts):
                raise AssertionError("网页未能读取 CLI 创建的账户")
            visible_transfers = request(base, f"/api/transfers?month={month}")["transfers"]
            if not any(item["note"] == "CLI 创建" for item in visible_transfers):
                raise AssertionError("网页未能查看 CLI 创建的转账")
            web_source = request(base, "/api/accounts", {"name": "网页现金", "opening_balance": "50.00"})["account"]
            web_target = request(base, "/api/accounts", {"name": "网页银行卡", "opening_balance": "0.00"})["account"]
            web_transfer = request(base, "/api/transfers", {
                "from_account_id": web_source["id"], "to_account_id": web_target["id"],
                "amount": "8.75", "date": transfer_date, "note": "网页创建",
            })["transfer"]
            shown = request(base, f"/api/transfers?month={month}")["transfers"]
            if not any(item["id"] == web_transfer["id"] and item["note"] == "网页创建" for item in shown):
                raise AssertionError("网页未能查看刚创建的转账")
            listing = cli("transfer", "list", "--month", month, *db_arg)
            if "网页创建" not in listing:
                raise AssertionError(f"已安装 CLI 未能查看网页创建的转账：{listing}")
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    print("已安装 CLI 与网页账户转账冒烟通过")


if __name__ == "__main__":
    main()
