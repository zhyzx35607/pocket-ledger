"""SQLite-backed recurring bill storage and schedule calculations."""

from __future__ import annotations

import calendar
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterator

from pocket_ledger.database import connect as connect_ledger, default_db_path
from pocket_ledger.store import Ledger as TransactionLedger


CADENCES = {"weekly", "monthly", "yearly"}
MONTH_END_RULE = "月度和年度账单保留原定日；目标月份没有该日期时，该期安排在当月最后一天，后续月份恢复原定日。"
_UNSET = object()


def _date(value: str | date) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("日期须采用 YYYY-MM-DD 格式") from exc


def next_due_date(current: str | date, cadence: str, anchor_day: int | None = None) -> date:
    """计算下一次付款日；月末截短时仍保留原始日作为后续锚点。"""
    current = _date(current)
    if cadence not in CADENCES:
        raise ValueError("周期须为 weekly、monthly 或 yearly")
    if cadence == "weekly":
        return current + timedelta(days=7)
    anchor_day = anchor_day or current.day
    if cadence == "monthly":
        year, month = current.year + (current.month == 12), current.month % 12 + 1
        return date(year, month, min(anchor_day, calendar.monthrange(year, month)[1]))
    year = current.year + 1
    return date(year, current.month, min(anchor_day, calendar.monthrange(year, current.month)[1]))


