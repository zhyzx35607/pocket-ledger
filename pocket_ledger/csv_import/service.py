"""CSV 账单解析、预览和写入现有交易账本。"""

from __future__ import annotations

import codecs
import csv
from contextlib import contextmanager
import hashlib
import io
import json
from datetime import datetime
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from pocket_ledger.database import connect
from pocket_ledger.store import (
    AMOUNT_COLUMNS,
    CATEGORY_COLUMNS,
    DATE_COLUMNS,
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
    "description": (
        "商户名称", "商户", "交易对方", "对方", "对方户名", "交易对象", "收款方", "付款方",
        "merchant_name", "merchant", "payee", "交易名称",
        "摘要", "交易摘要", "备注", "交易说明", "商品", "商品说明",
        "description", "name",
    ),
    "amount": (*AMOUNT_COLUMNS, "交易金额(元)", "交易金额（元）", "收支金额", "收支金额(元)", "收支金额（元）"),
    "category": (*CATEGORY_COLUMNS, "我的分类", "分类名称"),
    "note": ("交易备注", "备注信息", "附言", "note", "memo"),
    "type": TYPE_COLUMNS,
    "id": ID_COLUMNS,
    "account": ("账户", "账户名称", "账号", "付款方式", "支付方式", "account", "account_name"),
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


def _duplicate_exists(
    db: sqlite3.Connection, tx_date: str, description: str, amount_cents: int,
    kind: str, account_id: int | None = None,
) -> bool:
    if account_id is None:
        candidates = db.execute(
            "SELECT description FROM transactions WHERE date = ? AND amount_cents = ? AND kind = ?",
            (tx_date, amount_cents, kind),
        )
    else:
        candidates = db.execute(
            "SELECT description FROM transactions WHERE date = ? AND amount_cents = ? AND kind = ? AND account_id = ?",
            (tx_date, amount_cents, kind, account_id),
        )
    return any(row["description"].casefold() == description.casefold() for row in candidates)


_DATE_FORMATS = {
    "auto": None,
    "yyyy-mm-dd": "%Y-%m-%d",
    "yyyy/mm/dd": "%Y/%m/%d",
    "dd/mm/yyyy": "%d/%m/%Y",
    "mm/dd/yyyy": "%m/%d/%Y",
    "dd-mm-yyyy": "%d-%m-%Y",
    "yyyymmdd": "%Y%m%d",
    "yyyy年mm月dd日": "%Y年%m月%d日",
}


def _normalized_date_format(value: str) -> str | None:
    normalized = str(value or "auto").strip().casefold()
    if normalized in _DATE_FORMATS:
        return _DATE_FORMATS[normalized]
    if "%" in normalized and any(code in normalized for code in ("%y", "%Y")):
        return str(value).strip()
    raise ValueError("日期格式无效，请选择自动识别或受支持的日期格式")


def _parse_import_date(value: str, date_format: str | None) -> str:
    if date_format is None:
        return _parse_date(value)
    value = value.strip()
    if not value:
        raise ValueError("日期不能为空")
    try:
        parsed = datetime.strptime(value, date_format)
    except ValueError as exc:
        raise ValueError(f"日期格式无效：{value}") from exc
    return parsed.date().isoformat()


def _amount_separators(decimal_separator: str, thousands_separator: str | None) -> tuple[str, str | None]:
    decimal_separator = str(decimal_separator or ".")
    thousands_separator = str(thousands_separator or "") or None
    if decimal_separator not in (".", ","):
        raise ValueError("小数分隔符须为句点或逗号")
    if thousands_separator not in (None, ".", ",", " ", "\u00a0"):
        raise ValueError("千位分隔符须为逗号、句点、空格或留空")
    if decimal_separator == thousands_separator:
        raise ValueError("小数分隔符和千位分隔符不能相同")
    return decimal_separator, thousands_separator


def _parse_import_money(value: Any, decimal_separator: str, thousands_separator: str | None) -> int:
    decimal_separator, thousands_separator = _amount_separators(decimal_separator, thousands_separator)
    text = str(value or "").strip().replace("￥", "").replace("¥", "").replace("元", "")
    text = text.replace("\u00a0", " ").strip()
    if thousands_separator:
        text = text.replace(thousands_separator, "")
    return parse_money(text.replace(decimal_separator, "."))


def _account_rows(db: sqlite3.Connection) -> tuple[dict[str, int], dict[int, str]]:
    rows = db.execute("SELECT id, name FROM accounts ORDER BY id").fetchall()
    by_name = {str(row["name"]).strip().casefold(): int(row["id"]) for row in rows}
    by_id = {int(row["id"]): str(row["name"]) for row in rows}
    return by_name, by_id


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
    date_format: str = "auto",
    decimal_separator: str = ".",
    thousands_separator: str | None = ",",
    default_account_id: int | str | None = None,
) -> dict[str, Any]:
    """预览已解析 CSV 行，包含实际分类、金额和账本内/文件内重复提示。"""
    selected = _canonical_mapping(headers, mapping)
    direction = _positive_direction(amount_direction)
    parsed_date_format = _normalized_date_format(date_format)
    decimal_separator, thousands_separator = _amount_separators(decimal_separator, thousands_separator)
    report_rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int, str, int | None]] = set()
    with _database(db_path) as db:
        accounts_by_name, accounts_by_id = _account_rows(db)
        if default_account_id in (None, ""):
            default_account = None
        else:
            try:
                default_account = int(default_account_id)
            except (TypeError, ValueError) as exc:
                raise ValueError("默认账户编号无效") from exc
            if default_account not in accounts_by_id:
                raise ValueError(f"找不到账户：{default_account}")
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
                tx_date = _parse_import_date(str(raw.get(selected["date"]) or ""), parsed_date_format)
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
                        amount_cents = abs(_parse_import_money(income_text, decimal_separator, thousands_separator))
                    elif expense_text not in (None, ""):
                        amount_cents = -abs(_parse_import_money(expense_text, decimal_separator, thousands_separator))
                    else:
                        raise ValueError("金额不能为空")
                else:
                    amount_cents = _parse_import_money(amount_text, decimal_separator, thousands_separator)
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
                account_name = str(raw.get(selected["account"]) or "").strip() if selected["account"] else ""
                if account_name:
                    account_id = accounts_by_name.get(account_name.casefold())
                    if account_id is None:
                        raise ValueError(f"找不到匹配的账本账户：{account_name}")
                else:
                    account_id = default_account
            except (ValueError, TypeError) as exc:
                result.update(status="error", error=str(exc))
                report_rows.append(result)
                continue
            signature = (tx_date, description.casefold(), amount_cents, kind, account_id)
            duplicate = signature in seen or _duplicate_exists(db, tx_date, description, amount_cents, kind, account_id)
            seen.add(signature)
            result.update(
                status="duplicate" if duplicate else "ready",
                date=tx_date,
                description=description,
                amount_cents=amount_cents,
                amount=amount_cents / 100,
                category=category,
                note=str(raw.get(selected["note"]) or "").strip() if selected["note"] else "",
                kind=kind,
                account_id=account_id,
                account_name=accounts_by_id.get(account_id) if account_id is not None else None,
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
        "date_format": date_format or "auto",
        "decimal_separator": decimal_separator,
        "thousands_separator": thousands_separator or "",
        "rows": report_rows,
        "summary": summary,
    }


