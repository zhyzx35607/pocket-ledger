"""账户余额与账户间转账。"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from typing import Any

from pocket_ledger.store import Ledger as StoreLedger, _parse_date


class Ledger(StoreLedger):
    """在原账本上提供账户余额与独立转账记录。"""

    @staticmethod
    def _initialize(db: sqlite3.Connection) -> None:
        StoreLedger._initialize(db)
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS account_transfers (
                id INTEGER PRIMARY KEY,
                from_account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
                to_account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
                amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                date TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                CHECK (from_account_id <> to_account_id)
            );
            CREATE INDEX IF NOT EXISTS account_transfers_date_idx ON account_transfers(date);
            CREATE INDEX IF NOT EXISTS account_transfers_from_idx ON account_transfers(from_account_id);
            CREATE INDEX IF NOT EXISTS account_transfers_to_idx ON account_transfers(to_account_id);
            """
        )

    @staticmethod
    def _valid_cents(value: Any, field: str, *, positive: bool = False) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or (positive and value <= 0):
            qualifier = "大于零的" if positive else "整数"
            raise ValueError(f"{field}须为{qualifier}分")
        return value

    @staticmethod
    def _valid_id(value: Any, field: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(f"{field}须为正整数")
        return value

    @staticmethod
    def _normalized_date(value: str | date) -> str:
        if isinstance(value, (date, datetime)):
            value = value.isoformat()
        return _parse_date(value)

    def _account(self, db: sqlite3.Connection, account_id: int) -> dict[str, Any]:
        account_id = self._valid_id(account_id, "账户编号")
        row = db.execute(
            """SELECT a.id, a.name, a.opening_balance_cents,
                      a.opening_balance_cents
                        + COALESCE((SELECT SUM(t.amount_cents) FROM transactions t WHERE t.account_id = a.id), 0)
                        + COALESCE((SELECT SUM(x.amount_cents) FROM account_transfers x WHERE x.to_account_id = a.id), 0)
                        - COALESCE((SELECT SUM(x.amount_cents) FROM account_transfers x WHERE x.from_account_id = a.id), 0)
                          AS current_balance_cents
               FROM accounts a WHERE a.id = ?""",
            (account_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"找不到账户：{account_id}")
        account = dict(row)
        account["balance_cents"] = account["current_balance_cents"]
        return account

    def create_account(self, name: str, opening_balance_cents: int = 0) -> dict[str, Any]:
        name = name.strip()
        if not name:
            raise ValueError("账户名称不能为空")
        opening_balance_cents = self._valid_cents(opening_balance_cents, "期初余额")
        with self._connection() as db:
            cursor = db.execute(
                "INSERT INTO accounts(name, opening_balance_cents) VALUES (?, ?)",
                (name, opening_balance_cents),
            )
            return self._account(db, cursor.lastrowid)

    def list_accounts(self) -> list[dict[str, Any]]:
        with self._connection() as db:
            ids = db.execute("SELECT id FROM accounts ORDER BY id").fetchall()
            return [self._account(db, row["id"]) for row in ids]

    def update_account(self, account_id: int, **changes: Any) -> dict[str, Any]:
        unknown = set(changes) - {"name", "opening_balance_cents"}
        if unknown:
            raise ValueError(f"不支持修改字段：{', '.join(sorted(unknown))}")
        if not changes:
            raise ValueError("请至少提供一个要修改的字段")
        with self._connection() as db:
            self._account(db, account_id)
            if "name" in changes:
                name = changes["name"].strip()
                if not name:
                    raise ValueError("账户名称不能为空")
                changes["name"] = name
            if "opening_balance_cents" in changes:
                changes["opening_balance_cents"] = self._valid_cents(
                    changes["opening_balance_cents"], "期初余额"
                )
            assignments = ", ".join(f"{key} = ?" for key in changes)
            db.execute(
                f"UPDATE accounts SET {assignments} WHERE id = ?",
                (*changes.values(), account_id),
            )
            return self._account(db, account_id)

    def delete_account(self, account_id: int) -> None:
        with self._connection() as db:
            self._account(db, account_id)
            transfer = db.execute(
                "SELECT 1 FROM account_transfers WHERE from_account_id = ? OR to_account_id = ? LIMIT 1",
                (account_id, account_id),
            ).fetchone()
            if transfer:
                raise ValueError("请先删除关联转账，再删除账户")
            db.execute("DELETE FROM accounts WHERE id = ?", (account_id,))

    def _transfer(self, db: sqlite3.Connection, transfer_id: int) -> dict[str, Any]:
        transfer_id = self._valid_id(transfer_id, "转账编号")
        row = db.execute(
            """SELECT x.id, x.from_account_id, f.name AS from_account_name,
                      x.to_account_id, t.name AS to_account_name,
                      x.amount_cents, x.date, x.note
               FROM account_transfers x
               JOIN accounts f ON f.id = x.from_account_id
               JOIN accounts t ON t.id = x.to_account_id
               WHERE x.id = ?""",
            (transfer_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"找不到转账：{transfer_id}")
        return dict(row)

    def create_transfer(
        self,
        from_account_id: int,
        to_account_id: int,
        amount_cents: int,
        date: str | date,
        note: str = "",
    ) -> dict[str, Any]:
        amount_cents = self._valid_cents(amount_cents, "转账金额", positive=True)
        if from_account_id == to_account_id:
            raise ValueError("转出和转入账户必须不同")
        transfer_date = self._normalized_date(date)
        if not isinstance(note, str):
            raise ValueError("转账备注须为文字")
        with self._connection() as db:
            self._account(db, from_account_id)
            self._account(db, to_account_id)
            cursor = db.execute(
                "INSERT INTO account_transfers(from_account_id, to_account_id, amount_cents, date, note) VALUES (?, ?, ?, ?, ?)",
                (from_account_id, to_account_id, amount_cents, transfer_date, note.strip()),
            )
            return self._transfer(db, cursor.lastrowid)

    def list_transfers(
        self, month: str | None = None, account_id: int | None = None
    ) -> list[dict[str, Any]]:
        conditions: list[str] = []
        values: list[Any] = []
        if month:
            month = self._month_for_transfer(month)
            conditions.append("x.date LIKE ?")
            values.append(month + "-%")
        if account_id is not None:
            account_id = self._valid_id(account_id, "账户编号")
            conditions.append("(x.from_account_id = ? OR x.to_account_id = ?)")
            values.extend((account_id, account_id))
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        with self._connection() as db:
            rows = db.execute(
                """SELECT x.id, x.from_account_id, f.name AS from_account_name,
                          x.to_account_id, t.name AS to_account_name,
                          x.amount_cents, x.date, x.note
                   FROM account_transfers x
                   JOIN accounts f ON f.id = x.from_account_id
                   JOIN accounts t ON t.id = x.to_account_id"""
                + where
                + " ORDER BY x.date DESC, x.id DESC",
                values,
            )
            return [dict(row) for row in rows]

    @staticmethod
    def _month_for_transfer(month: str) -> str:
        from pocket_ledger.store import _month

        return _month(month)

    def update_transfer(self, transfer_id: int, **changes: Any) -> dict[str, Any]:
        allowed = {"from_account_id", "to_account_id", "amount_cents", "date", "note"}
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError(f"不支持修改字段：{', '.join(sorted(unknown))}")
        if not changes:
            raise ValueError("请至少提供一个要修改的字段")
        with self._connection() as db:
            current = self._transfer(db, transfer_id)
            values: dict[str, Any] = {
                "from_account_id": changes.get("from_account_id", current["from_account_id"]),
                "to_account_id": changes.get("to_account_id", current["to_account_id"]),
                "amount_cents": changes.get("amount_cents", current["amount_cents"]),
                "date": changes.get("date", current["date"]),
                "note": changes.get("note", current["note"]),
            }
            if values["from_account_id"] == values["to_account_id"]:
                raise ValueError("转出和转入账户必须不同")
            values["amount_cents"] = self._valid_cents(values["amount_cents"], "转账金额", positive=True)
            values["date"] = self._normalized_date(values["date"])
            if not isinstance(values["note"], str):
                raise ValueError("转账备注须为文字")
            values["note"] = values["note"].strip()
            self._account(db, values["from_account_id"])
            self._account(db, values["to_account_id"])
            db.execute(
                "UPDATE account_transfers SET from_account_id = ?, to_account_id = ?, amount_cents = ?, date = ?, note = ? WHERE id = ?",
                (*values.values(), transfer_id),
            )
            return self._transfer(db, transfer_id)

    def delete_transfer(self, transfer_id: int) -> None:
        with self._connection() as db:
            self._transfer(db, transfer_id)
            db.execute("DELETE FROM account_transfers WHERE id = ?", (transfer_id,))
