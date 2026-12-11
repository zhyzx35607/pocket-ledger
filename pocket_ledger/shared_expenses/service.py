"""聚餐和旅行活动的独立垫付、分摊与结算服务。"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping, Sequence

from pocket_ledger.database import default_db_path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new_id() -> str:
    return uuid.uuid4().hex


def _cents(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label}必须是整数分")
    return value


def split_equally(amount_cents: int, member_ids: Sequence[str]) -> dict[str, int]:
    """将整数分等分，余分按参与者给定顺序逐分分配。"""
    amount_cents = _cents(amount_cents, "金额")
    members = list(member_ids)
    if amount_cents <= 0:
        raise ValueError("金额必须大于零")
    if not members or any(not isinstance(member_id, str) or not member_id for member_id in members):
        raise ValueError("请选择参与成员")
    if len(set(members)) != len(members):
        raise ValueError("参与成员不能重复")
    each, remainder = divmod(amount_cents, len(members))
    return {member_id: each + (index < remainder) for index, member_id in enumerate(members)}


def _clean_name(value: object, label: str) -> str:
    name = str(value or "").strip()
    if not name:
        raise ValueError(f"{label}不能为空")
    return name


def _member_name(members: list[dict[str, str]], member_id: str) -> str:
    for member in members:
        if member["id"] == member_id:
            return member["name"]
    raise ValueError("活动成员不存在")


def _normalize_shares(
    amount_cents: int,
    members: list[dict[str, str]],
    participants: Sequence[str] | None,
    shares: Mapping[str, object] | None,
) -> tuple[str, dict[str, int]]:
    member_ids = {member["id"] for member in members}
    if (participants is None) == (shares is None):
        raise ValueError("请选择等额分摊成员，或填写每人的指定金额")
    if participants is not None:
        selected = list(participants)
        if any(member_id not in member_ids for member_id in selected):
            raise ValueError("分摊成员不属于当前活动")
        return "equal", split_equally(amount_cents, selected)

    assert shares is not None
    normalized: dict[str, int] = {}
    for member_id, value in shares.items():
        if member_id not in member_ids:
            raise ValueError("分摊成员不属于当前活动")
        cents = _cents(value, "分摊金额")
        if cents < 0:
            raise ValueError("分摊金额不能为负数")
        normalized[member_id] = cents
    if not normalized or sum(normalized.values()) != amount_cents:
        raise ValueError("各人分摊金额之和必须等于垫付金额")
    if not any(normalized.values()):
        raise ValueError("至少要有一位成员承担金额")
    return "custom", normalized


def _transfer_id(activity_id: str, from_id: str, to_id: str, amount_cents: int) -> str:
    identity = f"{activity_id}\0{from_id}\0{to_id}\0{amount_cents}"
    return "transfer-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]


def calculate_activity(activity: Mapping[str, object]) -> dict[str, object]:
    """纯计算活动成员的已付、应付、净额和未结清转账建议。"""
    members = list(activity["members"])  # type: ignore[arg-type]
    expenses = list(activity["expenses"])  # type: ignore[arg-type]
    member_ids = [member["id"] for member in members]
    paid = {member_id: 0 for member_id in member_ids}
    owed = {member_id: 0 for member_id in member_ids}
    for expense in expenses:
        payer_id = expense["payer_id"]
        if payer_id not in paid:
            raise ValueError("垫付人不属于当前活动")
        amount_cents = int(expense["amount_cents"])
        paid[payer_id] += amount_cents
        for member_id, share_cents in expense["shares"].items():
            if member_id not in owed:
                raise ValueError("分摊成员不属于当前活动")
            owed[member_id] += int(share_cents)

    net = {member_id: paid[member_id] - owed[member_id] for member_id in member_ids}
    for settlement in activity.get("settled_transfers", []):
        from_id = settlement["from_member_id"]
        to_id = settlement["to_member_id"]
        amount_cents = int(settlement["amount_cents"])
        if from_id not in net or to_id not in net:
            continue
        net[from_id] += amount_cents
        net[to_id] -= amount_cents

    balances = [
        {
            "member_id": member["id"],
            "member_name": member["name"],
            "paid_cents": paid[member["id"]],
            "owed_cents": owed[member["id"]],
            "net_cents": net[member["id"]],
        }
        for member in members
    ]
    debtors = [[member_id, -amount] for member_id, amount in net.items() if amount < 0]
    creditors = [[member_id, amount] for member_id, amount in net.items() if amount > 0]
    transfers: list[dict[str, object]] = []
    debtor_index = creditor_index = 0
    while debtor_index < len(debtors) and creditor_index < len(creditors):
        from_id, debt = debtors[debtor_index]
        to_id, credit = creditors[creditor_index]
        amount_cents = min(debt, credit)
        transfers.append(
            {
                "id": _transfer_id(str(activity["id"]), from_id, to_id, amount_cents),
                "from_member_id": from_id,
                "from_name": _member_name(members, from_id),
                "to_member_id": to_id,
                "to_name": _member_name(members, to_id),
                "amount_cents": amount_cents,
                "settled": False,
            }
        )
        debtors[debtor_index][1] -= amount_cents
        creditors[creditor_index][1] -= amount_cents
        if debtors[debtor_index][1] == 0:
            debtor_index += 1
        if creditors[creditor_index][1] == 0:
            creditor_index += 1

    return {
        "balances": balances,
        "transfers": transfers,
        "net_total_cents": sum(net.values()),
        "all_settled": not transfers,
    }


class SharedExpenseStore:
    """将共享活动保存在独立表中，不创建或更改个人交易。"""

    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path or default_db_path()).expanduser()
        # ``sqlite3.connect(":memory:")`` only keeps data for the lifetime of
        # that one connection.  The store opens a connection per operation for
        # file-backed databases, so retain one connection for an in-memory
        # store as well.  This keeps the same API useful for short-lived CLI
        # commands and smoke tests without changing file-backed behaviour.
        self._memory_db: sqlite3.Connection | None = None
        if str(self.db_path) == ":memory:":
            self._memory_db = sqlite3.connect(":memory:")
            self._memory_db.row_factory = sqlite3.Row
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS shared_expense_activities (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    currency TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    data_json TEXT NOT NULL
                )"""
            )

    @contextmanager
    def _connection(self):
        db = self._memory_db or sqlite3.connect(str(self.db_path))
        if self._memory_db is None:
            db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            if self._memory_db is None:
                db.close()

    def _read(self, activity_id: str) -> dict[str, object]:
        with self._connection() as db:
            row = db.execute(
                "SELECT data_json FROM shared_expense_activities WHERE id=?", (activity_id,)
            ).fetchone()
        if row is None:
            raise ValueError("找不到这个活动")
        return json.loads(row["data_json"])

    def _save(self, activity: dict[str, object]) -> dict[str, object]:
        activity["updated_at"] = _now()
        with self._connection() as db:
            db.execute(
                """INSERT INTO shared_expense_activities
                   (id,name,currency,created_at,updated_at,data_json) VALUES(?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     name=excluded.name,currency=excluded.currency,
                     updated_at=excluded.updated_at,data_json=excluded.data_json""",
                (
                    activity["id"], activity["name"], activity["currency"],
                    activity["created_at"], activity["updated_at"],
                    json.dumps(activity, ensure_ascii=False, separators=(",", ":")),
                ),
            )
        return self.get_activity(str(activity["id"]))  # type: ignore[return-value]

    def get_activity(self, activity_id: str) -> dict[str, object] | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT data_json FROM shared_expense_activities WHERE id=?", (activity_id,)
            ).fetchone()
        if row is None:
            return None
        activity = json.loads(row["data_json"])
        activity.update(calculate_activity(activity))
        return activity

    def list_activities(self) -> list[dict[str, object]]:
        with self._connection() as db:
            rows = db.execute(
                "SELECT data_json FROM shared_expense_activities ORDER BY updated_at DESC,id"
            ).fetchall()
        activities = []
        for row in rows:
            activity = json.loads(row["data_json"])
            activity.update(calculate_activity(activity))
            activities.append(activity)
        return activities

    def create_activity(
        self, name: str, member_names: Sequence[str], currency: str = "CNY"
    ) -> dict[str, object]:
        name = _clean_name(name, "活动名称")
        currency = _clean_name(currency, "币种").upper()
        names = [_clean_name(value, "成员姓名") for value in member_names]
        if len(names) < 2:
            raise ValueError("活动至少需要两位成员")
        if len(set(names)) != len(names):
            raise ValueError("成员姓名不能重复")
        now = _now()
        activity: dict[str, object] = {
            "id": _new_id(),
            "name": name,
            "currency": currency,
            "members": [{"id": _new_id(), "name": member_name} for member_name in names],
            "expenses": [],
            "settled_transfers": [],
            "created_at": now,
            "updated_at": now,
        }
        return self._save(activity)

    def add_member(self, activity_id: str, name: str) -> dict[str, object]:
        activity = self._read(activity_id)
        name = _clean_name(name, "成员姓名")
        members = activity["members"]
        assert isinstance(members, list)
        if any(member["name"] == name for member in members):
            raise ValueError("这个成员已经在活动中")
        members.append({"id": _new_id(), "name": name})
        return self._save(activity)

    def remove_member(self, activity_id: str, member_id: str) -> dict[str, object]:
        activity = self._read(activity_id)
        members = activity["members"]
        assert isinstance(members, list)
        if len(members) <= 2:
            raise ValueError("活动至少保留两位成员")
        if any(
            expense["payer_id"] == member_id or member_id in expense["shares"]
            for expense in activity["expenses"]
        ):
            raise ValueError("该成员已有垫付或分摊记录，不能移除")
        if any(
            settlement["from_member_id"] == member_id or settlement["to_member_id"] == member_id
            for settlement in activity["settled_transfers"]
        ):
            raise ValueError("该成员已有结清记录，不能移除")
        filtered = [member for member in members if member["id"] != member_id]
        if len(filtered) == len(members):
            raise ValueError("活动成员不存在")
        activity["members"] = filtered
        return self._save(activity)

    def add_expense(
        self,
        activity_id: str,
        title: str,
        payer_id: str,
        amount_cents: int,
        participants: Sequence[str] | None = None,
        shares: Mapping[str, object] | None = None,
    ) -> dict[str, object]:
        activity = self._read(activity_id)
        return self._put_expense(activity, None, title, payer_id, amount_cents, participants, shares)

    def update_expense(
        self,
        activity_id: str,
        expense_id: str,
        title: str,
        payer_id: str,
        amount_cents: int,
        participants: Sequence[str] | None = None,
        shares: Mapping[str, object] | None = None,
    ) -> dict[str, object]:
        activity = self._read(activity_id)
        return self._put_expense(activity, expense_id, title, payer_id, amount_cents, participants, shares)

    def _put_expense(
        self,
        activity: dict[str, object],
        expense_id: str | None,
        title: str,
        payer_id: str,
        amount_cents: int,
        participants: Sequence[str] | None,
        shares: Mapping[str, object] | None,
    ) -> dict[str, object]:
        title = _clean_name(title, "开销名称")
        amount_cents = _cents(amount_cents, "垫付金额")
        if amount_cents <= 0:
            raise ValueError("垫付金额必须大于零")
        members = activity["members"]
        assert isinstance(members, list)
        if payer_id not in {member["id"] for member in members}:
            raise ValueError("垫付人不属于当前活动")
        mode, normalized_shares = _normalize_shares(amount_cents, members, participants, shares)
        expense = {
            "id": expense_id or _new_id(),
            "title": title,
            "payer_id": payer_id,
            "amount_cents": amount_cents,
            "split_mode": mode,
            "shares": normalized_shares,
        }
        expenses = activity["expenses"]
        assert isinstance(expenses, list)
        if expense_id is None:
            expenses.append(expense)
        else:
            for index, current in enumerate(expenses):
                if current["id"] == expense_id:
                    expenses[index] = expense
                    break
            else:
                raise ValueError("找不到这笔开销")
        # 结清状态对应当前这版活动账单；任何开销变动都需要重新确认转账。
        activity["settled_transfers"] = []
        return self._save(activity)

    def delete_expense(self, activity_id: str, expense_id: str) -> dict[str, object]:
        activity = self._read(activity_id)
        expenses = activity["expenses"]
        assert isinstance(expenses, list)
        remaining = [expense for expense in expenses if expense["id"] != expense_id]
        if len(remaining) == len(expenses):
            raise ValueError("找不到这笔开销")
        activity["expenses"] = remaining
        activity["settled_transfers"] = []
        return self._save(activity)

    def mark_transfer_settled(self, activity_id: str, transfer_id: str) -> dict[str, object]:
        activity = self._read(activity_id)
        calculation = calculate_activity(activity)
        transfer = next((item for item in calculation["transfers"] if item["id"] == transfer_id), None)
        if transfer is None:
            raise ValueError("这笔转账已结清或结算建议已更新")
        activity["settled_transfers"].append(
            {
                "id": _new_id(),
                "from_member_id": transfer["from_member_id"],
                "to_member_id": transfer["to_member_id"],
                "amount_cents": transfer["amount_cents"],
                "settled_at": _now(),
            }
        )
        return self._save(activity)

    def share_text(self, activity_id: str) -> str:
        activity = self.get_activity(activity_id)
        if activity is None:
            raise ValueError("找不到这个活动")
        lines = [f"{activity['name']} · 结算单"]
        lines.append("成员净额：")
        for balance in activity["balances"]:
            net = int(balance["net_cents"])
            direction = "应收" if net > 0 else "应付" if net < 0 else "已平"
            lines.append(
                f"- {balance['member_name']}：已付 {_format_money(balance['paid_cents'], activity['currency'])}，"
                f"应付 {_format_money(balance['owed_cents'], activity['currency'])}，"
                f"{direction} {_format_money(abs(net), activity['currency'])}"
            )
        if activity["settled_transfers"]:
            member_names = {member["id"]: member["name"] for member in activity["members"]}
            lines.append("已结清转账：")
            for transfer in activity["settled_transfers"]:
                lines.append(
                    f"- {member_names[transfer['from_member_id']]} 转给 "
                    f"{member_names[transfer['to_member_id']]} "
                    f"{_format_money(transfer['amount_cents'], activity['currency'])}（已结清）"
                )
        if activity["transfers"]:
            lines.append("建议转账：")
            for transfer in activity["transfers"]:
                lines.append(
                    f"- {transfer['from_name']} 转给 {transfer['to_name']} "
                    f"{_format_money(transfer['amount_cents'], activity['currency'])}"
                )
        else:
            lines.append("全部结清")
        return "\n".join(lines)


def _format_money(cents: object, currency: object = "CNY") -> str:
    value = int(cents)
    amount = f"{value // 100}.{value % 100:02d}"
    suffix = "元" if currency == "CNY" else f"{currency}"
    return f"{amount} {suffix}"
