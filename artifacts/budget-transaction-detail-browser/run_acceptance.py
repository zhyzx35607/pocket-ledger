#!/usr/bin/env python3
"""复用仓库预算浏览器冒烟，补充只读账本快照与请求证据。"""

from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


EVIDENCE = Path(__file__).resolve().parent
ROOT = EVIDENCE.parents[1]
SMOKE = ROOT / "scripts" / "smoke_budget_transaction_detail.py"


def save_json(name: str, value: object) -> None:
    (EVIDENCE / name).write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def ledger_snapshot(db_path: Path) -> dict:
    with sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True) as connection:
        dump = "\n".join(connection.iterdump()).encode("utf-8")
        tables = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        ).fetchall()
        row_counts = {}
        for (name,) in tables:
            quoted_name = '"' + name.replace('"', '""') + '"'
            row_counts[name] = connection.execute(
                f"SELECT COUNT(*) FROM {quoted_name}"
            ).fetchone()[0]
    return {
        "database_sha256": hashlib.sha256(db_path.read_bytes()).hexdigest(),
        "logical_dump_sha256": hashlib.sha256(dump).hexdigest(),
        "table_row_counts": row_counts,
    }


def main() -> None:
    specification = importlib.util.spec_from_file_location("budget_detail_smoke", SMOKE)
    assert specification is not None and specification.loader is not None
    smoke = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(smoke)

    metadata = {
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "python_executable": sys.executable,
        "python_version": sys.version,
        "playwright_version": importlib.metadata.version("playwright"),
        "browser_cache": os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
        "tmpdir": os.environ.get("TMPDIR"),
        "git_revision": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "viewport": {"width": 1440, "height": 1050},
        "locale": "zh-CN",
    }
    responses = []
    snapshots = {}
    db_path = None
    original_start_server = smoke.start_server
    original_sync_playwright = smoke.sync_playwright

    def start_server(path, port, log_file):
        nonlocal db_path
        db_path = path
        metadata["temporary_database"] = str(path)
        return original_start_server(path, port, log_file)

    @contextmanager
    def observed_playwright():
        assert db_path is not None
        snapshots["before_browser"] = ledger_snapshot(db_path)
        try:
            with original_sync_playwright() as playwright:
                original_launch = playwright.chromium.launch

                def launch(*args, **kwargs):
                    browser = original_launch(*args, **kwargs)
                    metadata["chromium_version"] = browser.version
                    original_new_page = browser.new_page

                    def new_page(*page_args, **page_kwargs):
                        page = original_new_page(*page_args, **page_kwargs)
                        page.on("response", lambda response: responses.append({
                            "url": response.url,
                            "status": response.status,
                            "method": response.request.method,
                            "resource_type": response.request.resource_type,
                        }))
                        return page

                    browser.new_page = new_page
                    return browser

                playwright.chromium.launch = launch
                yield playwright
        finally:
            snapshots["after_browser"] = ledger_snapshot(db_path)
            snapshots["unchanged"] = (
                snapshots["before_browser"] == snapshots["after_browser"]
            )
            save_json("ledger-unchanged.json", snapshots)

    smoke.start_server = start_server
    smoke.sync_playwright = observed_playwright
    sys.argv = [str(SMOKE), "--artifacts-dir", str(EVIDENCE)]
    metadata["exit_code"] = 1
    try:
        smoke.main()
        assert snapshots.get("unchanged"), "预算浏览器操作改变了账本"
        metadata["exit_code"] = 0
    finally:
        metadata["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
        metadata["temporary_database_removed"] = db_path is not None and not db_path.exists()
        save_json("browser-responses.json", {
            "response_count": len(responses),
            "http_5xx_count": sum(response["status"] >= 500 for response in responses),
            "responses": responses,
        })
        save_json("run-metadata.json", metadata)


if __name__ == "__main__":
    main()
