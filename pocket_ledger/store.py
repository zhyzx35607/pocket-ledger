"""SQLite 存储、账单导入、分类和汇总。"""

from __future__ import annotations

import csv
import hashlib
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Iterator


CENT = Decimal("0.01")
UNCATEGORIZED = "未分类"

DATE_COLUMNS = ("日期", "交易日期", "date", "交易时间", "交易创建时间", "time")
DESCRIPTION_COLUMNS = ("摘要", "交易摘要", "备注", "商户", "交易对方", "交易说明", "商品", "商品说明", "description", "merchant", "name")
AMOUNT_COLUMNS = ("金额", "金额(元)", "金额（元）", "交易金额", "amount")
INCOME_COLUMNS = ("收入", "收入金额", "贷方发生额", "income")
EXPENSE_COLUMNS = ("支出", "支出金额", "借方发生额", "expense")
CATEGORY_COLUMNS = ("分类", "类别", "category")
TYPE_COLUMNS = ("收支", "收/支", "类型", "交易类型", "type")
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
                PRIMARY KEY (month, category)
            );
            """
        )
        columns = {row["name"] for row in db.execute("PRAGMA table_info(transactions)")}
        if "source_name" not in columns:
            db.execute("ALTER TABLE transactions ADD COLUMN source_name TEXT NOT NULL DEFAULT ''")
        if "account_id" not in columns:
            db.execute("ALTER TABLE transactions ADD COLUMN account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL")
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
                            elif transaction_type in ("收入", "入账", "income", "in"):
                                amount_cents = abs(amount_cents)
                            category = (row.get(category_col) or "").strip() if category_col else ""
                            category = self._rule_category(description, db) or category or UNCATEGORIZED
                        except ValueError as exc:
                            errors.append(f"第 {line_number} 行：{exc}")
                            continue
                        external_id = (row.get(id_col) or "").strip() if id_col else ""
                        fingerprint = f"id\x1f{external_id}" if external_id else "\x1f".join((transaction_date, description.casefold(), str(amount_cents)))
                        source_hash = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()
                        cursor = db.execute(
                            "INSERT OR IGNORE INTO transactions(date, description, amount_cents, category, source_hash, source_name) VALUES (?, ?, ?, ?, ?, ?)",
                            (transaction_date, description, amount_cents, category, source_hash, source.name),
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
    ) -> dict[str, object]:
        """记录一笔真实收支；默认保留为未归属账目。"""
        if isinstance(tx_date, (date, datetime)):
            tx_date = tx_date.isoformat()
        transaction_date = _parse_date(tx_date)
        description, category = description.strip(), category.strip()
        if not description:
            raise ValueError("交易说明不能为空")
        if not category:
            raise ValueError("交易分类不能为空")
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int):
            raise ValueError("交易金额须以整数分表示")
        if account_id is not None and (isinstance(account_id, bool) or not isinstance(account_id, int)):
            raise ValueError("账户编号须为整数")
        with self._connection() as db:
            if account_id is not None and not db.execute("SELECT 1 FROM accounts WHERE id = ?", (account_id,)).fetchone():
                raise ValueError(f"找不到账户：{account_id}")
            cursor = db.execute(
                "INSERT INTO transactions(date, description, amount_cents, category, source_hash, account_id) VALUES (?, ?, ?, ?, ?, ?)",
                (transaction_date, description, amount_cents, category, uuid.uuid4().hex, account_id),
            )
            return {
                "id": cursor.lastrowid,
                "date": transaction_date,
                "description": description,
                "amount_cents": amount_cents,
                "amount": _money(amount_cents),
                "category": category,
                "account_id": account_id,
            }

    def transactions(
        self,
        month: str | None = None,
        category: str | None = None,
        search: str | None = None,
        account_id: int | None = None,
    ) -> list[dict[str, object]]:
        conditions: list[str] = []
        values: list[object] = []
        if month:
            month = _month(month)
            conditions.append("t.date LIKE ?")
            values.append(month + "-%")
        if category:
            conditions.append("t.category = ?")
            values.append(category)
        if search:
            conditions.append("t.description LIKE ?")
            values.append("%" + search + "%")
        if account_id is not None:
            conditions.append("t.account_id = ?")
            values.append(account_id)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        with self._connection() as db:
            rows = db.execute(
                "SELECT t.id, t.date, t.description, t.amount_cents, t.category, t.account_id, a.name AS account_name "
                "FROM transactions t LEFT JOIN accounts a ON a.id = t.account_id"
                + where
                + " ORDER BY t.date DESC, t.id DESC",
                values,
            )
            return [
                {"id": row["id"], "date": row["date"], "description": row["description"], "amount": _money(row["amount_cents"]), "amount_cents": row["amount_cents"], "category": row["category"], "account_id": row["account_id"], "account_name": row["account_name"]}
                for row in rows
            ]

    def set_category(self, transaction_id: int, category: str) -> None:
        category = category.strip()
        if not category:
            raise ValueError("分类不能为空")
        with self._connection() as db:
            cursor = db.execute("UPDATE transactions SET category = ? WHERE id = ?", (category, transaction_id))
            if not cursor.rowcount:
                raise ValueError(f"找不到交易：{transaction_id}")

    def summary(self, month: str) -> dict[str, object]:
        month = _month(month)
        with self._connection() as db:
            rows = db.execute(
                "SELECT id, category, amount_cents FROM transactions WHERE date LIKE ?",
                (month + "-%",),
            ).fetchall()
            split_rows = db.execute(
                """SELECT s.transaction_id, s.category, s.amount_cents
                   FROM splits s JOIN transactions t ON t.id = s.transaction_id
                   WHERE t.date LIKE ? AND t.amount_cents < 0
                   ORDER BY s.position, s.id""",
                (month + "-%",),
            ).fetchall()
        income_cents = sum(row["amount_cents"] for row in rows if row["amount_cents"] > 0)
        expense_cents = -sum(row["amount_cents"] for row in rows if row["amount_cents"] < 0)
        categories: dict[str, list[int]] = {}
        splits_by_transaction: dict[int, list[sqlite3.Row]] = {}
        for split in split_rows:
            splits_by_transaction.setdefault(split["transaction_id"], []).append(split)
        for row in rows:
            if row["amount_cents"] >= 0:
                pair = categories.setdefault(row["category"], [0, 0])
                pair[0] += row["amount_cents"]
            else:
                splits = splits_by_transaction.get(row["id"])
                if splits:
                    for split in splits:
                        pair = categories.setdefault(split["category"], [0, 0])
                        pair[1] += split["amount_cents"]
                else:
                    pair = categories.setdefault(row["category"], [0, 0])
                    pair[1] += -row["amount_cents"]
        return {
            "month": month,
            "income": _money(income_cents),
            "expenses": _money(expense_cents),
            "net": _money(income_cents - expense_cents),
            "categories": [
                {"category": category, "income": _money(amounts[0]), "expenses": _money(amounts[1])}
                for category, amounts in sorted(categories.items())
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
        month = _month(month)
        with self._connection() as db:
            rows = db.execute(
                "SELECT category, amount_cents FROM budgets WHERE month = ? ORDER BY category",
                (month,),
            ).fetchall()
            spending_rows = db.execute(
                """
                SELECT category, SUM(amount_cents) AS spent_cents FROM (
                    SELECT s.category, s.amount_cents
                    FROM splits s JOIN transactions t ON t.id = s.transaction_id
                    WHERE t.date LIKE ? AND t.amount_cents < 0
                    UNION ALL
                    SELECT t.category, -t.amount_cents
                    FROM transactions t
                    WHERE t.date LIKE ? AND t.amount_cents < 0
                      AND NOT EXISTS (
                          SELECT 1 FROM splits s WHERE s.transaction_id = t.id
                      )
                ) GROUP BY category
                """,
                (month + "-%", month + "-%"),
            ).fetchall()
        spent_by_category = {row["category"]: row["spent_cents"] for row in spending_rows}
        result = []
        for row in rows:
            amount_cents = row["amount_cents"]
            spent_cents = spent_by_category.get(row["category"], 0)
            result.append({
                "category": row["category"],
                "amount": _money(amount_cents),
                "spent": _money(spent_cents),
                "progress": spent_cents / amount_cents,
            })
        return result
