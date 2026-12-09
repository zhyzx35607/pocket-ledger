"""CSV 账单解析、预览和写入现有交易账本。"""

from __future__ import annotations

import codecs
import csv
from contextlib import contextmanager
import hashlib
import io
import json
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from pocket_ledger.database import connect
from pocket_ledger.store import (
    AMOUNT_COLUMNS,
    CATEGORY_COLUMNS,
    DATE_COLUMNS,
    DESCRIPTION_COLUMNS,
    EXPENSE_COLUMNS,
    ID_COLUMNS,
    INCOME_COLUMNS,
    TYPE_COLUMNS,
    UNCATEGORIZED,
    Ledger,
    _parse_date,
    parse_money,
)

_FIELD_ALIASES = {
    "date": (*DATE_COLUMNS, "交易日", "记账日期", "发生日期"),
    "description": (*DESCRIPTION_COLUMNS, "对方", "对方户名", "商户名称", "交易名称"),
    "amount": (*AMOUNT_COLUMNS, "收支金额", "收支金额(元)", "收支金额（元）"),
    "category": (*CATEGORY_COLUMNS, "我的分类", "分类名称"),
    "type": TYPE_COLUMNS,
    "id": ID_COLUMNS,
}
_TYPE_MAP = {
    "支出": "expense", "消费": "expense", "expense": "expense", "out": "expense",
    "收入": "income", "入账": "income", "income": "income", "in": "income",
    "退款": "refund", "退货退款": "refund", "refund": "refund", "return": "refund",
}


