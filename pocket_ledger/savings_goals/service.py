"""将储蓄目标及每次存入记录保存在本地 SQLite 账本中。"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path

from pocket_ledger.database import default_db_path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _positive_cents(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{label}必须是大于零的整数分")
    return value


def _iso_date(value: object | None, label: str, *, default_today: bool = False) -> str | None:
    if value is None or value == "":
        return date.today().isoformat() if default_today else None
    if not isinstance(value, str):
        raise ValueError(f"{label}须使用 YYYY-MM-DD 格式")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{label}须使用有效的 YYYY-MM-DD 日期") from exc
    if parsed.isoformat() != value:
        raise ValueError(f"{label}须使用 YYYY-MM-DD 格式")
    return value


def _positive_id(value: object) -> int:
    if isinstance(value, bool):
        raise ValueError("目标编号无效")
    try:
        goal_id = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ValueError("目标编号无效") from exc
    if goal_id <= 0 or (isinstance(value, str) and str(goal_id) != value.strip()):
        raise ValueError("目标编号无效")
    return goal_id


def _clean_name(value: object) -> str:
    name = str(value or "").strip()
    if not name:
        raise ValueError("目标名称不能为空")
    if len(name) > 100:
        raise ValueError("目标名称不能超过 100 个字符")
    return name


class SavingsGoalStore:
    """储蓄目标存储；进度由目标关联的存入记录实时汇总。"""

    def __init__(self, db_path: str | Path | None = None):
        selected = db_path or default_db_path()
        self.db_path = Path(selected).expanduser() if str(selected) != ":memory:" else Path(":memory:")
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS savings_goals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    target_cents INTEGER NOT NULL CHECK (target_cents > 0),
                    target_date TEXT,
                    archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS savings_deposits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    goal_id INTEGER NOT NULL REFERENCES savings_goals(id) ON DELETE CASCADE,
                    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                    deposited_on TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS savings_deposits_goal_date
                    ON savings_deposits(goal_id, deposited_on, id);
                """
            )

    @contextmanager
    def _connection(self):
        db = sqlite3.connect(str(self.db_path))
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _goal_dict(db: sqlite3.Connection, row: sqlite3.Row) -> dict[str, object]:
        goal_id = int(row["id"])
        deposited_cents = int(db.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) FROM savings_deposits WHERE goal_id = ?",
            (goal_id,),
        ).fetchone()[0])
        target_cents = int(row["target_cents"])
        return {
            "id": goal_id,
            "name": row["name"],
            "target_cents": target_cents,
            "target_date": row["target_date"],
            "archived": bool(row["archived"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "deposited_cents": deposited_cents,
            "remaining_cents": max(0, target_cents - deposited_cents),
            "progress": min(1.0, deposited_cents / target_cents),
            "completed": deposited_cents >= target_cents,
        }

    def _require_goal(self, db: sqlite3.Connection, goal_id: object) -> sqlite3.Row:
        goal_id = _positive_id(goal_id)
        row = db.execute("SELECT * FROM savings_goals WHERE id = ?", (goal_id,)).fetchone()
        if row is None:
            raise ValueError("找不到这个储蓄目标")
        return row

    def create_goal(
        self, name: object, target_cents: object, target_date: object | None = None
    ) -> dict[str, object]:
        """创建目标；金额使用整数分，期限可省略。"""
        name = _clean_name(name)
        target_cents = _positive_cents(target_cents, "目标金额")
        normalized_date = _iso_date(target_date, "目标期限")
        now = _now()
        with self._connection() as db:
            cursor = db.execute(
                "INSERT INTO savings_goals(name, target_cents, target_date, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (name, target_cents, normalized_date, now, now),
            )
            row = db.execute("SELECT * FROM savings_goals WHERE id = ?", (cursor.lastrowid,)).fetchone()
            return self._goal_dict(db, row)

    def edit_goal(
        self,
        goal_id: object,
        *,
        name: object | None = None,
        target_cents: object | None = None,
        target_date: object | None = None,
        clear_target_date: bool = False,
    ) -> dict[str, object]:
        """编辑名称、金额或期限；已有存入记录会保留。"""
        if clear_target_date and target_date is not None:
            raise ValueError("不能同时设置和清除目标期限")
        with self._connection() as db:
            row = self._require_goal(db, goal_id)
            if row["archived"]:
                raise ValueError("已归档目标不能编辑")
            normalized_name = _clean_name(name) if name is not None else row["name"]
            normalized_cents = (
                _positive_cents(target_cents, "目标金额")
                if target_cents is not None else int(row["target_cents"])
            )
            if clear_target_date:
                normalized_date = None
            elif target_date is not None:
                normalized_date = _iso_date(target_date, "目标期限")
            else:
                normalized_date = row["target_date"]
            db.execute(
                "UPDATE savings_goals SET name = ?, target_cents = ?, target_date = ?, updated_at = ? "
                "WHERE id = ?",
                (normalized_name, normalized_cents, normalized_date, _now(), int(row["id"])),
            )
            updated = db.execute("SELECT * FROM savings_goals WHERE id = ?", (int(row["id"]),)).fetchone()
            return self._goal_dict(db, updated)

    def archive_goal(self, goal_id: object) -> dict[str, object]:
        """归档目标；保留目标及存入记录供查看。"""
        with self._connection() as db:
            row = self._require_goal(db, goal_id)
            if not row["archived"]:
                db.execute(
                    "UPDATE savings_goals SET archived = 1, updated_at = ? WHERE id = ?",
                    (_now(), int(row["id"])),
                )
            archived = db.execute("SELECT * FROM savings_goals WHERE id = ?", (int(row["id"]),)).fetchone()
            return self._goal_dict(db, archived)

    def add_deposit(
        self,
        goal_id: object,
        amount_cents: object,
        deposited_on: object | None = None,
        note: object = "",
    ) -> dict[str, object]:
        """为未归档目标记录一笔存入，日期默认为今天。"""
        amount_cents = _positive_cents(amount_cents, "存入金额")
        deposited_on = _iso_date(deposited_on, "存入日期", default_today=True)
        note = str(note or "").strip()
        if len(note) > 300:
            raise ValueError("存入备注不能超过 300 个字符")
        with self._connection() as db:
            goal = self._require_goal(db, goal_id)
            if goal["archived"]:
                raise ValueError("已归档目标不能继续存入")
            cursor = db.execute(
                "INSERT INTO savings_deposits(goal_id, amount_cents, deposited_on, note, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (int(goal["id"]), amount_cents, deposited_on, note, _now()),
            )
            row = db.execute("SELECT * FROM savings_deposits WHERE id = ?", (cursor.lastrowid,)).fetchone()
            return self._deposit_dict(row)

    @staticmethod
    def _deposit_dict(row: sqlite3.Row) -> dict[str, object]:
        return {
            "id": int(row["id"]),
            "goal_id": int(row["goal_id"]),
            "amount_cents": int(row["amount_cents"]),
            "deposited_on": row["deposited_on"],
            "note": row["note"],
            "created_at": row["created_at"],
        }

    def get_goal(self, goal_id: object) -> dict[str, object] | None:
        """按编号读取目标及实时进度；不存在时返回 None。"""
        goal_id = _positive_id(goal_id)
        with self._connection() as db:
            row = db.execute("SELECT * FROM savings_goals WHERE id = ?", (goal_id,)).fetchone()
            return self._goal_dict(db, row) if row is not None else None

    def list_goals(self, include_archived: bool = False) -> list[dict[str, object]]:
        """按活跃优先、最近修改优先返回目标及进度。"""
        with self._connection() as db:
            if include_archived:
                rows = db.execute(
                    "SELECT * FROM savings_goals ORDER BY archived, updated_at DESC, id DESC"
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM savings_goals WHERE archived = 0 ORDER BY updated_at DESC, id DESC"
                ).fetchall()
            return [self._goal_dict(db, row) for row in rows]

    def list_deposits(self, goal_id: object) -> list[dict[str, object]]:
        """按日期倒序读取目标的全部存入记录。"""
        goal_id = _positive_id(goal_id)
        with self._connection() as db:
            self._require_goal(db, goal_id)
            rows = db.execute(
                "SELECT * FROM savings_deposits WHERE goal_id = ? ORDER BY deposited_on DESC, id DESC",
                (goal_id,),
            ).fetchall()
            return [self._deposit_dict(row) for row in rows]

    def monthly_summary(self, goal_id: object) -> list[dict[str, object]]:
        """按月份汇总目标的存入金额和笔数，包含没有连续存入的月份。"""
        goal_id = _positive_id(goal_id)
        with self._connection() as db:
            self._require_goal(db, goal_id)
            rows = db.execute(
                "SELECT substr(deposited_on, 1, 7) AS month, SUM(amount_cents) AS amount_cents, "
                "COUNT(*) AS count FROM savings_deposits WHERE goal_id = ? "
                "GROUP BY substr(deposited_on, 1, 7) ORDER BY month",
                (goal_id,),
            ).fetchall()
            return [
                {"month": row["month"], "amount_cents": int(row["amount_cents"]), "count": int(row["count"])}
                for row in rows
            ]
