"""交易小票、发票和付款凭证的本地存储。"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from pocket_ledger.database import connect


_CONTENT_TYPES = {
    ".avif": "image/avif",
    ".bmp": "image/bmp",
    ".gif": "image/gif",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
}


def _db(db_path: str | os.PathLike[str]) -> sqlite3.Connection:
    db = connect(db_path)
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS receipt_attachments (
            id INTEGER PRIMARY KEY,
            transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
            filename TEXT NOT NULL,
            content_type TEXT NOT NULL,
            data BLOB NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS receipt_attachments_transaction_idx "
        "ON receipt_attachments(transaction_id)"
    )
    db.commit()
    return db


def _transaction_id(value: int | str) -> int:
    if isinstance(value, bool):
        raise ValueError("交易编号无效")
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("交易编号无效") from exc
    if result < 1 or str(result) != str(value).strip():
        raise ValueError("交易编号无效")
    return result


def _file(filename: str, content_type: str, data: bytes) -> tuple[str, str, bytes]:
    """清理文件名并按扩展名确定允许的展示类型。"""
    cleaned = str(filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    cleaned = "".join(character for character in cleaned if ord(character) >= 32 and ord(character) != 127)
    suffix = Path(cleaned).suffix.lower()
    media_type = _CONTENT_TYPES.get(suffix)
    if not media_type:
        raise ValueError("仅支持常见图片和 PDF 文件")
    if not isinstance(data, bytes) or not data:
        raise ValueError("附件内容不能为空")
    return cleaned or ("凭证" + suffix), media_type, data


def _metadata(row: sqlite3.Row) -> dict[str, object]:
    return {
        "id": int(row["id"]),
        "transaction_id": int(row["transaction_id"]),
        "filename": str(row["filename"]),
        "content_type": str(row["content_type"]),
        "size_bytes": int(row["size_bytes"]),
    }


def list_for_transaction(
    db_path: str | os.PathLike[str], transaction_id: int | str
) -> list[dict[str, object]]:
    """返回交易附件元数据，不读取附件内容。"""
    db = _db(db_path)
    try:
        rows = db.execute(
            "SELECT id, transaction_id, filename, content_type, length(data) AS size_bytes "
            "FROM receipt_attachments WHERE transaction_id = ? ORDER BY id",
            (_transaction_id(transaction_id),),
        )
        return [_metadata(row) for row in rows]
    finally:
        db.close()


def attachment_counts(
    db_path: str | os.PathLike[str], transaction_ids: list[int] | None = None
) -> dict[int, int]:
    """返回交易附件数量，可用于给交易列表添加标记。"""
    db = _db(db_path)
    try:
        if transaction_ids is None:
            rows = db.execute(
                "SELECT transaction_id, count(*) AS attachment_count "
                "FROM receipt_attachments GROUP BY transaction_id"
            )
        else:
            ids = [_transaction_id(value) for value in transaction_ids]
            if not ids:
                return {}
            placeholders = ",".join("?" for _ in ids)
            rows = db.execute(
                "SELECT transaction_id, count(*) AS attachment_count "
                f"FROM receipt_attachments WHERE transaction_id IN ({placeholders}) "
                "GROUP BY transaction_id",
                ids,
            )
        return {int(row["transaction_id"]): int(row["attachment_count"]) for row in rows}
    finally:
        db.close()


def add_attachment(
    db_path: str | os.PathLike[str],
    transaction_id: int | str,
    filename: str,
    content_type: str,
    data: bytes,
) -> dict[str, object]:
    """将新附件写入本地账本，并返回其元数据。"""
    file_name, media_type, contents = _file(filename, content_type, data)
    db = _db(db_path)
    try:
        cursor = db.execute(
            "INSERT INTO receipt_attachments(transaction_id, filename, content_type, data) "
            "VALUES (?, ?, ?, ?)",
            (_transaction_id(transaction_id), file_name, media_type, sqlite3.Binary(contents)),
        )
        row = db.execute(
            "SELECT id, transaction_id, filename, content_type, length(data) AS size_bytes "
            "FROM receipt_attachments WHERE id = ?",
            (cursor.lastrowid,),
        ).fetchone()
        db.commit()
        return _metadata(row)
    finally:
        db.close()


def get_attachment(
    db_path: str | os.PathLike[str], attachment_id: int | str
) -> dict[str, object] | None:
    """读取附件元数据和二进制内容。"""
    db = _db(db_path)
    try:
        row = db.execute(
            "SELECT id, transaction_id, filename, content_type, length(data) AS size_bytes, data "
            "FROM receipt_attachments WHERE id = ?",
            (_transaction_id(attachment_id),),
        ).fetchone()
        if row is None:
            return None
        return {**_metadata(row), "data": bytes(row["data"])}
    finally:
        db.close()


def replace_attachment(
    db_path: str | os.PathLike[str],
    attachment_id: int | str,
    filename: str,
    content_type: str,
    data: bytes,
) -> dict[str, object] | None:
    """替换指定附件的文件和名称。"""
    file_name, media_type, contents = _file(filename, content_type, data)
    db = _db(db_path)
    try:
        cursor = db.execute(
            "UPDATE receipt_attachments SET filename = ?, content_type = ?, data = ? WHERE id = ?",
            (file_name, media_type, sqlite3.Binary(contents), _transaction_id(attachment_id)),
        )
        if cursor.rowcount == 0:
            db.commit()
            return None
        row = db.execute(
            "SELECT id, transaction_id, filename, content_type, length(data) AS size_bytes "
            "FROM receipt_attachments WHERE id = ?",
            (_transaction_id(attachment_id),),
        ).fetchone()
        db.commit()
        return _metadata(row)
    finally:
        db.close()


def delete_attachment(
    db_path: str | os.PathLike[str], attachment_id: int | str
) -> bool:
    """删除指定附件。"""
    db = _db(db_path)
    try:
        cursor = db.execute(
            "DELETE FROM receipt_attachments WHERE id = ?",
            (_transaction_id(attachment_id),),
        )
        db.commit()
        return cursor.rowcount > 0
    finally:
        db.close()


__all__ = [
    "add_attachment",
    "attachment_counts",
    "delete_attachment",
    "get_attachment",
    "list_for_transaction",
    "replace_attachment",
]