def _first_due_on_or_after(
    due: date,
    target: date,
    cadence: str,
    anchor_day: int,
) -> date:
    """直接定位目标日期后的首期，避免逐期遍历很久以前的日期。"""
    if due >= target:
        return due
    if cadence == "weekly":
        periods = (target - due).days
        return due + timedelta(days=((periods + 6) // 7) * 7)
    if cadence == "monthly":
        due_month = due.year * 12 + due.month - 1
        target_month = target.year * 12 + target.month - 1
        offset = max(0, target_month - due_month)
        year, month_index = divmod(due_month + offset, 12)
        month = month_index + 1
        candidate = date(year, month, min(anchor_day, calendar.monthrange(year, month)[1]))
        if candidate < target:
            year, month_index = divmod(due_month + offset + 1, 12)
            month = month_index + 1
            candidate = date(year, month, min(anchor_day, calendar.monthrange(year, month)[1]))
        return candidate
    offset = max(0, target.year - due.year)
    candidate = date(
        due.year + offset,
        due.month,
        min(anchor_day, calendar.monthrange(due.year + offset, due.month)[1]),
    )
    if candidate < target:
        year = due.year + offset + 1
        candidate = date(year, due.month, min(anchor_day, calendar.monthrange(year, due.month)[1]))
    return candidate


class Ledger:
    """本地账本。交易以分存储；固定账单预计金额不会写入交易表。"""

    def __init__(self, db_path: str | Path | None = None):
        if db_path is None:
            db_path = os.environ.get("POCKET_LEDGER_DB") or default_db_path()
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
            self.db_path = str(Path(self.db_path).expanduser())
        self._memory_db = None
        if self.db_path == ":memory:":
            self._memory_db = sqlite3.connect(":memory:")
            self._memory_db.row_factory = sqlite3.Row
            TransactionLedger._initialize(self._memory_db)
            self._initialize_bills(self._memory_db)
        else:
            with self._connect() as db:
                self._initialize_bills(db)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        if self._memory_db is not None:
            try:
                yield self._memory_db
                self._memory_db.commit()
            except Exception:
                self._memory_db.rollback()
                raise
            return
        # 账单和已有交易共用同一账本数据库，保证网页与 CLI 看到同一份数据。
        db = connect_ledger(self.db_path)
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _initialize_bills(db: sqlite3.Connection) -> None:
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS bills (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
                kind TEXT NOT NULL DEFAULT 'expense' CHECK(kind IN ('expense', 'income')),
                category TEXT NOT NULL DEFAULT '固定支出',
                cadence TEXT NOT NULL CHECK(cadence IN ('weekly', 'monthly', 'yearly')),
                next_due_date TEXT NOT NULL,
                first_due_date TEXT NOT NULL,
                end_date TEXT,
                anchor_day INTEGER NOT NULL CHECK(anchor_day BETWEEN 1 AND 31),
                account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
                source_transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
                paused INTEGER NOT NULL DEFAULT 0 CHECK(paused IN (0, 1)),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS bill_payments (
                id INTEGER PRIMARY KEY,
                bill_id INTEGER NOT NULL REFERENCES bills(id) ON DELETE CASCADE,
                transaction_id INTEGER NOT NULL UNIQUE REFERENCES transactions(id) ON DELETE CASCADE,
                occurrence_date TEXT NOT NULL,
                generated INTEGER NOT NULL DEFAULT 0 CHECK(generated IN (0, 1)),
                linked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(bill_id, occurrence_date)
            );
            CREATE TABLE IF NOT EXISTS bill_skips (
                id INTEGER PRIMARY KEY,
                bill_id INTEGER NOT NULL REFERENCES bills(id) ON DELETE CASCADE,
                occurrence_date TEXT NOT NULL,
                skipped_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(bill_id, occurrence_date)
            );
            """
        )
        payment_columns = {row["name"] for row in db.execute("PRAGMA table_info(bill_payments)")}
        if "generated" not in payment_columns:
            db.execute("ALTER TABLE bill_payments ADD COLUMN generated INTEGER NOT NULL DEFAULT 0")
        # Existing ledgers keep their bills and gain the recurring transaction
        # attributes with the same defaults used before income schedules existed.
        columns = {row["name"] for row in db.execute("PRAGMA table_info(bills)")}
        if "kind" not in columns:
            db.execute("ALTER TABLE bills ADD COLUMN kind TEXT NOT NULL DEFAULT 'expense'")
        if "category" not in columns:
            db.execute("ALTER TABLE bills ADD COLUMN category TEXT NOT NULL DEFAULT '固定支出'")
        if "account_id" not in columns:
            db.execute("ALTER TABLE bills ADD COLUMN account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL")
        # ``first_due_date`` records the immutable beginning of a bill's
        # schedule.  Older databases did not have this column, so add it as
        # nullable first and backfill it from the earliest known occurrence.
        # A bill with no payment or skip history has no stronger evidence than
        # its current next due date.
        if "first_due_date" not in columns:
            db.execute("ALTER TABLE bills ADD COLUMN first_due_date TEXT")
        if "end_date" not in columns:
            db.execute("ALTER TABLE bills ADD COLUMN end_date TEXT")
        rows = db.execute(
            "SELECT id, next_due_date FROM bills WHERE first_due_date IS NULL OR first_due_date = ''"
        ).fetchall()
        for row in rows:
            earliest = db.execute(
                """SELECT MIN(occurrence_date) AS occurrence_date FROM (
                       SELECT occurrence_date FROM bill_payments WHERE bill_id = ?
                       UNION ALL
                       SELECT occurrence_date FROM bill_skips WHERE bill_id = ?
                   )""",
                (row["id"], row["id"]),
            ).fetchone()["occurrence_date"]
            db.execute(
                "UPDATE bills SET first_due_date = ? WHERE id = ?",
                (earliest or row["next_due_date"], row["id"]),
            )

    @staticmethod
    def _dict(row: sqlite3.Row | None) -> dict | None:
        return dict(row) if row is not None else None

    @staticmethod
    def _valid_cadence(cadence: str) -> None:
        if cadence not in CADENCES:
            raise ValueError("周期须为 weekly、monthly 或 yearly")

    @staticmethod
    def _valid_amount(amount_cents: int) -> None:
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) or amount_cents <= 0:
            raise ValueError("账单金额须为大于零的整数分")

    @staticmethod
    def _validate_end_date(end_date: str | date | None, first_due: date) -> str | None:
        if end_date is None:
            return None
        normalized_end_date = _date(end_date)
        if normalized_end_date < first_due:
            raise ValueError("结束日期不能早于首次账期")
        return normalized_end_date.isoformat()

    @staticmethod
    def _ensure_occurrence_within_end_date(bill: sqlite3.Row, occurrence: date) -> None:
        end_date = bill["end_date"]
        if end_date is not None and occurrence > _date(end_date):
            raise ValueError(f"固定账单已于 {end_date} 结束，无法处理该账期")

    def add_transaction(
        self,
        tx_date: str | date,
        description: str,
        amount_cents: int,
        category: str = "固定支出",
    ) -> dict:
        tx_date = _date(tx_date).isoformat()
        description = description.strip()
        if not description:
            raise ValueError("交易说明不能为空")
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int):
            raise ValueError("交易金额须以整数分表示")
        category = category.strip()
        if not category:
            raise ValueError("交易分类不能为空")
        with self._connect() as db:
            cursor = db.execute(
                "INSERT INTO transactions(date, description, amount_cents, category, source_hash, kind) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (tx_date, description, amount_cents, category, uuid.uuid4().hex,
                 "income" if amount_cents > 0 else "expense"),
            )
            return self._dict(db.execute("SELECT * FROM transactions WHERE id = ?", (cursor.lastrowid,)).fetchone())

    def list_transactions(self, limit: int = 100) -> list[dict]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM transactions ORDER BY date DESC, id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(row) for row in rows]

    def get_transaction(self, transaction_id: int) -> dict | None:
        with self._connect() as db:
            return self._dict(db.execute("SELECT * FROM transactions WHERE id = ?", (transaction_id,)).fetchone())

    def create_bill(
        self,
        name: str,
        amount_cents: int,
        cadence: str,
        next_due: str | date,
        source_transaction_id: int | None = None,
        kind: str = "expense",
        category: str | None = None,
        account_id: int | None = None,
        end_date: str | date | None = None,
    ) -> dict:
        name = name.strip()
        due = _date(next_due)
        normalized_end_date = self._validate_end_date(end_date, due)
        if not name:
            raise ValueError("账单名称不能为空")
        self._valid_amount(amount_cents)
        self._valid_cadence(cadence)
        if kind not in {"expense", "income"}:
            raise ValueError("收支类型须为 expense 或 income")
        category = (category or ("固定支出" if kind == "expense" else "固定收入")).strip()
        if not category:
            raise ValueError("账单分类不能为空")
        with self._connect() as db:
            if account_id is not None and (
                isinstance(account_id, bool) or not isinstance(account_id, int) or account_id <= 0
            ):
                raise ValueError("账户编号须为正整数")
            if account_id is not None and not db.execute(
                "SELECT 1 FROM accounts WHERE id = ?", (account_id,)
            ).fetchone():
                raise ValueError(f"找不到账户：{account_id}")
            if source_transaction_id is not None:
                if isinstance(source_transaction_id, bool) or not isinstance(source_transaction_id, int):
                    raise ValueError("来源交易编号须为整数")
                source = db.execute(
                    "SELECT amount_cents FROM transactions WHERE id = ?", (source_transaction_id,)
                ).fetchone()
                if source is None:
                    raise ValueError("找不到来源交易")
                if source["amount_cents"] == 0 or (source["amount_cents"] < 0) != (kind == "expense"):
                    raise ValueError("来源交易的收支类型与固定账单不一致")
            cursor = db.execute(
                """INSERT INTO bills(name, amount_cents, kind, category, cadence, next_due_date,
                                      first_due_date, end_date, anchor_day, account_id, source_transaction_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (name, amount_cents, kind, category, cadence, due.isoformat(), due.isoformat(),
                 normalized_end_date, due.day, account_id, source_transaction_id),
            )
            return self._dict(db.execute("SELECT * FROM bills WHERE id = ?", (cursor.lastrowid,)).fetchone())

    def get_bill(self, bill_id: int) -> dict | None:
        with self._connect() as db:
            return self._dict(db.execute("SELECT * FROM bills WHERE id = ?", (bill_id,)).fetchone())

    def list_bills(self, include_paused: bool = True) -> list[dict]:
        query = "SELECT * FROM bills"
        if not include_paused:
            query += " WHERE paused = 0"
        query += " ORDER BY next_due_date, id"
        with self._connect() as db:
            return [dict(row) for row in db.execute(query).fetchall()]

    def edit_bill(
        self,
        bill_id: int,
        *,
        name: str | None = None,
        amount_cents: int | None = None,
        cadence: str | None = None,
        next_due: str | date | None = None,
        kind: str | None = None,
        category: str | None = None,
        account_id: int | None | object = _UNSET,
        end_date: str | date | None | object = _UNSET,
    ) -> dict:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            bill = db.execute("SELECT * FROM bills WHERE id = ?", (bill_id,)).fetchone()
            if bill is None:
                raise ValueError("找不到固定账单")
            new_name = bill["name"] if name is None else name.strip()
            new_amount = bill["amount_cents"] if amount_cents is None else amount_cents
            new_cadence = bill["cadence"] if cadence is None else cadence
            new_kind = bill["kind"] if kind is None else kind
            new_category = bill["category"] if category is None else category.strip()
            new_account_id = bill["account_id"] if account_id is _UNSET else account_id
            new_end_date = bill["end_date"] if end_date is _UNSET else end_date
            if category is None and new_kind != bill["kind"] and bill["category"] in {"固定支出", "固定收入"}:
                new_category = "固定支出" if new_kind == "expense" else "固定收入"
            due = _date(bill["next_due_date"] if next_due is None else next_due)
            new_end_date = self._validate_end_date(new_end_date, _date(bill["first_due_date"]))
            if not new_name:
                raise ValueError("账单名称不能为空")
            self._valid_amount(new_amount)
            self._valid_cadence(new_cadence)
            if new_kind not in {"expense", "income"}:
                raise ValueError("收支类型须为 expense 或 income")
            if not new_category:
                raise ValueError("账单分类不能为空")
            if new_account_id is not None and (
                isinstance(new_account_id, bool) or not isinstance(new_account_id, int) or new_account_id <= 0
            ):
                raise ValueError("账户编号须为正整数")
            if new_account_id is not None and not db.execute(
                "SELECT 1 FROM accounts WHERE id = ?", (new_account_id,)
            ).fetchone():
                raise ValueError(f"找不到账户：{new_account_id}")
            anchor_day = bill["anchor_day"]
            if next_due is not None:
                month_end = calendar.monthrange(due.year, due.month)[1]
                anchor_day = anchor_day if due.day == month_end and due.day < anchor_day else due.day
            db.execute(
                "UPDATE bills SET name = ?, amount_cents = ?, kind = ?, category = ?, cadence = ?, "
                "next_due_date = ?, end_date = ?, anchor_day = ?, account_id = ? WHERE id = ?",
                (new_name, new_amount, new_kind, new_category, new_cadence, due.isoformat(), new_end_date,
                 anchor_day, new_account_id, bill_id),
            )
            return self._dict(db.execute("SELECT * FROM bills WHERE id = ?", (bill_id,)).fetchone())

    def set_paused(self, bill_id: int, paused: bool = True) -> dict:
        with self._connect() as db:
            result = db.execute("UPDATE bills SET paused = ? WHERE id = ?", (int(paused), bill_id))
            if not result.rowcount:
                raise ValueError("找不到固定账单")
        return self.get_bill(bill_id)

    def delete_bill(self, bill_id: int) -> None:
        with self._connect() as db:
            result = db.execute("DELETE FROM bills WHERE id = ?", (bill_id,))
            if not result.rowcount:
                raise ValueError("找不到固定账单")

    def skip_occurrence(
        self,
        bill_id: int,
        occurrence_date: str | date | None = None,
    ) -> dict:
        """跳过当前一期，不创建真实交易，并推进到下个周期。"""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            bill = db.execute("SELECT * FROM bills WHERE id = ?", (bill_id,)).fetchone()
            if bill is None:
                raise ValueError("找不到固定账单")
            if bill["paused"]:
                raise ValueError("固定账单已停用，无法跳过")
            due = _date(bill["next_due_date"])
            occurrence = due if occurrence_date is None else _date(occurrence_date)
            if occurrence != due:
                raise ValueError(f"只能跳过下一期账单：{due.isoformat()}")
            self._ensure_occurrence_within_end_date(bill, occurrence)
            if db.execute(
                "SELECT 1 FROM bill_payments WHERE bill_id = ? AND occurrence_date = ?",
                (bill_id, occurrence.isoformat()),
            ).fetchone():
                raise ValueError("这期账单已经关联了实际交易")
            if db.execute(
                "SELECT 1 FROM bill_skips WHERE bill_id = ? AND occurrence_date = ?",
                (bill_id, occurrence.isoformat()),
            ).fetchone():
                raise ValueError("这期账单已经跳过，请先重开再关联交易")
            db.execute(
                "INSERT INTO bill_skips(bill_id, occurrence_date) VALUES (?, ?)",
                (bill_id, occurrence.isoformat()),
            )
            following = next_due_date(occurrence, bill["cadence"], bill["anchor_day"])
            db.execute("UPDATE bills SET next_due_date = ? WHERE id = ?", (following.isoformat(), bill_id))
            return {
                "bill_id": bill_id,
                "occurrence_date": occurrence.isoformat(),
                "next_due_date": following.isoformat(),
                "status": "skipped",
            }

    def reopen_skipped_occurrence(self, bill_id: int, occurrence_date: str | date) -> dict:
        """重开最近跳过的一期，使其重新成为待处理账单。"""
        occurrence = _date(occurrence_date)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            bill = db.execute("SELECT * FROM bills WHERE id = ?", (bill_id,)).fetchone()
            if bill is None:
                raise ValueError("找不到固定账单")
            skipped = db.execute(
                "SELECT id FROM bill_skips WHERE bill_id = ? AND occurrence_date = ?",
                (bill_id, occurrence.isoformat()),
            ).fetchone()
            if skipped is None:
                raise ValueError("找不到这期已跳过的账单")
            self._ensure_occurrence_within_end_date(bill, occurrence)
            later = db.execute(
                "SELECT 1 FROM bill_payments WHERE bill_id = ? AND occurrence_date > ? "
                "UNION ALL SELECT 1 FROM bill_skips WHERE bill_id = ? AND occurrence_date > ? LIMIT 1",
                (bill_id, occurrence.isoformat(), bill_id, occurrence.isoformat()),
            ).fetchone()
            if later:
                raise ValueError("已有后续账期完成处理，无法重开这期账单")
            db.execute("DELETE FROM bill_skips WHERE id = ?", (skipped["id"],))
            db.execute(
                "UPDATE bills SET next_due_date = ? WHERE id = ?",
                (occurrence.isoformat(), bill_id),
            )
            return {
                "bill_id": bill_id,
                "occurrence_date": occurrence.isoformat(),
                "next_due_date": occurrence.isoformat(),
                "status": "pending",
            }

    def link_payment(
        self,
        bill_id: int,
        transaction_id: int,
        occurrence_date: str | date | None = None,
    ) -> dict:
        """关联真实交易并推进下次付款日；交易本身不会被重复创建。"""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            bill = db.execute("SELECT * FROM bills WHERE id = ?", (bill_id,)).fetchone()
            tx = db.execute("SELECT * FROM transactions WHERE id = ?", (transaction_id,)).fetchone()
            if bill is None:
                raise ValueError("找不到固定账单")
            if tx is None:
                raise ValueError("找不到真实交易")
            if tx["kind"] != bill["kind"]:
                raise ValueError("真实交易的收支类型与固定账单不一致")
            occurrence = _date(occurrence_date) if occurrence_date is not None else _date(bill["next_due_date"])
            self._ensure_occurrence_within_end_date(bill, occurrence)
            if db.execute(
                "SELECT 1 FROM bill_payments WHERE bill_id = ? AND occurrence_date = ?",
                (bill_id, occurrence.isoformat()),
            ).fetchone():
                raise ValueError("这期账单已经关联了实际交易")
            if db.execute(
                "SELECT 1 FROM bill_payments WHERE transaction_id = ?", (transaction_id,)
            ).fetchone():
                raise ValueError("这笔真实交易已经关联到固定账单")
            if db.execute(
                "SELECT 1 FROM bill_skips WHERE bill_id = ? AND occurrence_date = ?",
                (bill_id, occurrence.isoformat()),
            ).fetchone():
                raise ValueError("这期账单已经跳过，请先重开再关联交易")
            db.execute(
                "INSERT INTO bill_payments(bill_id, transaction_id, occurrence_date) VALUES (?, ?, ?)",
                (bill_id, transaction_id, occurrence.isoformat()),
            )
            current = _date(bill["next_due_date"])
            if occurrence >= current:
                next_due = next_due_date(occurrence, bill["cadence"], bill["anchor_day"])
                db.execute("UPDATE bills SET next_due_date = ? WHERE id = ?", (next_due.isoformat(), bill_id))
            row = db.execute(
                """SELECT p.*, t.date AS transaction_date, t.description AS transaction_description,
                          t.amount_cents AS transaction_amount_cents
                   FROM bill_payments p JOIN transactions t ON t.id = p.transaction_id
                   WHERE p.bill_id = ? AND p.transaction_id = ?""",
                (bill_id, transaction_id),
            ).fetchone()
            return dict(row)

    def generate_payment(
        self,
        bill_id: int,
        occurrence_date: str | date | None = None,
        amount_cents: int | None = None,
        transaction_date: str | date | None = None,
        account_id: int | None | object = _UNSET,
        category: str | None = None,
    ) -> dict:
        """确认下一期账单，原子创建真实交易并推进周期。"""
        if amount_cents is not None:
            self._valid_amount(amount_cents)
        if account_id is not _UNSET and account_id is not None and (
            isinstance(account_id, bool) or not isinstance(account_id, int) or account_id <= 0
        ):
            raise ValueError("账户编号须为正整数")
        if category is not None and not isinstance(category, str):
            raise ValueError("交易分类须为文字")
        with self._connect() as db:
            # Serialize the existence check and insert so concurrent confirmations
            # cannot create two transactions for the same bill period.
            db.execute("BEGIN IMMEDIATE")
            bill = db.execute("SELECT * FROM bills WHERE id = ?", (bill_id,)).fetchone()
            if bill is None:
                raise ValueError("找不到固定账单")
            if bill["paused"]:
                raise ValueError("固定账单已暂停，无法生成交易")
            selected_account_id = bill["account_id"] if account_id is _UNSET else account_id
            due = _date(bill["next_due_date"])
            occurrence = due if occurrence_date is None else _date(occurrence_date)
            if occurrence != due:
                raise ValueError(f"只能生成下一期账单：{due.isoformat()}")
            self._ensure_occurrence_within_end_date(bill, occurrence)
            if db.execute(
                "SELECT 1 FROM bill_payments WHERE bill_id = ? AND occurrence_date = ?",
                (bill_id, occurrence.isoformat()),
            ).fetchone():
                raise ValueError("这期账单已经生成或关联了实际交易")
            if db.execute(
                "SELECT 1 FROM bill_skips WHERE bill_id = ? AND occurrence_date = ?",
                (bill_id, occurrence.isoformat()),
            ).fetchone():
                raise ValueError("这期账单已经跳过，请先重开再确认付款")
            transaction_day = _date(transaction_date) if transaction_date is not None else occurrence
            amount = int(bill["amount_cents"] if amount_cents is None else amount_cents)
            signed_amount = -amount if bill["kind"] == "expense" else amount
            transaction_category = bill["category"] if category is None else category.strip()
            if not transaction_category:
                raise ValueError("交易分类不能为空")
            if selected_account_id is not None and not db.execute(
                "SELECT 1 FROM accounts WHERE id = ?", (selected_account_id,)
            ).fetchone():
                raise ValueError(f"找不到账户：{selected_account_id}")
            cursor = db.execute(
                """INSERT INTO transactions(date, description, amount_cents, category, source_hash,
                                             account_id, kind)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (transaction_day.isoformat(), bill["name"], signed_amount, transaction_category,
                 uuid.uuid4().hex, selected_account_id, bill["kind"]),
            )
            transaction_id = cursor.lastrowid
            db.execute(
                "INSERT INTO bill_payments(bill_id, transaction_id, occurrence_date, generated) VALUES (?, ?, ?, 1)",
                (bill_id, transaction_id, occurrence.isoformat()),
            )
            following = next_due_date(occurrence, bill["cadence"], bill["anchor_day"])
            db.execute("UPDATE bills SET next_due_date = ? WHERE id = ?", (following.isoformat(), bill_id))
            return dict(db.execute(
                """SELECT p.*, b.name AS bill_name, b.kind AS bill_kind,
                          t.date AS transaction_date, t.description AS transaction_description,
                          t.amount_cents AS transaction_amount_cents, t.category AS transaction_category,
                          t.kind AS transaction_kind,
                          t.account_id AS transaction_account_id
                   FROM bill_payments p JOIN bills b ON b.id = p.bill_id
                   JOIN transactions t ON t.id = p.transaction_id
                   WHERE p.transaction_id = ?""",
                (transaction_id,),
            ).fetchone())

    def unlink_payment(
        self,
        bill_id: int,
        transaction_id: int | str | date | None = None,
        occurrence_date: str | date | None = None,
    ) -> None:
        # Accept the transaction ID used by CLI/UI, or an occurrence date for callers
        # that identify the monthly cycle directly.
        if occurrence_date is None and isinstance(transaction_id, (str, date)):
            occurrence_date, transaction_id = transaction_id, None
        if transaction_id is None and occurrence_date is None:
            raise ValueError("请指定要解除关联的交易或付款日期")
        with self._connect() as db:
            if transaction_id is not None:
                payment = db.execute(
                    "SELECT * FROM bill_payments WHERE bill_id = ? AND transaction_id = ?",
                    (bill_id, transaction_id),
                ).fetchone()
            else:
                occurrence_date = _date(occurrence_date)
                payment = db.execute(
                    "SELECT * FROM bill_payments WHERE bill_id = ? AND occurrence_date = ?",
                    (bill_id, occurrence_date.isoformat()),
                ).fetchone()
            if payment is None:
                raise ValueError("找不到这笔关联")
            occurrence = _date(payment["occurrence_date"])
            db.execute("DELETE FROM bill_payments WHERE id = ?", (payment["id"],))
            bill = db.execute("SELECT * FROM bills WHERE id = ?", (bill_id,)).fetchone()
            if bill and occurrence < _date(bill["next_due_date"]):
                later = db.execute(
                    "SELECT 1 FROM bill_payments WHERE bill_id = ? AND occurrence_date > ? "
                    "UNION ALL SELECT 1 FROM bill_skips WHERE bill_id = ? AND occurrence_date > ? LIMIT 1",
                    (bill_id, occurrence.isoformat(), bill_id, occurrence.isoformat()),
                ).fetchone()
                if not later:
                    db.execute("UPDATE bills SET next_due_date = ? WHERE id = ?", (occurrence.isoformat(), bill_id))

    def list_payments(self, bill_id: int | None = None) -> list[dict]:
        query = """SELECT p.*, b.name AS bill_name, t.date AS transaction_date,
                          t.description AS transaction_description, t.amount_cents AS transaction_amount_cents
                   FROM bill_payments p JOIN bills b ON b.id = p.bill_id
                   JOIN transactions t ON t.id = p.transaction_id"""
        params: tuple = ()
        if bill_id is not None:
            query += " WHERE p.bill_id = ?"
            params = (bill_id,)
        query += " ORDER BY t.date DESC, p.id DESC"
        with self._connect() as db:
            return [dict(row) for row in db.execute(query, params).fetchall()]

    @staticmethod
    def _month_bounds(month: str) -> tuple[date, date]:
        """Return the first and last day for a ``YYYY-MM`` month value."""
        if not isinstance(month, str) or len(month) != 7 or month[4] != "-":
            raise ValueError("月份须采用 YYYY-MM 格式")
        try:
            year = int(month[:4])
            month_number = int(month[5:])
            start = date(year, month_number, 1)
        except (TypeError, ValueError) as exc:
            raise ValueError("月份须采用 YYYY-MM 格式") from exc
        return start, date(year, month_number, calendar.monthrange(year, month_number)[1])

    @staticmethod
    def _backfill_occurrences(
        first_due: date,
        start: date,
        end: date,
        cadence: str,
        anchor_day: int,
    ) -> Iterator[date]:
        """Yield the schedule dates that fall within one calendar month."""
        due = _first_due_on_or_after(first_due, start, cadence, anchor_day)
        while due <= end:
            yield due
            due = next_due_date(due, cadence, anchor_day)

    @staticmethod
    def _backfill_preview(
        db: sqlite3.Connection,
        month: str,
        monthly_expenses_only: bool = False,
    ) -> dict:
        start, end = Ledger._month_bounds(month)
        bills = db.execute(
            "SELECT * FROM bills WHERE paused = 0 ORDER BY next_due_date, id"
        ).fetchall()
        paid_rows = db.execute(
            """SELECT p.bill_id, p.occurrence_date, p.transaction_id,
                      t.date AS transaction_date, t.description AS transaction_description,
                      t.amount_cents AS transaction_amount_cents,
                      t.category AS transaction_category, t.account_id AS transaction_account_id
               FROM bill_payments p
               JOIN bills b ON b.id = p.bill_id
               JOIN transactions t ON t.id = p.transaction_id
               WHERE b.paused = 0 AND p.occurrence_date BETWEEN ? AND ?
                 AND (b.end_date IS NULL OR p.occurrence_date <= b.end_date)""",
            (start.isoformat(), end.isoformat()),
        ).fetchall()
        skipped_rows = db.execute(
            """SELECT s.bill_id, s.occurrence_date
               FROM bill_skips s JOIN bills b ON b.id = s.bill_id
               WHERE b.paused = 0 AND s.occurrence_date BETWEEN ? AND ?
                 AND (b.end_date IS NULL OR s.occurrence_date <= b.end_date)""",
            (start.isoformat(), end.isoformat()),
        ).fetchall()
        paid_by_key = {(row["bill_id"], row["occurrence_date"]): row for row in paid_rows}
        skipped_dates = {(row["bill_id"], row["occurrence_date"]) for row in skipped_rows}
        recorded_dates_by_bill: dict[int, set[str]] = {}
        for bill_id, occurrence_date in paid_by_key.keys() | skipped_dates:
            recorded_dates_by_bill.setdefault(bill_id, set()).add(occurrence_date)

        occurrences: list[dict] = []
        total_pending = 0
        total_expense = 0
        total_income = 0
        for bill in bills:
            if monthly_expenses_only and (bill["cadence"] != "monthly" or bill["kind"] != "expense"):
                continue
            first_due = _date(bill["first_due_date"] or bill["next_due_date"])
            schedule_end = end
            if bill["end_date"] is not None:
                schedule_end = min(schedule_end, _date(bill["end_date"]))
            if schedule_end < start:
                continue
            recorded_dates = recorded_dates_by_bill.get(bill["id"], set())
            if bill["cadence"] in {"monthly", "yearly"} and recorded_dates:
                due_dates = (
                    _date(value)
                    for value in sorted(recorded_dates)
                    if _date(value) <= schedule_end
                )
            else:
                due_dates = Ledger._backfill_occurrences(
                    first_due,
                    start,
                    schedule_end,
                    bill["cadence"],
                    bill["anchor_day"],
                )
            for due in due_dates:
                due_text = due.isoformat()
                key = (bill["id"], due_text)
                item = {
                    "bill_id": bill["id"],
                    "name": bill["name"],
                    "amount_cents": bill["amount_cents"],
                    "kind": bill["kind"],
                    "category": bill["category"],
                    "cadence": bill["cadence"],
                    "due_date": due_text,
                }
                paid = paid_by_key.get(key)
                if paid is not None:
                    item.update(
                        {
                            "status": "paid",
                            "transaction_id": paid["transaction_id"],
                            "transaction_date": paid["transaction_date"],
                            "transaction_description": paid["transaction_description"],
                            "transaction_amount_cents": paid["transaction_amount_cents"],
                            "transaction_category": paid["transaction_category"],
                            "transaction_account_id": paid["transaction_account_id"],
                        }
                    )
                elif key in skipped_dates:
                    item["status"] = "skipped"
                else:
                    item["status"] = "missing"
                    total_pending += bill["amount_cents"]
                    if bill["kind"] == "expense":
                        total_expense += bill["amount_cents"]
                    else:
                        total_income += bill["amount_cents"]
                occurrences.append(item)
        occurrences.sort(key=lambda item: (item["due_date"], item["bill_id"]))
        return {
            "month": month,
            "occurrences": occurrences,
            "total_pending_cents": total_pending,
            "total_expense_cents": total_expense,
            "total_income_cents": total_income,
        }

    def preview_backfill(self, month: str, monthly_expenses_only: bool = False) -> dict:
        """Preview missing historical bill occurrences for one calendar month."""
        # Validate before opening the database so malformed input has no side
        # effects and reports the same error for both preview and confirmation.
        self._month_bounds(month)
        with self._connect() as db:
            return self._backfill_preview(db, month, monthly_expenses_only)

    def backfill_month(self, month: str, monthly_expenses_only: bool = False) -> dict:
        """Create transactions for every missing occurrence in ``month``.

        The schedule is recomputed while holding an immediate SQLite write
        lock.  Existing payments and skips therefore remain authoritative if a
        caller retries after another process has completed the same month.
        """
        self._month_bounds(month)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            preview = self._backfill_preview(db, month, monthly_expenses_only)
            bills = {
                row["id"]: row
                for row in db.execute("SELECT * FROM bills WHERE paused = 0").fetchall()
            }
            created: list[dict] = []
            for item in preview["occurrences"]:
                if item["status"] != "missing":
                    continue
                bill = bills[item["bill_id"]]
                signed_amount = (
                    -bill["amount_cents"] if bill["kind"] == "expense" else bill["amount_cents"]
                )
                cursor = db.execute(
                    """INSERT INTO transactions(date, description, amount_cents, category, source_hash,
                                                 account_id, kind)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        item["due_date"],
                        bill["name"],
                        signed_amount,
                        bill["category"],
                        uuid.uuid4().hex,
                        bill["account_id"],
                        bill["kind"],
                    ),
                )
                transaction_id = cursor.lastrowid
                db.execute(
                    "INSERT INTO bill_payments(bill_id, transaction_id, occurrence_date, generated) VALUES (?, ?, ?, 1)",
                    (bill["id"], transaction_id, item["due_date"]),
                )
                created_item = dict(item)
                created_item.update(
                    {
                        "status": "paid",
                        "occurrence_date": item["due_date"],
                        "transaction_id": transaction_id,
                        "transaction_date": item["due_date"],
                        "transaction_description": bill["name"],
                        "transaction_amount_cents": signed_amount,
                        "transaction_category": bill["category"],
                        "transaction_account_id": bill["account_id"],
                    }
                )
                created.append(created_item)
            return {**preview, "created": created}

    def undo_backfill_month(self, month: str, monthly_expenses_only: bool = False) -> dict:
        """Atomically remove generated payments without deleting dependent data."""
        start, end = self._month_bounds(month)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            query = """SELECT p.*, b.next_due_date FROM bill_payments p
                       JOIN bills b ON b.id = p.bill_id
                       WHERE p.generated = 1 AND p.occurrence_date BETWEEN ? AND ?"""
            if monthly_expenses_only:
                query += " AND b.cadence = 'monthly' AND b.kind = 'expense'"
            query += " ORDER BY p.occurrence_date, p.id"
            payments = db.execute(query, (start.isoformat(), end.isoformat())).fetchall()
            transaction_ids = [payment["transaction_id"] for payment in payments]
            if transaction_ids:
                tables = db.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name != 'bill_payments'"
                ).fetchall()
                for table in tables:
                    table_name = '"' + table["name"].replace('"', '""') + '"'
                    for foreign_key in db.execute(f"PRAGMA foreign_key_list({table_name})").fetchall():
                        if foreign_key["table"] != "transactions":
                            continue
                        column_name = '"' + foreign_key["from"].replace('"', '""') + '"'
                        for transaction_id in transaction_ids:
                            if db.execute(
                                f"SELECT 1 FROM {table_name} WHERE {column_name} = ? LIMIT 1",
                                (transaction_id,),
                            ).fetchone():
                                raise ValueError(
                                    f"交易 #{transaction_id} 已有关联数据（{table['name']}），"
                                    "无法撤销；本次未删除任何交易，请先处理关联数据"
                                )
            db.executemany("DELETE FROM transactions WHERE id = ?", ((value,) for value in transaction_ids))
            first_removed_by_bill: dict[int, sqlite3.Row] = {}
            for payment in payments:
                first_removed_by_bill.setdefault(payment["bill_id"], payment)
            for bill_id, payment in first_removed_by_bill.items():
                occurrence = payment["occurrence_date"]
                if occurrence >= payment["next_due_date"]:
                    continue
                later = db.execute(
                    "SELECT 1 FROM bill_payments WHERE bill_id = ? AND occurrence_date > ? "
                    "UNION ALL SELECT 1 FROM bill_skips WHERE bill_id = ? AND occurrence_date > ? LIMIT 1",
                    (bill_id, occurrence, bill_id, occurrence),
                ).fetchone()
                if later is None:
                    db.execute("UPDATE bills SET next_due_date = ? WHERE id = ?", (occurrence, bill_id))
            return {"month": month, "removed_count": len(transaction_ids), "transaction_ids": transaction_ids}

    def occurrences(
        self,
        start_date: str | date | None = None,
        end_date: str | date | None = None,
    ) -> list[dict]:
        """列出时间窗内的预计、逾期、跳过和已付款账期。"""
        start = _date(start_date or date.today())
        end = _date(end_date or (start + timedelta(days=29)))
        if end < start:
            raise ValueError("结束日期不能早于开始日期")
        today = date.today()
        result: list[dict] = []
        bills = self.list_bills(include_paused=False)
        with self._connect() as db:
            skipped_rows = db.execute(
                """SELECT s.bill_id, s.occurrence_date, b.name, b.amount_cents,
                          b.kind, b.cadence, b.category
                   FROM bill_skips s JOIN bills b ON b.id = s.bill_id
                   WHERE b.paused = 0 AND s.occurrence_date <= ?
                   ORDER BY s.bill_id, s.occurrence_date""",
                (end.isoformat(),),
            ).fetchall()
            paid = db.execute(
                """SELECT p.bill_id, p.occurrence_date, p.transaction_id, p.linked_at,
                          b.name, b.amount_cents, b.kind, b.cadence, b.category,
                          t.date AS transaction_date, t.description AS transaction_description,
                          t.amount_cents AS transaction_amount_cents,
                          t.category AS transaction_category, t.account_id AS transaction_account_id
                   FROM bill_payments p JOIN bills b ON b.id = p.bill_id
                   JOIN transactions t ON t.id = p.transaction_id
                   WHERE b.paused = 0 AND p.occurrence_date BETWEEN ? AND ?""",
                (start.isoformat(), end.isoformat()),
            ).fetchall()
            paid_before_start: set[tuple[int, str]] = set()
            for bill in bills:
                due_text = bill["next_due_date"]
                if due_text < start.isoformat() and db.execute(
                    "SELECT 1 FROM bill_payments WHERE bill_id = ? AND occurrence_date = ?",
                    (bill["id"], due_text),
                ).fetchone():
                    paid_before_start.add((bill["id"], due_text))
        skipped_dates = {(row["bill_id"], row["occurrence_date"]) for row in skipped_rows}
        paid_dates = {(row["bill_id"], row["occurrence_date"]) for row in paid}
        newest_skipped_before_start: dict[int, str] = {}
        for row in skipped_rows:
            due_text = row["occurrence_date"]
            if due_text < start.isoformat():
                newest_skipped_before_start[row["bill_id"]] = due_text

        for bill in bills:
            due = _date(bill["next_due_date"])
            schedule_end = end
            if bill["end_date"] is not None:
                schedule_end = min(schedule_end, _date(bill["end_date"]))
            if schedule_end < start:
                continue
            occurrence_key = (bill["id"], due.isoformat())
            if due <= schedule_end and due < start and due < today:
                if occurrence_key not in skipped_dates and occurrence_key not in paid_before_start:
                    result.append({
                        "bill_id": bill["id"],
                        "name": bill["name"],
                        "amount_cents": bill["amount_cents"],
                        "kind": bill["kind"],
                        "category": bill["category"],
                        "cadence": bill["cadence"],
                        "due_date": due.isoformat(),
                        "status": "overdue",
                    })
            due = _first_due_on_or_after(due, start, bill["cadence"], bill["anchor_day"])
            while due <= schedule_end:
                occurrence_key = (bill["id"], due.isoformat())
                if occurrence_key not in skipped_dates and occurrence_key not in paid_dates:
                    result.append({
                        "bill_id": bill["id"],
                        "name": bill["name"],
                        "amount_cents": bill["amount_cents"],
                        "kind": bill["kind"],
                        "category": bill["category"],
                        "cadence": bill["cadence"],
                        "due_date": due.isoformat(),
                        "status": "overdue" if due < today else "pending",
                    })
                due = next_due_date(due, bill["cadence"], bill["anchor_day"])
        latest_skipped: dict[int, dict] = {}
        for row in paid:
            result.append({
                "bill_id": row["bill_id"],
                "name": row["name"],
                "amount_cents": row["amount_cents"],
                "kind": row["kind"],
                "category": row["category"],
                "cadence": row["cadence"],
                "due_date": row["occurrence_date"],
                "status": "paid",
                "transaction_id": row["transaction_id"],
                "transaction_date": row["transaction_date"],
                "transaction_description": row["transaction_description"],
                "transaction_amount_cents": row["transaction_amount_cents"],
                "transaction_category": row["transaction_category"],
                "transaction_account_id": row["transaction_account_id"],
            })
        for row in skipped_rows:
            date_text = row["occurrence_date"]
            if date_text < start.isoformat():
                if newest_skipped_before_start.get(row["bill_id"]) != date_text:
                    continue
                latest_skipped[row["bill_id"]] = dict(row)
            else:
                latest_skipped[(row["bill_id"], date_text)] = dict(row)
        for row in latest_skipped.values():
            result.append({
                "bill_id": row["bill_id"],
                "name": row["name"],
                "amount_cents": row["amount_cents"],
                "kind": row["kind"],
                "category": row["category"],
                "cadence": row["cadence"],
                "due_date": row["occurrence_date"],
                "status": "skipped",
            })
        return sorted(result, key=lambda item: (item["due_date"], item["bill_id"]))

    def upcoming(self, days: int = 30, start_date: str | date | None = None) -> list[dict]:
        if days < 1:
            raise ValueError("天数须大于零")
        start = _date(start_date or date.today())
        return self.occurrences(start, start + timedelta(days=days - 1))

    def monthly_summary(self, year: int, month: int) -> dict:
        if month not in range(1, 13):
            raise ValueError("月份须为 1 到 12")
        start = date(year, month, 1)
        end = date(year, month, calendar.monthrange(year, month)[1])
        schedule = self.occurrences(start, end)
        projected = [
            item for item in schedule
            if item["status"] in {"pending", "overdue"}
            and start <= _date(item["due_date"]) <= end
        ]
        with self._connect() as db:
            payments = db.execute(
                """SELECT p.*, b.name AS bill_name, t.date AS transaction_date,
                          t.kind AS transaction_kind, t.description AS transaction_description,
                          t.amount_cents AS transaction_amount_cents
                   FROM bill_payments p JOIN bills b ON b.id = p.bill_id
                   JOIN transactions t ON t.id = p.transaction_id
                   WHERE substr(t.date, 1, 7) = ? ORDER BY t.date, p.id""",
                (f"{year:04d}-{month:02d}",),
            ).fetchall()
        actual = [dict(row) for row in payments]
        projected_expense = sum(item["amount_cents"] for item in projected if item["kind"] == "expense")
        projected_income = sum(item["amount_cents"] for item in projected if item["kind"] == "income")
        actual_expense = sum(
            abs(item["transaction_amount_cents"])
            for item in actual if item["transaction_kind"] == "expense"
        )
        actual_income = sum(
            abs(item["transaction_amount_cents"])
            for item in actual if item["transaction_kind"] == "income"
        )
        return {
            "month": f"{year:04d}-{month:02d}",
            "projected_cents": projected_expense,
            "projected_expense_cents": projected_expense,
            "projected_income_cents": projected_income,
            "projected_net_cents": projected_income - projected_expense,
            "actual_cents": sum(abs(item["transaction_amount_cents"]) for item in actual),
            "actual_expense_cents": actual_expense,
            "actual_income_cents": actual_income,
            "projected": projected,
            "actual": actual,
        }

    def close(self) -> None:
        if self._memory_db is not None:
            self._memory_db.close()
            self._memory_db = None