@contextmanager
def _database(db_path: str | Path):
    db = connect(db_path)
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _ensure_batch_tables(db: sqlite3.Connection) -> None:
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS import_batches (
            id TEXT PRIMARY KEY,
            source_name TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS import_batch_transactions (
            batch_id TEXT NOT NULL REFERENCES import_batches(id) ON DELETE CASCADE,
            transaction_id INTEGER NOT NULL UNIQUE REFERENCES transactions(id) ON DELETE CASCADE,
            PRIMARY KEY(batch_id, transaction_id)
        );
        """
    )


def _source_bytes(source: str | Path | bytes | bytearray) -> tuple[bytes, str]:
    if isinstance(source, (bytes, bytearray)):
        return bytes(source), "上传文件.csv"
    path = Path(source).expanduser()
    return path.read_bytes(), path.name


def _decode(raw: bytes, encoding: str | None) -> tuple[str, str]:
    if encoding:
        try:
            return raw.decode(encoding), encoding
        except (LookupError, UnicodeDecodeError) as exc:
            raise ValueError(f"无法按 {encoding} 编码读取 CSV：{exc}") from exc

    # BOMs make UTF-16/32 unambiguous; without one, try UTF-8 before legacy
    # multibyte encodings so ordinary UTF-8 text is never decoded as UTF-16.
    for marker, candidate in (
        (codecs.BOM_UTF32_LE, "utf-32"),
        (codecs.BOM_UTF32_BE, "utf-32"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
        (codecs.BOM_UTF8, "utf-8-sig"),
    ):
        if raw.startswith(marker):
            try:
                return raw.decode(candidate), candidate
            except UnicodeDecodeError as exc:
                raise ValueError(f"无法按 {candidate} 编码读取 CSV：{exc}") from exc

    # BOM-less UTF-16 is uncommon for bank exports, but can be recognized by
    # the NUL-byte cadence in ASCII-compatible CSV syntax.
    if len(raw) >= 4 and raw[1::2].count(0) > len(raw) // 8:
        try:
            return raw.decode("utf-16-le"), "utf-16-le"
        except UnicodeDecodeError:
            pass
    if len(raw) >= 4 and raw[::2].count(0) > len(raw) // 8:
        try:
            return raw.decode("utf-16-be"), "utf-16-be"
        except UnicodeDecodeError:
            pass

    last_error: UnicodeDecodeError | None = None
    for candidate in ("utf-8", "gb18030"):
        try:
            return raw.decode(candidate), candidate
        except UnicodeDecodeError as exc:
            last_error = exc
    raise ValueError(f"无法识别 CSV 文件编码：{last_error}")


def read_csv(source: str | Path | bytes | bytearray, encoding: str | None = None) -> dict[str, Any]:
    """读取 CSV 表头和原始行；按 UTF-8、UTF-16 或常见中文 GB18030 编码识别。"""
    raw, source_name = _source_bytes(source)
    text, detected_encoding = _decode(raw, encoding)
    try:
        reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
        headers = [(header or "").strip() for header in (reader.fieldnames or [])]
        if not headers or not any(headers):
            raise ValueError("CSV 文件没有可用的表头")
        reader.fieldnames = headers
        rows = [
            {"line_number": index, "values": dict(row)}
            for index, row in enumerate(reader, start=2)
        ]
    except csv.Error as exc:
        raise ValueError(f"CSV 格式无效：{exc}") from exc
    return {"source_name": source_name, "encoding": detected_encoding, "headers": headers, "rows": rows}


def auto_mapping(headers: list[str]) -> dict[str, str | None]:
    """按常见银行账单表头填充字段映射，未识别的可选字段为空。"""
    normalized = {"".join(name.casefold().split()): name for name in headers}
    mapping: dict[str, str | None] = {}
    for field, aliases in _FIELD_ALIASES.items():
        mapping[field] = next(
            (normalized.get("".join(alias.casefold().split())) for alias in aliases
             if normalized.get("".join(alias.casefold().split())) is not None),
            None,
        )
    if not mapping["amount"]:
        mapping["amount"] = next((header for header in headers if header in INCOME_COLUMNS), None)
        # CSV with separate income and expense columns is handled directly by preview_csv.
        if not mapping["amount"]:
            mapping["amount"] = next((header for header in headers if header in EXPENSE_COLUMNS), None)
    return mapping


def _canonical_mapping(headers: list[str], mapping: dict[str, Any] | None) -> dict[str, str | None]:
    selected = auto_mapping(headers)
    if mapping:
        for field in _FIELD_ALIASES:
            if field in mapping:
                selected[field] = mapping[field] or None
        # Support common frontend/CLI names without maintaining a second mapping format.
        for field, alias in (("description", "merchant"), ("amount", "amount_column"),
                             ("date", "date_column"), ("category", "category_column")):
            if field not in mapping and alias in mapping:
                selected[field] = mapping[alias] or None
    for field, header in selected.items():
        if header is not None and header not in headers:
            raise ValueError(f"{field} 字段映射不存在于 CSV 表头：{header}")
    if not selected["date"]:
        raise ValueError("请映射日期字段")
    if not selected["description"]:
        raise ValueError("请映射商户或摘要字段")
    return selected


def _duplicate_exists(db: sqlite3.Connection, tx_date: str, description: str, amount_cents: int) -> bool:
    candidates = db.execute(
        "SELECT description FROM transactions WHERE date = ? AND amount_cents = ?",
        (tx_date, amount_cents),
    )
    return any(row["description"].casefold() == description.casefold() for row in candidates)


def _rule_category(db: sqlite3.Connection, description: str) -> str | None:
    folded = description.casefold()
    for row in db.execute("SELECT keyword, category FROM rules ORDER BY id"):
        if row["keyword"].casefold() in folded:
            return row["category"]
    return None


def _positive_direction(value: str) -> str:
    aliases = {
        "signed": "signed", "keep": "signed", "原样": "signed", "支出为负": "signed",
        "income_positive": "signed", "income-positive": "signed", "收入为正": "signed",
        "expense_positive": "expense_positive", "expense-positive": "expense_positive", "支出为正": "expense_positive",
        "invert": "expense_positive",
    }
    direction = aliases.get(value)
    if direction is None:
        raise ValueError("金额方向请使用 signed（保留正负）或 expense_positive（支出为正时整体反号）")
    return direction


def _row_values(item: Any, index: int) -> tuple[int, dict[str, Any]]:
    if isinstance(item, dict) and "values" in item:
        return int(item.get("line_number", index + 2)), dict(item["values"])
    if isinstance(item, dict):
        return index + 2, dict(item)
    raise ValueError("CSV 行格式无效")


def preview_import(
    db_path: str | Path,
    headers: list[str],
    rows: list[dict[str, Any]],
    mapping: dict[str, Any] | None = None,
    amount_direction: str = "signed",
) -> dict[str, Any]:
    """预览已解析 CSV 行，包含实际分类、金额和账本内/文件内重复提示。"""
    selected = _canonical_mapping(headers, mapping)
    direction = _positive_direction(amount_direction)
    report_rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int]] = set()
    with _database(db_path) as db:
        for index, item in enumerate(rows):
            try:
                line_number, raw = _row_values(item, index)
            except (TypeError, ValueError) as exc:
                report_rows.append({"line_number": index + 2, "raw": {}, "status": "error", "error": str(exc)})
                continue
            result: dict[str, Any] = {"line_number": line_number, "raw": raw}
            if None in raw:
                result.update(status="error", error="列数与表头不一致")
                report_rows.append(result)
                continue
            try:
                tx_date = _parse_date(str(raw.get(selected["date"]) or ""))
                description = str(raw.get(selected["description"]) or "").strip()
                if not description:
                    raise ValueError("商户或摘要不能为空")
                amount_text = raw.get(selected["amount"]) if selected["amount"] else None
                # Banks often provide separate credit/debit columns. Auto mapping picks one;
                # honor the counterpart when the selected cell is blank.
                if amount_text in (None, ""):
                    income_header = next((h for h in headers if h in INCOME_COLUMNS), None)
                    expense_header = next((h for h in headers if h in EXPENSE_COLUMNS), None)
                    income_text = raw.get(income_header) if income_header else None
                    expense_text = raw.get(expense_header) if expense_header else None
                    if income_text not in (None, ""):
                        amount_cents = abs(parse_money(income_text))
                    elif expense_text not in (None, ""):
                        amount_cents = -abs(parse_money(expense_text))
                    else:
                        raise ValueError("金额不能为空")
                else:
                    amount_cents = parse_money(amount_text)
                if direction == "expense_positive":
                    amount_cents = -amount_cents
                kind_text = str(raw.get(selected["type"]) or "").strip().casefold() if selected["type"] else ""
                kind = _TYPE_MAP.get(kind_text)
                if kind == "expense":
                    amount_cents = -abs(amount_cents)
                elif kind in ("income", "refund"):
                    amount_cents = abs(amount_cents)
                else:
                    kind = "income" if amount_cents > 0 else "expense"
                chosen_category = str(raw.get(selected["category"]) or "").strip() if selected["category"] else ""
                category = _rule_category(db, description) or chosen_category or UNCATEGORIZED
            except (ValueError, TypeError) as exc:
                result.update(status="error", error=str(exc))
                report_rows.append(result)
                continue
            signature = (tx_date, description.casefold(), amount_cents)
            duplicate = signature in seen or _duplicate_exists(db, tx_date, description, amount_cents)
            seen.add(signature)
            result.update(
                status="duplicate" if duplicate else "ready",
                date=tx_date,
                description=description,
                amount_cents=amount_cents,
                amount=amount_cents / 100,
                category=category,
                kind=kind,
                duplicate=duplicate,
            )
            report_rows.append(result)
    summary = {
        "total": len(report_rows),
        "ready": sum(row.get("status") == "ready" for row in report_rows),
        "duplicates": sum(row.get("status") == "duplicate" for row in report_rows),
        "errors": sum(row.get("status") == "error" for row in report_rows),
    }
    return {
        "headers": headers,
        "mapping": selected,
        "amount_direction": direction,
        "rows": report_rows,
        "summary": summary,
    }


def preview_csv(
    db_path: str | Path,
    source: str | Path | bytes | bytearray,
    mapping: dict[str, Any] | None = None,
    amount_direction: str = "signed",
    encoding: str | None = None,
) -> dict[str, Any]:
    """读取 CSV 并生成可直接传给 commit_import 的导入预览。"""
    parsed = read_csv(source, encoding)
    preview = preview_import(db_path, parsed["headers"], parsed["rows"], mapping, amount_direction)
    preview.update(encoding=parsed["encoding"], source_name=parsed["source_name"])
    return preview


def commit_import(
    db_path: str | Path,
    preview: dict[str, Any],
    source_name: str | None = None,
) -> dict[str, Any]:
    """将预览中有效且尚未重复的记录写入账本的 transactions 表。"""
    imported = duplicates = 0
    errors: list[str] = []
    filename = source_name or str(preview.get("source_name") or "CSV 导入")
    batch_id = uuid.uuid4().hex
    has_batch = False
    with _database(db_path) as db:
        _ensure_batch_tables(db)
        for row in preview.get("rows", []):
            if row.get("status") == "error":
                errors.append(f"第 {row.get('line_number', '?')} 行：{row.get('error', '数据无效')}")
                continue
            if row.get("status") != "ready":
                if row.get("status") == "duplicate":
                    duplicates += 1
                continue
            try:
                tx_date = _parse_date(str(row["date"]))
                description = str(row["description"]).strip()
                amount_cents = int(row["amount_cents"])
                if _duplicate_exists(db, tx_date, description, amount_cents):
                    duplicates += 1
                    continue
                fingerprint = "\x1f".join((tx_date, description.casefold(), str(amount_cents)))
                if row.get("kind") == "refund":
                    fingerprint += "\x1frefund"
                source_hash = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()
                cursor = db.execute(
                    "INSERT OR IGNORE INTO transactions(date, description, amount_cents, category, source_hash, source_name, kind) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (tx_date, description, amount_cents, str(row["category"] or UNCATEGORIZED), source_hash, filename, row.get("kind", "expense")),
                )
                if cursor.rowcount:
                    if not has_batch:
                        db.execute("INSERT INTO import_batches(id, source_name) VALUES (?, ?)", (batch_id, filename))
                        has_batch = True
                    db.execute(
                        "INSERT INTO import_batch_transactions(batch_id, transaction_id) VALUES (?, ?)",
                        (batch_id, cursor.lastrowid),
                    )
                    imported += 1
                else:
                    duplicates += 1
            except (KeyError, TypeError, ValueError) as exc:
                errors.append(f"第 {row.get('line_number', '?')} 行：{exc}")
    return {"imported": imported, "duplicates": duplicates, "errors": errors, "batch_id": batch_id if has_batch else None}


def undo_import(db_path: str | Path, batch_id: str) -> dict[str, Any]:
    """撤销一个导入批次，只删除该批次新建的交易。"""
    if not batch_id or not str(batch_id).strip():
        raise ValueError("导入批次编号不能为空")
    with _database(db_path) as db:
        _ensure_batch_tables(db)
        batch = db.execute("SELECT id FROM import_batches WHERE id = ?", (str(batch_id),)).fetchone()
        if batch is None:
            raise ValueError(f"找不到导入批次：{batch_id}")
        transaction_ids = [row[0] for row in db.execute(
            "SELECT transaction_id FROM import_batch_transactions WHERE batch_id = ?", (str(batch_id),)
        )]
        db.executemany("DELETE FROM transactions WHERE id = ?", ((tx_id,) for tx_id in transaction_ids))
        db.execute("DELETE FROM import_batches WHERE id = ?", (str(batch_id),))
    return {"batch_id": str(batch_id), "removed": len(transaction_ids)}


def failed_rows_csv(preview: dict[str, Any]) -> str:
    """生成可下载的错误行 CSV；原始文件保持只读。"""
    output = io.StringIO(newline="")
    headers = list(preview.get("headers", []))
    writer = csv.DictWriter(output, fieldnames=[*headers, "导入错误"], extrasaction="ignore")
    writer.writeheader()
    for row in preview.get("rows", []):
        if row.get("status") == "error":
            writer.writerow({**(row.get("raw") or {}), "导入错误": row.get("error", "数据无效")})
    return output.getvalue()


def save_mapping(db_path: str | Path, name: str, mapping: dict[str, Any], amount_direction: str = "signed") -> dict[str, Any]:
    """将用户常用的字段映射保存在账本数据库中。"""
    name = name.strip()
    if not name:
        raise ValueError("映射名称不能为空")
    direction = _positive_direction(amount_direction)
    encoded = json.dumps(_canonical_saved_mapping(mapping), ensure_ascii=False, sort_keys=True)
    with _database(db_path) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS import_mappings (name TEXT PRIMARY KEY, mapping_json TEXT NOT NULL, amount_direction TEXT NOT NULL)")
        db.execute(
            "INSERT INTO import_mappings(name, mapping_json, amount_direction) VALUES (?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET mapping_json=excluded.mapping_json, amount_direction=excluded.amount_direction",
            (name, encoded, direction),
        )
    return {"name": name, "mapping": json.loads(encoded), "amount_direction": direction}


def _canonical_saved_mapping(mapping: dict[str, Any]) -> dict[str, Any]:
    return {field: mapping.get(field) for field in _FIELD_ALIASES}


def list_mappings(db_path: str | Path) -> list[dict[str, Any]]:
    """列出已保存的字段映射。"""
    with _database(db_path) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS import_mappings (name TEXT PRIMARY KEY, mapping_json TEXT NOT NULL, amount_direction TEXT NOT NULL)")
        return [
            {"name": row["name"], "mapping": json.loads(row["mapping_json"]), "amount_direction": row["amount_direction"]}
            for row in db.execute("SELECT name, mapping_json, amount_direction FROM import_mappings ORDER BY name")
        ]
