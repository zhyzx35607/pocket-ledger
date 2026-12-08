"""Pocket Ledger 的本地网页与 JSON API。"""

from __future__ import annotations

import csv
import io
import json
import os
import sqlite3
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs
from wsgiref.simple_server import make_server

from pocket_ledger.refund_links import (
    calculate_summary,
    link_refund,
    search_candidates,
    unlink_refund,
)

ROOT = Path(__file__).resolve().parent
UI_ROOT = ROOT / "refund_links_ui"
DEFAULT_DB = Path(os.environ.get("POCKET_LEDGER_DB", "data/ledger.sqlite3"))


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS transactions (
            id TEXT PRIMARY KEY,
            date TEXT NOT NULL,
            description TEXT NOT NULL,
            category TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('income', 'expense', 'refund')),
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0)
        );
        CREATE TABLE IF NOT EXISTS refund_links (
            refund_id TEXT PRIMARY KEY REFERENCES transactions(id) ON DELETE CASCADE,
            expense_id TEXT NOT NULL REFERENCES transactions(id) ON DELETE CASCADE
        );
        """
    )
    return db


def read_transactions(db: sqlite3.Connection) -> list[dict]:
    return [dict(row) for row in db.execute("SELECT * FROM transactions ORDER BY date, id")]


def read_links(db: sqlite3.Connection) -> list[dict]:
    return [dict(row) for row in db.execute("SELECT refund_id, expense_id FROM refund_links")]


def decode_csv(content: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")))
    required = {"date", "description", "category", "kind", "amount"}
    if not reader.fieldnames or not required.issubset({name.strip() for name in reader.fieldnames}):
        raise ValueError("CSV 必须包含 date,description,category,kind,amount 列。")
    result = []
    kinds = {"income": "income", "expense": "expense", "refund": "refund", "收入": "income", "支出": "expense", "退款": "refund"}
    for line, row in enumerate(reader, start=2):
        row = {(key or "").strip(): (value or "").strip() for key, value in row.items()}
        if not any(row.values()):
            continue
        try:
            when = date.fromisoformat(row["date"])
            kind = kinds[row["kind"].lower()]
            amount = Decimal(row["amount"].replace(",", "").replace("¥", "").replace("￥", ""))
            scaled = amount * 100
        except (ValueError, KeyError, InvalidOperation):
            raise ValueError(f"第 {line} 行日期、类型或金额无效。") from None
        if scaled != scaled.to_integral_value():
            raise ValueError(f"第 {line} 行金额最多精确到分。")
        cents = int(scaled)
        if cents <= 0:
            raise ValueError(f"第 {line} 行金额必须大于零，并以正数填写。")
        result.append({
            "id": row.get("id") or uuid.uuid4().hex,
            "date": when.isoformat(),
            "description": row["description"],
            "category": row["category"] or "未分类",
            "kind": kind,
            "amount_cents": cents,
        })
    return result


def json_response(start_response, status: HTTPStatus, value: dict) -> list[bytes]:
    body = json.dumps(value, ensure_ascii=False).encode("utf-8")
    start_response(f"{status.value} {status.phrase}", [
        ("Content-Type", "application/json; charset=utf-8"),
        ("Content-Length", str(len(body))),
        ("Cache-Control", "no-store"),
    ])
    return [body]


def create_app(db_path: Path = DEFAULT_DB):
    connect(db_path).close()

    def app(environ, start_response):
        method = environ["REQUEST_METHOD"]
        path = environ.get("PATH_INFO", "/")
        query = parse_qs(environ.get("QUERY_STRING", ""))
        try:
            if method == "GET" and path == "/":
                return static_response(start_response, "index.html", "text/html; charset=utf-8")
            if method == "GET" and path.startswith("/static/"):
                name = path.removeprefix("/static/")
                if name not in {"refund-links-ui.js", "refund-links-ui.css"}:
                    return json_response(start_response, HTTPStatus.NOT_FOUND, {"error": "未找到页面资源。"})
                content_type = "text/javascript; charset=utf-8" if name.endswith(".js") else "text/css; charset=utf-8"
                return static_response(start_response, name, content_type)

            with connect(db_path) as db:
                if method == "GET" and path == "/api/transactions":
                    transactions = read_transactions(db)
                    link_by_refund = {link["refund_id"]: link["expense_id"] for link in read_links(db)}
                    for transaction in transactions:
                        transaction["linked_expense_id"] = link_by_refund.get(transaction["id"])
                    return json_response(start_response, HTTPStatus.OK, {"transactions": transactions})
                if method == "GET" and path == "/api/summary":
                    month = query.get("month", [date.today().strftime("%Y-%m")])[0]
                    if len(month) != 7 or month[4] != "-":
                        raise ValueError("月份请使用 YYYY-MM 格式。")
                    summary = calculate_summary(read_transactions(db), read_links(db), month)
                    return json_response(start_response, HTTPStatus.OK, summary)
                if method == "GET" and path == "/api/candidates":
                    transactions, links = read_transactions(db), read_links(db)
                    candidates = search_candidates(
                        transactions, links, query.get("refund_id", [""])[0], query.get("q", [""])[0]
                    )
                    return json_response(start_response, HTTPStatus.OK, {"candidates": candidates})
                if method == "POST" and path == "/api/import":
                    payload = read_body(environ)
                    imported = decode_csv(payload.get("csv", ""))
                    db.executemany(
                        "INSERT INTO transactions(id,date,description,category,kind,amount_cents) VALUES (:id,:date,:description,:category,:kind,:amount_cents)",
                        imported,
                    )
                    return json_response(start_response, HTTPStatus.CREATED, {"imported": len(imported)})
                if method == "POST" and path == "/api/refund-links":
                    payload = read_body(environ)
                    refund_id, expense_id = payload.get("refund_id", ""), payload.get("expense_id", "")
                    links = link_refund(read_transactions(db), read_links(db), refund_id, expense_id)
                    db.execute("DELETE FROM refund_links WHERE refund_id = ?", (refund_id,))
                    link = next(item for item in links if item["refund_id"] == refund_id)
                    db.execute("INSERT INTO refund_links(refund_id, expense_id) VALUES (?, ?)", (refund_id, link["expense_id"]))
                    return json_response(start_response, HTTPStatus.OK, {"refund_id": refund_id, "expense_id": link["expense_id"]})
                if method == "DELETE" and path == "/api/refund-links":
                    refund_id = query.get("refund_id", [""])[0]
                    links = unlink_refund(read_links(db), refund_id)
                    db.execute("DELETE FROM refund_links WHERE refund_id = ?", (refund_id,))
                    return json_response(start_response, HTTPStatus.OK, {"refund_id": refund_id, "linked": any(item["refund_id"] == refund_id for item in links)})
                if method == "GET" and path == "/api/export.csv":
                    return csv_response(start_response, read_transactions(db), read_links(db))
            return json_response(start_response, HTTPStatus.NOT_FOUND, {"error": "未找到请求的资源。"})
        except (ValueError, KeyError, sqlite3.IntegrityError) as error:
            return json_response(start_response, HTTPStatus.BAD_REQUEST, {"error": str(error)})

    return app


def read_body(environ) -> dict:
    length = int(environ.get("CONTENT_LENGTH") or 0)
    payload = environ["wsgi.input"].read(length)
    return json.loads(payload or b"{}")


def static_response(start_response, name: str, content_type: str) -> list[bytes]:
    body = (UI_ROOT / name).read_bytes()
    start_response("200 OK", [("Content-Type", content_type), ("Content-Length", str(len(body)))])
    return [body]


def csv_response(start_response, transactions: list[dict], links: list[dict]) -> list[bytes]:
    linked = {link["refund_id"]: link["expense_id"] for link in links}
    target = {transaction["id"]: transaction for transaction in transactions}
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", "date", "description", "category", "kind", "amount", "关联原支出ID", "关联原支出", "原支出月份"])
    for transaction in transactions:
        expense = target.get(linked.get(transaction["id"]))
        cents = transaction["amount_cents"]
        writer.writerow([
            transaction["id"], transaction["date"], transaction["description"], transaction["category"],
            transaction["kind"], f"{cents // 100}.{cents % 100:02d}",
            expense["id"] if expense else "", expense["description"] if expense else "",
            expense["date"][:7] if expense else "",
        ])
    body = ("\ufeff" + output.getvalue()).encode("utf-8")
    start_response("200 OK", [
        ("Content-Type", "text/csv; charset=utf-8"),
        ("Content-Disposition", "attachment; filename=ledger.csv"),
        ("Content-Length", str(len(body))),
    ])
    return [body]


def serve() -> None:
    app = create_app(DEFAULT_DB)
    host = os.environ.get("POCKET_LEDGER_HOST", "127.0.0.1")
    port = int(os.environ.get("POCKET_LEDGER_PORT", "8000"))
    with make_server(host, port, app) as httpd:
        print(f"Pocket Ledger 已启动：http://{host}:{port}")
        httpd.serve_forever()
