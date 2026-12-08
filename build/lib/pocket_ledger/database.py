"""连接并初始化口袋账本的现有 SQLite 数据库。"""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3


def default_db_path() -> Path:
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return data_home / "pocket-ledger" / "ledger.sqlite3"


def connect(db_path: str | os.PathLike[str] | None = None) -> sqlite3.Connection:
    """连接到账本主库，由 Ledger 的同一套结构承载交易、预算与拆分。"""
    selected = db_path or os.environ.get("POCKET_LEDGER_DB") or default_db_path()
    path = os.fspath(selected)
    if path != ":memory:":
        path = os.fspath(Path(path).expanduser())
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    from pocket_ledger.store import Ledger

    Ledger._initialize(conn)
    conn.commit()
    return conn