def preview_csv(
    db_path: str | Path,
    source: str | Path | bytes | bytearray,
    mapping: dict[str, Any] | None = None,
    amount_direction: str = "signed",
    encoding: str | None = None,
    date_format: str = "auto",
    decimal_separator: str = ".",
    thousands_separator: str | None = ",",
    default_account_id: int | str | None = None,
) -> dict[str, Any]:
    """读取 CSV 并生成可直接传给 commit_import 的导入预览。"""
    parsed = read_csv(source, encoding)
    preview = preview_import(
        db_path, parsed["headers"], parsed["rows"], mapping, amount_direction,
        date_format, decimal_separator, thousands_separator, default_account_id,
    )
    preview.update(encoding=parsed["encoding"], source_name=parsed["source_name"])
    return preview


def commit_import(
    db_path: str | Path,
    preview: dict[str, Any],
    source_name: str | None = None,
    row_overrides: list[dict[str, Any]] | None = None,
    skip_duplicates: bool = True,
) -> dict[str, Any]:
    """写入预览中的有效记录，可选择跳过标记为重复的行。"""
    if not isinstance(skip_duplicates, bool):
        raise ValueError("重复记录选项格式错误")
    overrides: dict[int, dict[str, str]] = {}
    if row_overrides is not None:
        if not isinstance(row_overrides, list):
            raise ValueError("逐行修改格式错误")
        ready_lines = {
            row.get("line_number") for row in preview.get("rows", [])
            if row.get("status") == "ready" or (not skip_duplicates and row.get("status") == "duplicate")
        }
        for override in row_overrides:
            if not isinstance(override, dict):
                raise ValueError("逐行修改格式错误")
            line_number = override.get("line_number")
            if isinstance(line_number, bool) or not isinstance(line_number, int) or line_number < 2:
                raise ValueError("逐行修改的 CSV 行号无效")
            if line_number not in ready_lines:
                raise ValueError(f"CSV 第 {line_number} 行不是可导入记录")
            if line_number in overrides:
                raise ValueError(f"CSV 第 {line_number} 行有重复的修改项")
            if set(override) - {"line_number", "category", "note"}:
                raise ValueError("逐行只能修改分类或备注")
            changes: dict[str, str] = {}
            for field in ("category", "note"):
                if field in override:
                    value = override[field]
                    if not isinstance(value, str):
                        raise ValueError(f"第 {line_number} 行的{ '分类' if field == 'category' else '备注' }格式错误")
                    changes[field] = value.strip() if field == "category" else value
            overrides[line_number] = changes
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
            if row.get("status") != "ready" and not (
                not skip_duplicates and row.get("status") == "duplicate"
            ):
                if row.get("status") == "duplicate":
                    duplicates += 1
                continue
            try:
                tx_date = _parse_date(str(row["date"]))
                description = str(row["description"]).strip()
                amount_cents = int(row["amount_cents"])
                kind = row.get("kind", "expense")
                raw_account_id = row.get("account_id")
                account_id = int(raw_account_id) if raw_account_id not in (None, "") else None
                changes = overrides.get(int(row.get("line_number", -1)), {})
                category = changes.get("category", str(row.get("category") or UNCATEGORIZED)).strip() or UNCATEGORIZED
                note = changes.get("note", str(row.get("note") or ""))
                if account_id is not None and not db.execute(
                    "SELECT 1 FROM accounts WHERE id = ?", (account_id,)
                ).fetchone():
                    raise ValueError(f"找不到账户：{account_id}")
                if skip_duplicates and _duplicate_exists(
                    db, tx_date, description, amount_cents, kind, account_id
                ):
                    duplicates += 1
                    continue
                fingerprint = "\x1f".join((tx_date, description.casefold(), str(amount_cents)))
                if account_id is not None:
                    fingerprint += f"\x1faccount:{account_id}"
                if kind == "refund":
                    fingerprint += "\x1frefund"
                if not skip_duplicates:
                    fingerprint += f"\x1fsource:{filename}\x1fline:{row.get('line_number', -1)}"
                source_hash = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()
                cursor = db.execute(
                    "INSERT OR IGNORE INTO transactions(date, description, amount_cents, category, source_hash, source_name, kind, account_id, note) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (tx_date, description, amount_cents, category, source_hash, filename, kind, account_id, note),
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
