"""SQLite 存储、账单导入、分类和汇总。"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Iterable, Iterator, Mapping, TextIO

from pocket_ledger.refund_linking import (
    calculate_summary as calculate_refund_summary,
    link_refund as calculate_refund_link,
    search_candidates as search_refund_candidates,
)


CENT = Decimal("0.01")
UNCATEGORIZED = "未分类"

DATE_COLUMNS = ("日期", "交易日期", "date", "交易时间", "交易创建时间", "time")
DESCRIPTION_COLUMNS = ("摘要", "交易摘要", "备注", "商户", "交易对方", "交易说明", "商品", "商品说明", "description", "merchant", "name")
AMOUNT_COLUMNS = ("金额", "金额(元)", "金额（元）", "交易金额", "amount")
INCOME_COLUMNS = ("收入", "收入金额", "贷方发生额", "income")
EXPENSE_COLUMNS = ("支出", "支出金额", "借方发生额", "expense")
CATEGORY_COLUMNS = ("分类", "类别", "category")
TYPE_COLUMNS = ("收支", "收/支", "类型", "交易类型", "type", "kind")
ID_COLUMNS = ("交易单号", "交易订单号", "交易流水号", "流水号", "transaction_id", "id")


def parse_money(value: object) -> int:
    """将金额解析为分，接受常见的千位分隔符和人民币符号。"""
    text = str(value or "").strip().replace(",", "").replace("，", "")
    text = text.replace("￥", "").replace("¥", "").replace("元", "").replace(" ", "")
    if not text:
        raise ValueError("金额不能为空")
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"金额格式无效：{value}") from exc
    if not amount.is_finite():
        raise ValueError(f"金额格式无效：{value}")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _money(cents: int) -> float:
    return float(Decimal(cents) / 100)


def _month(value: str) -> str:
    try:
        parsed = datetime.strptime(value, "%Y-%m")
    except ValueError as exc:
        raise ValueError("月份格式应为 YYYY-MM") from exc
    if parsed.strftime("%Y-%m") != value:
        raise ValueError("月份格式应为 YYYY-MM")
    return value


def _currency(value: str) -> str:
    currency = value.strip().upper() if isinstance(value, str) else ""
    if not currency:
        raise ValueError("币种不能为空")
    return currency


def _parse_date(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("日期不能为空")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        parsed = None
        for pattern in ("%Y/%m/%d", "%Y.%m.%d", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                parsed = datetime.strptime(value, pattern)
                break
            except ValueError:
                continue
        if parsed is None:
            raise ValueError(f"日期格式无效：{value}")
    return parsed.date().isoformat()


def _column(headers: list[str], choices: tuple[str, ...]) -> str | None:
    by_normalized = {re.sub(r"\s+", "", name).casefold(): name for name in headers}
    for choice in choices:
        match = by_normalized.get(re.sub(r"\s+", "", choice).casefold())
        if match is not None:
            return match
    return None


class Ledger:
    """对本地 SQLite 账本的直接操作接口。"""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path).expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            self._initialize(db)

    @staticmethod
    def _initialize(db: sqlite3.Connection) -> None:
        """初始化现有账本结构，并为旧数据库补上交易来源与拆分表。"""
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                opening_balance_cents INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY,
                date TEXT NOT NULL,
                description TEXT NOT NULL,
                amount_cents INTEGER NOT NULL,
                category TEXT NOT NULL,
                currency TEXT NOT NULL DEFAULT 'CNY',
                note TEXT NOT NULL DEFAULT '',
                source_hash TEXT NOT NULL UNIQUE
            );
            CREATE INDEX IF NOT EXISTS transactions_date_idx ON transactions(date);
            CREATE INDEX IF NOT EXISTS transactions_category_idx ON transactions(category);
            CREATE TABLE IF NOT EXISTS rules (
                id INTEGER PRIMARY KEY,
                keyword TEXT NOT NULL UNIQUE,
                category TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS budgets (
                month TEXT NOT NULL,
                category TEXT NOT NULL,
                amount_cents INTEGER NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (month, category)
            );
            CREATE TABLE IF NOT EXISTS transaction_templates (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                description TEXT NOT NULL,
                amount_cents INTEGER NOT NULL,
                category TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL
            );
            """
        )
        budget_columns = {row["name"] for row in db.execute("PRAGMA table_info(budgets)")}
        if "active" not in budget_columns:
            db.execute("ALTER TABLE budgets ADD COLUMN active INTEGER NOT NULL DEFAULT 1")
        columns = {row["name"] for row in db.execute("PRAGMA table_info(transactions)")}
        if "source_name" not in columns:
            db.execute("ALTER TABLE transactions ADD COLUMN source_name TEXT NOT NULL DEFAULT ''")
        if "note" not in columns:
            db.execute("ALTER TABLE transactions ADD COLUMN note TEXT NOT NULL DEFAULT ''")
        if "account_id" not in columns:
            db.execute("ALTER TABLE transactions ADD COLUMN account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL")
        if "kind" not in columns:
            db.execute("ALTER TABLE transactions ADD COLUMN kind TEXT NOT NULL DEFAULT 'expense'")
            db.execute(
                "UPDATE transactions SET kind = CASE WHEN amount_cents > 0 THEN 'income' ELSE 'expense' END"
            )
        if "currency" not in columns:
            db.execute("ALTER TABLE transactions ADD COLUMN currency TEXT NOT NULL DEFAULT 'CNY'")
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS splits (
                id INTEGER PRIMARY KEY,
                transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
                category TEXT NOT NULL,
                amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                note TEXT NOT NULL DEFAULT '',
                position INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS splits_transaction_id_idx ON splits(transaction_id);
            CREATE TABLE IF NOT EXISTS refund_links (
                refund_id INTEGER PRIMARY KEY REFERENCES transactions(id) ON DELETE CASCADE,
                expense_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS refund_links_expense_id_idx ON refund_links(expense_id);
            CREATE TABLE IF NOT EXISTS refund_allocations (
                id INTEGER PRIMARY KEY,
                refund_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
                category TEXT NOT NULL,
                amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                position INTEGER NOT NULL,
                UNIQUE (refund_id, category)
            );
            CREATE INDEX IF NOT EXISTS refund_allocations_refund_id_idx
                ON refund_allocations(refund_id, position);
            CREATE TABLE IF NOT EXISTS reimbursable_expenses (
                expense_id INTEGER PRIMARY KEY REFERENCES transactions(id) ON DELETE CASCADE,
                purpose TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS reimbursement_links (
                income_id INTEGER PRIMARY KEY REFERENCES transactions(id) ON DELETE CASCADE,
                expense_id INTEGER NOT NULL REFERENCES reimbursable_expenses(expense_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS reimbursement_links_expense_id_idx ON reimbursement_links(expense_id);
            """
        )

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.db_path)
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

    def _rule_category(self, description: str, db: sqlite3.Connection) -> str | None:
        folded = description.casefold()
        for rule in db.execute("SELECT keyword, category FROM rules ORDER BY id"):
            if rule["keyword"].casefold() in folded:
                return rule["category"]
        return None

    @staticmethod
    def _refund_state(db: sqlite3.Connection) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
        """读取纯退款计算所需的正金额交易和持久化关联。"""
        transactions = [
            {
                "id": row["id"],
                "date": row["date"],
                "description": row["description"],
                "note": row["note"],
                "category": row["category"],
                "currency": row["currency"],
                "kind": row["kind"],
                "amount_cents": abs(row["amount_cents"]),
            }
            for row in db.execute(
                "SELECT id, date, description, note, category, currency, kind, amount_cents FROM transactions"
            )
        ]
        links = [
            {"refund_id": row["refund_id"], "expense_id": row["expense_id"]}
            for row in db.execute("SELECT refund_id, expense_id FROM refund_links")
        ]
        return transactions, links

    @staticmethod
    def _transaction_dict(row: sqlite3.Row, linked_expense_id: int | None = None) -> dict[str, object]:
        amount_cents = int(row["amount_cents"])
        kind = row["kind"]
        return {
            "id": row["id"],
            "date": row["date"],
            "description": row["description"],
            "note": row["note"],
            "amount": _money(amount_cents),
            "amount_cents": amount_cents,
            "category": row["category"],
            "currency": row["currency"],
            "kind": kind,
            "status": "pending" if kind == "refund_pending" else "received" if kind == "refund" else None,
            "account_id": row["account_id"],
            "account_name": row["account_name"],
            "linked_expense_id": linked_expense_id,
        }

    @staticmethod
    def _normalize_uncategorized_filters(
        keyword: str,
        from_date: str | date | None,
        to_date: str | date | None,
    ) -> tuple[str, str | None, str | None]:
        if not isinstance(keyword, str) or not keyword.strip():
            raise ValueError("关键词不能为空")
        keyword = keyword.strip()
        if isinstance(from_date, date):
            from_date = from_date.isoformat()
        if isinstance(to_date, date):
            to_date = to_date.isoformat()
        normalized_from = _parse_date(from_date) if from_date is not None else None
        normalized_to = _parse_date(to_date) if to_date is not None else None
        if normalized_from and normalized_to and normalized_from > normalized_to:
            raise ValueError("开始日期不能晚于结束日期")
        return keyword, normalized_from, normalized_to

    @staticmethod
    def _transaction_rows(
        db: sqlite3.Connection,
        *,
        month: str | None = None,
        category: str | None = None,
        search: str | None = None,
        account_id: int | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        exclude_splits: bool = False,
    ) -> list[sqlite3.Row]:
        conditions: list[str] = []
        values: list[object] = []
        if month:
            month = _month(month)
            conditions.append("t.date LIKE ?")
            values.append(month + "-%")
        if from_date:
            from_date = _parse_date(from_date)
            conditions.append("t.date >= ?")
            values.append(from_date)
        if to_date:
            to_date = _parse_date(to_date)
            conditions.append("t.date <= ?")
            values.append(to_date)
        if from_date and to_date and from_date > to_date:
            raise ValueError("开始日期不能晚于结束日期")
        if category:
            conditions.append(
                "((t.kind = 'expense' AND EXISTS "
                "(SELECT 1 FROM splits s WHERE s.transaction_id=t.id AND s.category=?)) "
                "OR (NOT EXISTS (SELECT 1 FROM splits s WHERE s.transaction_id=t.id) "
                "AND t.category=?))"
            )
            values.extend((category, category))
        if search:
            conditions.append("t.description LIKE ?")
            values.append("%" + search + "%")
        if account_id is not None:
            conditions.append("t.account_id = ?")
            values.append(account_id)
        if exclude_splits:
            conditions.append("NOT EXISTS (SELECT 1 FROM splits s WHERE s.transaction_id=t.id)")
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        return db.execute(
            "SELECT t.*, a.name AS account_name, r.expense_id AS linked_expense_id "
            "FROM transactions t LEFT JOIN accounts a ON a.id = t.account_id "
            "LEFT JOIN refund_links r ON r.refund_id = t.id"
            + where
            + " ORDER BY t.date DESC, t.id DESC",
            values,
        ).fetchall()

    @staticmethod
    def _uncategorized_matches(
        db: sqlite3.Connection,
        keyword: str,
        from_date: str | None,
        to_date: str | None,
    ) -> list[sqlite3.Row]:
        rows = Ledger._transaction_rows(
            db, category=UNCATEGORIZED, from_date=from_date, to_date=to_date,
            exclude_splits=True,
        )
        folded_keyword = keyword.casefold()
        return [row for row in rows if folded_keyword in str(row["description"]).casefold()]

    @staticmethod
    def _uncategorized_token(
        keyword: str,
        from_date: str | None,
        to_date: str | None,
        rows: list[sqlite3.Row],
    ) -> str:
        columns = (
            "id", "date", "description", "amount_cents", "category", "currency", "note",
            "source_hash", "source_name", "account_id", "kind",
        )
        payload = {
            "keyword": keyword,
            "from_date": from_date,
            "to_date": to_date,
            "rows": [{column: row[column] for column in columns} for row in rows],
        }
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    def _id(value: int | str) -> int:
        if isinstance(value, bool):
            raise ValueError("交易编号无效")
        if isinstance(value, int):
            transaction_id = value
        elif isinstance(value, str):
            text = value.strip()
            if not text.isascii() or not text.isdigit():
                raise ValueError("交易编号无效")
            transaction_id = int(text)
        else:
            raise ValueError("交易编号无效")
        if transaction_id <= 0:
            raise ValueError("交易编号无效")
        return transaction_id

    @staticmethod
    def _template_id(value: int | str) -> int:
        try:
            return Ledger._id(value)
        except ValueError as exc:
            raise ValueError("模板编号无效") from exc

    @staticmethod
    def _template_dict(row: sqlite3.Row) -> dict[str, object]:
        return {
            "id": row["id"],
            "name": row["name"],
            "description": row["description"],
            "amount_cents": row["amount_cents"],
            "category": row["category"],
            "note": row["note"],
            "account_id": row["account_id"],
        }

    def save_transaction_template(
        self,
        name: str,
        description: str,
        amount_cents: int,
        category: str = UNCATEGORIZED,
        note: str = "",
        account_id: int | None = None,
    ) -> dict[str, object]:
        name = name.strip() if isinstance(name, str) else ""
        description = description.strip() if isinstance(description, str) else ""
        category = category.strip() if isinstance(category, str) else ""
        note = str(note or "").strip()
        if not name:
            raise ValueError("模板名称不能为空")
        if not description:
            raise ValueError("交易说明不能为空")
        if not category:
            raise ValueError("交易分类不能为空")
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int):
            raise ValueError("交易金额须以整数分表示")
        if account_id is not None and (isinstance(account_id, bool) or not isinstance(account_id, int)):
            raise ValueError("账户编号须为整数")

        with self._connection() as db:
            if account_id is not None and not db.execute(
                "SELECT 1 FROM accounts WHERE id = ?", (account_id,)
            ).fetchone():
                raise ValueError(f"找不到账户：{account_id}")
            cursor = db.execute(
                "INSERT INTO transaction_templates(name, description, amount_cents, category, note, account_id) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(name) DO NOTHING",
                (name, description, amount_cents, category, note, account_id),
            )
            if not cursor.rowcount:
                raise ValueError(f"模板名称已存在：{name}")
            return {
                "id": cursor.lastrowid,
                "name": name,
                "description": description,
                "amount_cents": amount_cents,
                "category": category,
                "note": note,
                "account_id": account_id,
            }

    def list_transaction_templates(self) -> list[dict[str, object]]:
        with self._connection() as db:
            rows = db.execute(
                "SELECT id, name, description, amount_cents, category, note, account_id "
                "FROM transaction_templates ORDER BY id"
            ).fetchall()
            return [self._template_dict(row) for row in rows]

    def get_transaction_template(self, template_id: int | str) -> dict[str, object]:
        template_id = self._template_id(template_id)
        with self._connection() as db:
            row = db.execute(
                "SELECT id, name, description, amount_cents, category, note, account_id "
                "FROM transaction_templates WHERE id = ?",
                (template_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"找不到模板：{template_id}")
            return self._template_dict(row)

    def delete_transaction_template(self, template_id: int | str) -> dict[str, object]:
        template_id = self._template_id(template_id)
        with self._connection() as db:
            row = db.execute(
                "SELECT id, name, description, amount_cents, category, note, account_id "
                "FROM transaction_templates WHERE id = ?",
                (template_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"找不到模板：{template_id}")
            template = self._template_dict(row)
            db.execute("DELETE FROM transaction_templates WHERE id = ?", (template_id,))
            return template

    def import_csv(self, path: str | Path) -> dict[str, object]:
        """导入 CSV，逐行报告格式问题，并按账单内容去重。"""
        report: dict[str, object] = {"imported": 0, "duplicates": 0, "errors": []}
        errors: list[str] = report["errors"]  # type: ignore[assignment]
        try:
            source = Path(path).expanduser()
            with source.open("r", encoding="utf-8-sig", newline="") as stream:
                reader = csv.DictReader(stream)
                headers = [(header or "").strip() for header in (reader.fieldnames or [])]
                reader.fieldnames = headers
                date_col = _column(headers, DATE_COLUMNS)
                description_col = _column(headers, DESCRIPTION_COLUMNS)
                amount_col = _column(headers, AMOUNT_COLUMNS)
                income_col = _column(headers, INCOME_COLUMNS)
                expense_col = _column(headers, EXPENSE_COLUMNS)
                category_col = _column(headers, CATEGORY_COLUMNS)
                type_col = _column(headers, TYPE_COLUMNS)
                id_col = _column(headers, ID_COLUMNS)
                if not date_col or not description_col or not (amount_col or income_col or expense_col):
                    errors.append("CSV 缺少必需列。请提供日期、摘要，以及金额或收入/支出列。")
                    return report
                with self._connection() as db:
                    for line_number, row in enumerate(reader, start=2):
                        if None in row:
                            errors.append(f"第 {line_number} 行：列数与表头不一致")
                            continue
                        try:
                            transaction_date = _parse_date(row.get(date_col) or "")
                            description = (row.get(description_col) or "").strip()
                            if not description:
                                raise ValueError("摘要不能为空")
                            if income_col or expense_col:
                                income_text = (row.get(income_col) or "").strip() if income_col else ""
                                expense_text = (row.get(expense_col) or "").strip() if expense_col else ""
                                if income_text:
                                    amount_cents = abs(parse_money(income_text))
                                elif expense_text:
                                    amount_cents = -abs(parse_money(expense_text))
                                else:
                                    raise ValueError("金额不能为空")
                            else:
                                amount_cents = parse_money(row.get(amount_col) or "")
                            transaction_type = (row.get(type_col) or "").strip().casefold() if type_col else ""
                            if transaction_type in ("支出", "消费", "expense", "out"):
                                amount_cents = -abs(amount_cents)
                                kind = "expense"
                            elif transaction_type in ("收入", "入账", "income", "in"):
                                amount_cents = abs(amount_cents)
                                kind = "income"
                            elif transaction_type in ("退款", "退货退款", "refund", "return"):
                                amount_cents = abs(amount_cents)
                                kind = "refund"
                            else:
                                kind = "income" if amount_cents > 0 else "expense"
                            category = (row.get(category_col) or "").strip() if category_col else ""
                            category = self._rule_category(description, db) or category or UNCATEGORIZED
                        except ValueError as exc:
                            errors.append(f"第 {line_number} 行：{exc}")
                            continue
                        external_id = (row.get(id_col) or "").strip() if id_col else ""
                        fingerprint = f"id\x1f{external_id}" if external_id else "\x1f".join((transaction_date, description.casefold(), str(amount_cents)))
                        if not external_id and kind == "refund":
                            fingerprint += "\x1frefund"
                        source_hash = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()
                        cursor = db.execute(
                            "INSERT OR IGNORE INTO transactions(date, description, amount_cents, category, source_hash, source_name, kind) VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (transaction_date, description, amount_cents, category, source_hash, source.name, kind),
                        )
                        key = "imported" if cursor.rowcount else "duplicates"
                        report[key] = int(report[key]) + 1
        except (OSError, UnicodeError, csv.Error) as exc:
            errors.append(f"无法读取 CSV：{exc}")
        return report

    def add_transaction(
        self,
        tx_date: str | date,
        description: str,
        amount_cents: int,
        category: str = UNCATEGORIZED,
        account_id: int | None = None,
        kind: str | None = None,
        splits: Iterable[Mapping[str, object]] | None = None,
        note: str = "",
        currency: str = "CNY",
    ) -> dict[str, object]:
        """记录一笔真实收支；金额继续用符号区分支出和流入，退款金额为正数。"""
        if isinstance(tx_date, (date, datetime)):
            tx_date = tx_date.isoformat()
        transaction_date = _parse_date(tx_date)
        description, category = description.strip(), category.strip()
        if not description:
            raise ValueError("交易说明不能为空")
        if not category:
            raise ValueError("交易分类不能为空")
        note = str(note or "").strip()
        currency = currency.strip().upper() if isinstance(currency, str) else ""
        if not currency:
            raise ValueError("交易币种不能为空")
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int):
            raise ValueError("交易金额须以整数分表示")
        if kind is None:
            kind = "income" if amount_cents > 0 else "expense"
        else:
            aliases = {
                "收入": "income", "入账": "income", "income": "income", "in": "income",
                "支出": "expense", "消费": "expense", "expense": "expense", "out": "expense",
                "退款": "refund", "退货退款": "refund", "refund": "refund", "return": "refund",
                "待退款": "refund_pending", "refund_pending": "refund_pending",
            }
            kind = aliases.get(kind.strip().casefold())
            if kind is None:
                raise ValueError("交易类型须为 income、expense、refund 或 refund_pending")
            if kind == "expense":
                amount_cents = -abs(amount_cents)
            else:
                amount_cents = abs(amount_cents)
        if account_id is not None and (isinstance(account_id, bool) or not isinstance(account_id, int)):
            raise ValueError("账户编号须为整数")
        normalized_splits = []
        if splits is not None:
            for row in splits:
                if not isinstance(row, Mapping):
                    raise ValueError("拆分明细格式错误")
                split_category = str(row.get("category") or "").strip()
                split_cents = row.get("amount_cents")
                if isinstance(split_cents, bool) or not isinstance(split_cents, int) or split_cents <= 0:
                    raise ValueError("每项拆分都需要分类和正金额")
                if not split_category:
                    raise ValueError("每项拆分都需要分类和正金额")
                normalized_splits.append((split_category, split_cents, str(row.get("note") or "").strip()))
        if splits is not None:
            if amount_cents >= 0:
                raise ValueError("只有支出交易可以拆分")
            if len(normalized_splits) < 2:
                raise ValueError("拆分至少需要两个分类")
            if sum(row[1] for row in normalized_splits) != -amount_cents:
                raise ValueError("拆分金额之和必须与原支出金额相等")
        with self._connection() as db:
            if account_id is not None and not db.execute("SELECT 1 FROM accounts WHERE id = ?", (account_id,)).fetchone():
                raise ValueError(f"找不到账户：{account_id}")
            cursor = db.execute(
                "INSERT INTO transactions(date, description, amount_cents, category, currency, note, source_hash, account_id, kind) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (transaction_date, description, amount_cents, category, currency, note, uuid.uuid4().hex, account_id, kind),
            )
            if normalized_splits:
                db.executemany(
                    "INSERT INTO splits(transaction_id, category, amount_cents, note, position) VALUES (?, ?, ?, ?, ?)",
                    [
                        (cursor.lastrowid, split_category, split_cents, split_note, position)
                        for position, (split_category, split_cents, split_note) in enumerate(normalized_splits)
                    ],
                )
            return {
                "id": cursor.lastrowid,
                "date": transaction_date,
                "description": description,
                "amount_cents": amount_cents,
                "amount": _money(amount_cents),
                "category": category,
                "currency": currency,
                "note": note,
                "account_id": account_id,
                "kind": kind,
            }

    def register_refund(
        self,
        expense_id: int | str,
        amount_cents: int,
        date: str | date | None = None,
        description: str = "",
        pending: bool = False,
        account_id: int | None = None,
        *,
        tx_date: str | date | None = None,
        allocations: Iterable[Mapping[str, object]] | None = None,
    ) -> dict[str, object]:
        """从原支出直接登记到账或待到账退款，并在同一事务内建立关联。"""
        expense_id = self._id(expense_id)
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) or amount_cents <= 0:
            raise ValueError("退款金额须为大于零的整数分")
        if not isinstance(pending, bool):
            raise ValueError("待退款状态无效")
        if date is not None and tx_date is not None:
            raise ValueError("日期只能指定一次")
        tx_date = tx_date if tx_date is not None else date
        if tx_date is None:
            tx_date = datetime.today().date()
        if not isinstance(tx_date, str):
            tx_date = tx_date.isoformat()
        transaction_date = _parse_date(tx_date)
        description = description.strip()
        kind = "refund_pending" if pending else "refund"

        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            expense = db.execute(
                "SELECT id, description, category, currency, account_id, kind FROM transactions WHERE id = ?",
                (expense_id,),
            ).fetchone()
            if expense is None or expense["kind"] != "expense":
                raise ValueError("退款只能关联到支出记录")
            normalized_allocations = self._normalize_refund_allocations(
                allocations, amount_cents
            )
            category = str(expense["category"] or UNCATEGORIZED)
            if normalized_allocations:
                self._validate_refund_allocation_limits(
                    db, expense_id, normalized_allocations
                )
            elif not db.execute(
                "SELECT 1 FROM splits WHERE transaction_id = ?", (expense_id,)
            ).fetchone():
                normalized_allocations = [(category, amount_cents)]
            if not description:
                description = f"{expense['description']}退款"
            if account_id is None:
                account_id = expense["account_id"]
            elif isinstance(account_id, bool) or not isinstance(account_id, int):
                raise ValueError("账户编号须为整数")
            if account_id is not None and not db.execute(
                "SELECT 1 FROM accounts WHERE id = ?", (account_id,)
            ).fetchone():
                raise ValueError(f"找不到账户：{account_id}")

            cursor = db.execute(
                "INSERT INTO transactions(date, description, amount_cents, category, currency, source_hash, account_id, kind) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (transaction_date, description, amount_cents, category, expense["currency"], uuid.uuid4().hex, account_id, kind),
            )
            refund_id = int(cursor.lastrowid)
            transactions, links = self._refund_state(db)
            calculate_refund_link(transactions, links, str(refund_id), str(expense_id))
            db.execute(
                "INSERT INTO refund_links(refund_id, expense_id) VALUES (?, ?)",
                (refund_id, expense_id),
            )
            if normalized_allocations:
                db.executemany(
                    "INSERT INTO refund_allocations(refund_id, category, amount_cents, position) "
                    "VALUES (?, ?, ?, ?)",
                    [
                        (refund_id, item_category, item_amount, position)
                        for position, (item_category, item_amount) in enumerate(normalized_allocations)
                    ],
                )
        return {
            "id": refund_id,
            "date": transaction_date,
            "description": description,
            "amount": _money(amount_cents),
            "amount_cents": amount_cents,
            "category": category,
            "currency": expense["currency"],
            "kind": kind,
            "status": "pending" if pending else "received",
            "account_id": account_id,
            "linked_expense_id": expense_id,
        }

    def update_refund(
        self,
        refund_id: int | str,
        *,
        amount_cents: int | None = None,
        tx_date: str | date | None = None,
        date: str | date | None = None,
        description: str | None = None,
        pending: bool | None = None,
        expense_id: int | str | None = None,
    ) -> dict[str, object]:
        """修改退款并重新校验目标支出的累计退款上限。"""
        refund_id = self._id(refund_id)
        if tx_date is not None and date is not None:
            raise ValueError("日期只能指定一次")
        tx_date = tx_date if tx_date is not None else date
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT t.id, t.date, t.description, t.amount_cents, t.category, t.currency, t.note, t.kind, t.account_id, r.expense_id "
                "FROM transactions t LEFT JOIN refund_links r ON r.refund_id = t.id WHERE t.id = ?",
                (refund_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"找不到退款：{refund_id}")
            if row["kind"] not in ("refund", "refund_pending"):
                raise ValueError("只能修改退款记录")
            current_expense_id = row["expense_id"]
            if current_expense_id is None and expense_id is None:
                raise ValueError("退款尚未关联原支出")
            target_expense_id = self._id(expense_id) if expense_id is not None else int(current_expense_id)
            amount = abs(int(row["amount_cents"])) if amount_cents is None else amount_cents
            if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
                raise ValueError("退款金额须为大于零的整数分")
            if pending is not None and not isinstance(pending, bool):
                raise ValueError("待退款状态无效")
            new_kind = row["kind"]
            if pending is not None:
                new_kind = "refund_pending" if pending else "refund"
            new_date = _parse_date(tx_date.isoformat() if not isinstance(tx_date, str) else tx_date) if tx_date is not None else row["date"]
            new_description = row["description"] if description is None else description.strip()
            if not new_description:
                raise ValueError("交易说明不能为空")
            db.execute(
                "UPDATE transactions SET date = ?, description = ?, amount_cents = ?, kind = ? WHERE id = ?",
                (new_date, new_description, amount, new_kind, refund_id),
            )
            if target_expense_id != current_expense_id or amount != abs(int(row["amount_cents"])):
                db.execute("DELETE FROM refund_allocations WHERE refund_id = ?", (refund_id,))
            transactions, links = self._refund_state(db)
            calculate_refund_link(transactions, links, str(refund_id), str(target_expense_id))
            db.execute(
                "INSERT INTO refund_links(refund_id, expense_id) VALUES (?, ?) "
                "ON CONFLICT(refund_id) DO UPDATE SET expense_id = excluded.expense_id",
                (refund_id, target_expense_id),
            )
            return {
                "id": refund_id,
                "date": new_date,
                "description": new_description,
                "amount": _money(amount),
                "amount_cents": amount,
                "category": row["category"],
                "currency": row["currency"],
                "kind": new_kind,
                "status": "pending" if new_kind == "refund_pending" else "received",
                "account_id": row["account_id"],
                "linked_expense_id": target_expense_id,
            }

    def delete_refund(self, refund_id: int | str) -> bool:
        """删除退款交易及其关联；支出和普通收入不能通过此接口删除。"""
        refund_id = self._id(refund_id)
        with self._connection() as db:
            row = db.execute("SELECT kind FROM transactions WHERE id = ?", (refund_id,)).fetchone()
            if row is None:
                return False
            if row["kind"] not in ("refund", "refund_pending"):
                raise ValueError("只能删除退款记录")
            cursor = db.execute("DELETE FROM transactions WHERE id = ?", (refund_id,))
            return bool(cursor.rowcount)

    @staticmethod
    def _reimbursement_records(
        db: sqlite3.Connection,
        expense_id: int | None = None,
        pending_only: bool = False,
    ) -> list[dict[str, object]]:
        conditions = []
        values: list[object] = []
        if expense_id is not None:
            conditions.append("e.expense_id = ?")
            values.append(expense_id)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        rows = db.execute(
            "SELECT e.expense_id, e.purpose, t.date, t.description, t.category, t.amount_cents "
            "FROM reimbursable_expenses e JOIN transactions t ON t.id = e.expense_id"
            + where
            + " ORDER BY t.date DESC, e.expense_id DESC",
            values,
        ).fetchall()
        records: list[dict[str, object]] = []
        for row in rows:
            incomes = [
                {
                    "income_id": income["income_id"],
                    "date": income["date"],
                    "description": income["description"],
                    "amount_cents": int(income["amount_cents"]),
                }
                for income in db.execute(
                    "SELECT l.income_id, t.date, t.description, t.amount_cents "
                    "FROM reimbursement_links l JOIN transactions t ON t.id = l.income_id "
                    "WHERE l.expense_id = ? ORDER BY t.date, l.income_id",
                    (row["expense_id"],),
                )
            ]
            expense_amount_cents = abs(int(row["amount_cents"]))
            linked_amount_cents = sum(int(income["amount_cents"]) for income in incomes)
            remaining_amount_cents = max(0, expense_amount_cents - linked_amount_cents)
            if pending_only and remaining_amount_cents == 0:
                continue
            records.append(
                {
                    "expense_id": int(row["expense_id"]),
                    "purpose": row["purpose"],
                    "expense_date": row["date"],
                    "expense_description": row["description"],
                    "expense_category": row["category"],
                    "expense_amount_cents": expense_amount_cents,
                    "linked_amount_cents": linked_amount_cents,
                    "remaining_amount_cents": remaining_amount_cents,
                    "status": "pending" if remaining_amount_cents else "complete",
                    "income_transactions": incomes,
                }
            )
        return records

    def mark_reimbursable(self, expense_id: int | str, purpose: str) -> dict[str, object]:
        """标记一笔原支出可报销，并保存用途，不修改原交易。"""
        expense_id = self._id(expense_id)
        purpose = str(purpose or "").strip()
        if not purpose:
            raise ValueError("报销用途不能为空")
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            expense = db.execute(
                "SELECT kind, amount_cents FROM transactions WHERE id = ?", (expense_id,)
            ).fetchone()
            if expense is None or expense["kind"] != "expense" or int(expense["amount_cents"]) >= 0:
                raise ValueError(f"找不到支出交易：{expense_id}")
            db.execute(
                "INSERT INTO reimbursable_expenses(expense_id, purpose) VALUES (?, ?) "
                "ON CONFLICT(expense_id) DO UPDATE SET purpose = excluded.purpose",
                (expense_id, purpose),
            )
            return self._reimbursement_records(db, expense_id)[0]

    def link_reimbursement(
        self,
        expense_id: int | str,
        income_id: int | str,
    ) -> dict[str, object]:
        """将已有普通收入关联到报销支出，不创建或修改任何交易。"""
        expense_id, income_id = self._id(expense_id), self._id(income_id)
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            expense = db.execute(
                "SELECT t.kind, t.amount_cents FROM transactions t "
                "JOIN reimbursable_expenses e ON e.expense_id = t.id WHERE t.id = ?",
                (expense_id,),
            ).fetchone()
            if expense is None or expense["kind"] != "expense" or int(expense["amount_cents"]) >= 0:
                raise ValueError(f"找不到已标记报销的支出：{expense_id}")
            income = db.execute(
                "SELECT kind, amount_cents FROM transactions WHERE id = ?", (income_id,)
            ).fetchone()
            if income is None or income["kind"] != "income" or int(income["amount_cents"]) <= 0:
                raise ValueError(f"找不到普通收入交易：{income_id}")
            existing_link = db.execute(
                "SELECT expense_id FROM reimbursement_links WHERE income_id = ?", (income_id,)
            ).fetchone()
            if existing_link is not None:
                if int(existing_link["expense_id"]) != expense_id:
                    raise ValueError(f"收入交易已关联其他报销：{income_id}")
            else:
                totals = db.execute(
                    "SELECT COALESCE(SUM(t.amount_cents), 0) AS linked_cents "
                    "FROM reimbursement_links l JOIN transactions t ON t.id = l.income_id "
                    "WHERE l.expense_id = ?",
                    (expense_id,),
                ).fetchone()
                linked_amount_cents = int(totals["linked_cents"])
                income_amount_cents = int(income["amount_cents"])
                if linked_amount_cents + income_amount_cents > abs(int(expense["amount_cents"])):
                    raise ValueError("累计报销金额不能超过原支出金额")
                db.execute(
                    "INSERT INTO reimbursement_links(income_id, expense_id) VALUES (?, ?)",
                    (income_id, expense_id),
                )
            return self._reimbursement_records(db, expense_id)[0]

    def list_reimbursements(
        self,
        expense_id: int | str | None = None,
        pending_only: bool = False,
    ) -> list[dict[str, object]]:
        """列出已标记报销的支出及到账关联；可仅列出仍有待收余额的支出。"""
        if not isinstance(pending_only, bool):
            raise ValueError("待收筛选无效")
        normalized_expense_id = self._id(expense_id) if expense_id is not None else None
        with self._connection() as db:
            return self._reimbursement_records(db, normalized_expense_id, pending_only)

    def export_reimbursements_csv(self, path: str | Path) -> int:
        """导出报销跟踪清单，每笔已标记支出一行。"""
        records = self.list_reimbursements()
        destination = Path(path).expanduser()
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow((
                "原支出编号", "日期", "原交易", "用途", "垫付金额", "已回款", "剩余金额", "回款交易编号",
            ))
            for record in records:
                incomes = record["income_transactions"]
                income_ids = ",".join(str(income["income_id"]) for income in incomes)
                writer.writerow((
                    record["expense_id"], record["expense_date"], record["expense_description"],
                    record["purpose"],
                    self._format_csv_money(record["expense_amount_cents"]),
                    self._format_csv_money(record["linked_amount_cents"]),
                    self._format_csv_money(record["remaining_amount_cents"]), income_ids,
                ))
        return len(records)

    @staticmethod
    def _format_csv_money(amount_cents: int) -> str:
        cents = int(amount_cents)
        sign = "-" if cents < 0 else ""
        cents = abs(cents)
        return f"{sign}{cents // 100}.{cents % 100:02d}"

    def export_csv(
        self,
        destination: str | Path | TextIO,
        month: str | None = None,
        *,
        from_date: str | None = None,
        to_date: str | None = None,
        category: str | None = None,
    ) -> int:
        """按月份、日期范围或分类导出逐笔交易明细为 CSV。"""
        if month:
            month = _month(month)
        records = self.transactions(
            month=month, category=category, from_date=from_date, to_date=to_date
        )
        close_stream = not hasattr(destination, "write")
        if close_stream:
            path = Path(destination).expanduser()
            path.parent.mkdir(parents=True, exist_ok=True)
            stream = path.open("w", encoding="utf-8-sig", newline="")
        else:
            stream = destination
        try:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(("交易编号", "日期", "摘要", "分类", "收支类型", "金额（元）", "账户", "备注"))
            labels = {"income": "收入", "expense": "支出", "refund": "退款", "refund_pending": "待退款"}
            for record in records:
                writer.writerow((
                    record["id"], record["date"], record["description"], record["category"],
                    labels.get(str(record["kind"]), record["kind"]),
                    self._format_csv_money(int(record["amount_cents"])),
                    record.get("account_name") or "", record.get("note") or "",
                ))
            return len(records)
        finally:
            if close_stream:
                stream.close()

    def transactions(
        self,
        month: str | None = None,
        category: str | None = None,
        search: str | None = None,
        account_id: int | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> list[dict[str, object]]:
        with self._connection() as db:
            rows = self._transaction_rows(
                db, month=month, category=category, search=search, account_id=account_id,
                from_date=from_date, to_date=to_date,
            )
            return [self._transaction_dict(row, row["linked_expense_id"]) for row in rows]

    def preview_uncategorized_category(
        self,
        keyword: str,
        from_date: str | date | None = None,
        to_date: str | date | None = None,
    ) -> dict[str, object]:
        keyword, from_date, to_date = self._normalize_uncategorized_filters(
            keyword, from_date, to_date
        )
        with self._connection() as db:
            rows = self._uncategorized_matches(db, keyword, from_date, to_date)
            token = self._uncategorized_token(keyword, from_date, to_date, rows)
        totals_by_currency_cents: dict[str, int] = {}
        for row in rows:
            currency = str(row["currency"])
            totals_by_currency_cents[currency] = totals_by_currency_cents.get(currency, 0) + int(
                row["amount_cents"]
            )
        transactions = [
            {
                **self._transaction_dict(row, row["linked_expense_id"]),
                "amount_text": self._format_csv_money(int(row["amount_cents"])),
            }
            for row in rows
        ]
        return {
            "keyword": keyword,
            "from_date": from_date,
            "to_date": to_date,
            "transactions": transactions,
            "count": len(rows),
            "totals_by_currency": {
                currency: _money(cents) for currency, cents in sorted(totals_by_currency_cents.items())
            },
            "totals_by_currency_cents": dict(sorted(totals_by_currency_cents.items())),
            "totals_by_currency_text": {
                currency: self._format_csv_money(cents)
                for currency, cents in sorted(totals_by_currency_cents.items())
            },
            "token": token,
        }

    def confirm_uncategorized_category(
        self,
        keyword: str,
        category: str,
        token: str,
        from_date: str | date | None = None,
        to_date: str | date | None = None,
    ) -> int:
        keyword, from_date, to_date = self._normalize_uncategorized_filters(
            keyword, from_date, to_date
        )
        category = category.strip() if isinstance(category, str) else ""
        if not category or category == UNCATEGORIZED:
            raise ValueError("目标分类无效")
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = self._uncategorized_matches(db, keyword, from_date, to_date)
            current_token = self._uncategorized_token(keyword, from_date, to_date, rows)
            if not isinstance(token, str) or token != current_token:
                raise ValueError("预览已失效，请重新预览后确认")
            if not db.execute(
                "SELECT 1 FROM (SELECT category FROM transactions "
                "UNION ALL SELECT category FROM splits "
                "UNION ALL SELECT category FROM budgets "
                "UNION ALL SELECT category FROM rules) WHERE category = ? LIMIT 1",
                (category,),
            ).fetchone():
                raise ValueError("目标分类必须是已有分类")
            return self._set_categories(db, (int(row["id"]) for row in rows), category)

    def refund_links(self) -> list[dict[str, int]]:
        """列出持久化的退款与原支出关联。"""
        with self._connection() as db:
            return [
                {"refund_id": row["refund_id"], "expense_id": row["expense_id"]}
                for row in db.execute("SELECT refund_id, expense_id FROM refund_links ORDER BY refund_id")
            ]

    def link_refund(self, refund_id: int | str, expense_id: int | str) -> dict[str, int]:
        """关联退款和原支出，并确保累计退款不超过支出金额。"""
        refund_id, expense_id = self._id(refund_id), self._id(expense_id)
        with self._connection() as db:
            # Serialize the balance check and write so concurrent partial refunds cannot
            # both consume the same remaining amount.
            db.execute("BEGIN IMMEDIATE")
            transactions, links = self._refund_state(db)
            calculate_refund_link(transactions, links, str(refund_id), str(expense_id))
            db.execute(
                "INSERT INTO refund_links(refund_id, expense_id) VALUES (?, ?) "
                "ON CONFLICT(refund_id) DO UPDATE SET expense_id = excluded.expense_id",
                (refund_id, expense_id),
            )
            db.execute("DELETE FROM refund_allocations WHERE refund_id = ?", (refund_id,))
        return {"refund_id": refund_id, "expense_id": expense_id}

    def unlink_refund(self, refund_id: int | str) -> bool:
        """解除一笔退款的关联，返回是否删除了原有关联。"""
        refund_id = self._id(refund_id)
        with self._connection() as db:
            cursor = db.execute("DELETE FROM refund_links WHERE refund_id = ?", (refund_id,))
            db.execute("DELETE FROM refund_allocations WHERE refund_id = ?", (refund_id,))
            return bool(cursor.rowcount)

    @staticmethod
    def _normalize_refund_allocations(
        allocations: Iterable[Mapping[str, object]] | None,
        amount_cents: int,
    ) -> list[tuple[str, int]] | None:
        if allocations is None:
            return None
        normalized: list[tuple[str, int]] = []
        categories: set[str] = set()
        for item in allocations:
            if not isinstance(item, Mapping):
                raise ValueError("退款分类分配格式无效")
            raw_category = item.get("category")
            category = raw_category.strip() if isinstance(raw_category, str) else ""
            item_amount = item.get("amount_cents")
            if not category:
                raise ValueError("退款分类不能为空")
            if category in categories:
                raise ValueError("退款分类不能重复")
            if (
                isinstance(item_amount, bool)
                or not isinstance(item_amount, int)
                or item_amount <= 0
            ):
                raise ValueError("退款分类金额须为大于零的整数分")
            categories.add(category)
            normalized.append((category, item_amount))
        if not normalized:
            return None
        if sum(item_amount for _, item_amount in normalized) != amount_cents:
            raise ValueError("退款分类分配金额之和须与退款金额相等")
        return normalized

    @staticmethod
    def _validate_refund_allocation_limits(
        db: sqlite3.Connection,
        expense_id: int,
        allocations: list[tuple[str, int]],
    ) -> None:
        split_rows = db.execute(
            "SELECT category, amount_cents FROM splits WHERE transaction_id = ? ORDER BY position, id",
            (expense_id,),
        ).fetchall()
        if not split_rows:
            raise ValueError("原消费未拆分，不能指定退款分类分配")
        split_amounts: dict[str, int] = {}
        for row in split_rows:
            category = str(row["category"] or UNCATEGORIZED)
            split_amounts[category] = split_amounts.get(category, 0) + int(row["amount_cents"])
        for category, _ in allocations:
            if category not in split_amounts:
                raise ValueError("退款分类必须属于原消费拆分分类")

        transactions, links = Ledger._refund_state(db)
        by_id = {str(item["id"]): item for item in transactions}
        linked_refund_ids = {
            str(link["refund_id"])
            for link in links
            if str(link["expense_id"]) == str(expense_id)
        }
        source_transactions = [
            item
            for item in transactions
            if str(item["id"]) == str(expense_id) or str(item["id"]) in linked_refund_ids
        ]
        source_links = [
            link for link in links if str(link["refund_id"]) in linked_refund_ids
        ]
        source_splits = [
            {
                "transaction_id": expense_id,
                "category": str(row["category"] or UNCATEGORIZED),
                "amount_cents": int(row["amount_cents"]),
            }
            for row in split_rows
        ]
        if linked_refund_ids:
            placeholders = ",".join("?" for _ in linked_refund_ids)
            allocation_rows = [
                dict(row)
                for row in db.execute(
                    "SELECT refund_id, category, amount_cents FROM refund_allocations "
                    f"WHERE refund_id IN ({placeholders}) ORDER BY refund_id, position",
                    tuple(sorted(int(refund_id) for refund_id in linked_refund_ids)),
                )
            ]
        else:
            allocation_rows = []
        source_expense = by_id[str(expense_id)]
        prior_summary = calculate_refund_summary(
            source_transactions,
            source_links,
            str(source_expense["date"])[:7],
            source_splits,
            allocation_rows,
        )
        used_by_category = {
            str(item["category"]): int(item["refund_cents"])
            + int(item["pending_refund_cents"])
            for item in prior_summary["categories"]
        }
        for category, amount in allocations:
            if used_by_category.get(category, 0) + amount > split_amounts[category]:
                raise ValueError("分类退款不能超过原消费该分类金额")

    def refund_candidates(self, refund_id: int | str, query: str = "") -> list[dict[str, object]]:
        """搜索可关联的支出，并给出已退金额和剩余金额。"""
        refund_id = self._id(refund_id)
        with self._connection() as db:
            transactions, links = self._refund_state(db)
            candidates = search_refund_candidates(transactions, links, str(refund_id), query)
        return [
            {
                **candidate,
                "amount": _money(int(candidate["amount_cents"])),
                "amount_cents": int(candidate["amount_cents"]),
            }
            for candidate in candidates
        ]

    def refund_detail(self, transaction_id: int | str) -> dict[str, object]:
        """读取交易及其关联退款，返回原支出、累计退款和净支出。"""
        transaction_id = self._id(transaction_id)
        with self._connection() as db:
            transaction_rows = db.execute(
                "SELECT t.id, t.date, t.description, t.amount_cents, t.category, t.currency, t.note, t.kind, "
                "t.account_id, a.name AS account_name, r.expense_id AS linked_expense_id "
                "FROM transactions t LEFT JOIN accounts a ON a.id = t.account_id "
                "LEFT JOIN refund_links r ON r.refund_id = t.id"
            ).fetchall()
            records = {row["id"]: self._transaction_dict(row, row["linked_expense_id"]) for row in transaction_rows}
            transaction = records.get(transaction_id)
            if transaction is None:
                raise ValueError(f"找不到交易：{transaction_id}")
            if transaction["kind"] in ("refund", "refund_pending"):
                expense_id = transaction["linked_expense_id"]
            elif transaction["kind"] == "expense":
                expense_id = transaction_id
            else:
                expense_id = None
            linked_expense = records.get(expense_id) if expense_id is not None else None
            linked_refunds = [
                item for item in records.values()
                if item["kind"] == "refund" and item["linked_expense_id"] == expense_id
            ] if expense_id is not None else []
            pending_refunds = [
                item for item in records.values()
                if item["kind"] == "refund_pending" and item["linked_expense_id"] == expense_id
            ] if expense_id is not None else []
            linked_refunds.sort(key=lambda item: (str(item["date"]), int(item["id"])))
            pending_refunds.sort(key=lambda item: (str(item["date"]), int(item["id"])))
            refunded_cents = sum(int(item["amount_cents"]) for item in linked_refunds)
            pending_cents = sum(int(item["amount_cents"]) for item in pending_refunds)
            original_cents = abs(int(linked_expense["amount_cents"])) if linked_expense else 0
        return {
            "transaction": transaction,
            "linked_expense": linked_expense,
            "linked_refunds": linked_refunds,
            "pending_refunds": pending_refunds,
            "original_expense_cents": original_cents,
            "linked_refund_cents": refunded_cents,
            "pending_refund_cents": pending_cents,
            "remaining_net_expense_cents": max(0, original_cents - refunded_cents),
            "refundable_cents": max(0, original_cents - refunded_cents - pending_cents),
        }

    @staticmethod
    def _set_categories(
        db: sqlite3.Connection,
        transaction_ids: Iterable[int],
        category: str,
    ) -> int:
        cursor = db.executemany(
            "UPDATE transactions SET category = ? WHERE id = ?",
            ((category, transaction_id) for transaction_id in transaction_ids),
        )
        return int(cursor.rowcount)

    def set_category(self, transaction_id: int, category: str) -> None:
        category = category.strip()
        if not category:
            raise ValueError("分类不能为空")
        with self._connection() as db:
            if not self._set_categories(db, (transaction_id,), category):
                raise ValueError(f"找不到交易：{transaction_id}")

    def summary(self, month: str, *, currency: str | None = None) -> dict[str, object]:
        """汇总月份收支；指定币种时只统计该币种，不指定时保持原有口径。"""
        month = _month(month)
        if currency is not None:
            currency = _currency(currency)
        with self._connection() as db:
            transactions, links = self._refund_state(db)
            split_rows = db.execute(
                """SELECT s.transaction_id, s.category, s.amount_cents
                   FROM splits s JOIN transactions t ON t.id = s.transaction_id
                   WHERE t.kind = 'expense'
                   ORDER BY s.position, s.id""",
            ).fetchall()
            split_data = [dict(row) for row in split_rows]
            allocation_rows = db.execute(
                "SELECT refund_id, category, amount_cents FROM refund_allocations "
                "ORDER BY position, id",
            ).fetchall()
            allocation_data = [dict(row) for row in allocation_rows]
            if currency is not None:
                transactions = [
                    item for item in transactions if item["currency"] == currency
                ]
                transaction_ids = {str(item["id"]) for item in transactions}
                links = [
                    item for item in links
                    if str(item["refund_id"]) in transaction_ids
                    and str(item["expense_id"]) in transaction_ids
                ]
                split_data = [
                    item for item in split_data
                    if str(item["transaction_id"]) in transaction_ids
                ]
                allocation_data = [
                    item for item in allocation_data
                    if str(item["refund_id"]) in transaction_ids
                ]
            month_transactions = [item for item in transactions if str(item["date"])[:7] == month]
            ordinary_income_by_category: dict[str, int] = {}
            for item in month_transactions:
                if item["kind"] == "income":
                    category = str(item.get("category") or UNCATEGORIZED)
                    ordinary_income_by_category[category] = (
                        ordinary_income_by_category.get(category, 0) + int(item["amount_cents"])
                    )
            refund_summary = calculate_refund_summary(
                transactions, links, month, split_data, allocation_data
            )
        cashflow = refund_summary["cashflow"]
        consumption = refund_summary["consumption"]
        category_data: dict[str, dict[str, int]] = {
            category: {
                "income_cents": income_cents,
                "gross_expense_cents": 0,
                "refund_cents": 0,
                "pending_refund_cents": 0,
                "net_expense_cents": 0,
            }
            for category, income_cents in ordinary_income_by_category.items()
        }
        for item in refund_summary["categories"]:
            category = str(item["category"])
            category_data[category] = {
                "income_cents": category_data.get(category, {}).get("income_cents", 0),
                "gross_expense_cents": int(item["gross_expense_cents"]),
                "refund_cents": int(item["refund_cents"]),
                "pending_refund_cents": int(item["pending_refund_cents"]),
                "net_expense_cents": int(item["net_expense_cents"]),
            }
        income_cents = int(cashflow["income_cents"])
        expense_cents = int(cashflow["expense_cents"])
        refund_cents = int(cashflow["refund_cents"])
        return {
            "month": month,
            "income": _money(income_cents),
            "expenses": _money(expense_cents),
            "refunds": _money(refund_cents),
            "net": _money(int(cashflow["net_cents"])),
            "cashflow": refund_summary["cashflow"],
            "consumption": refund_summary["consumption"],
            "categories": [
                {
                    "category": category,
                    "income": _money(values["income_cents"]),
                    "expenses": _money(values["gross_expense_cents"]),
                    "refund_cents": values["refund_cents"],
                    "pending_refund_cents": values["pending_refund_cents"],
                    "net_expense_cents": values["net_expense_cents"],
                }
                for category, values in sorted(category_data.items())
            ],
        }

    def rules(self) -> list[dict[str, str]]:
        with self._connection() as db:
            return [dict(row) for row in db.execute("SELECT keyword, category FROM rules ORDER BY id")]

    def add_rule(self, keyword: str, category: str) -> None:
        keyword, category = keyword.strip(), category.strip()
        if not keyword or not category:
            raise ValueError("关键词和分类不能为空")
        with self._connection() as db:
            db.execute("INSERT INTO rules(keyword, category) VALUES (?, ?) ON CONFLICT(keyword) DO UPDATE SET category = excluded.category", (keyword, category))
            for row in db.execute("SELECT id, description FROM transactions"):
                if keyword.casefold() in row["description"].casefold():
                    db.execute("UPDATE transactions SET category = ? WHERE id = ?", (category, row["id"]))

    def set_budget(self, month: str, category: str, amount: object) -> None:
        month, category = _month(month), category.strip()
        if not category:
            raise ValueError("分类不能为空")
        amount_cents = parse_money(amount)
        if amount_cents <= 0:
            raise ValueError("预算金额必须大于 0")
        with self._connection() as db:
            db.execute(
                "INSERT INTO budgets(month, category, amount_cents) VALUES (?, ?, ?) ON CONFLICT(month, category) DO UPDATE SET amount_cents = excluded.amount_cents",
                (month, category, amount_cents),
            )

    def budgets(self, month: str) -> list[dict[str, object]]:
        from pocket_ledger.category_budgets.service import monthly_progress

        # Keep this established Ledger API in sync with the category-budget
        # service. The shared calculation uses the same net expense figures as
        # the monthly summary, including splits and linked refunds.
        return [
            {
                "category": item["category"],
                "amount": item["amount"],
                "spent": item["spent"],
                "progress": item["progress"],
                "amount_cents": item["amount_cents"],
                "spent_cents": item["spent_cents"],
                "remaining": item["remaining"],
                "remaining_cents": item["remaining_cents"],
                "over_budget": item["over_budget"],
            }
            for item in monthly_progress(self, month)
        ]
