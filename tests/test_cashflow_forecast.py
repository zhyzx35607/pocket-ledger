"""月度现金流预测的关键余额与只读行为。"""

import tempfile
import unittest
from pathlib import Path

from pocket_ledger.cashflow_forecast import month_forecast
from pocket_ledger.recurring_bills import Ledger
from pocket_ledger.store import Ledger as TransactionLedger


class CashflowForecastServiceTest(unittest.TestCase):
    def test_month_forecast_counts_actual_and_unpaid_bills_once(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Ledger(Path(directory) / "ledger.db")
            with ledger._connect() as db:
                db.execute(
                    "INSERT INTO accounts(name, opening_balance_cents) VALUES (?, ?)",
                    ("日常账户", 100_000),
                )
            ledger.add_transaction("2025-12-31", "月前收入", 50_000, "工资")
            prior_expense = ledger.add_transaction("2025-12-30", "月前消费", -10_000, "购物")
            ledger.add_transaction("2026-01-08", "临时收入", 4_000, "其他收入")
            month_expense = ledger.add_transaction("2026-01-02", "本月消费", -3_000, "购物")
            transactions = TransactionLedger(ledger.db_path)
            transactions.register_refund(prior_expense["id"], 5_000, date="2025-12-31", pending=True)
            transactions.register_refund(month_expense["id"], 2_500, date="2026-01-03", pending=True)

            planned_expense = ledger.create_bill("房租", 20_000, "monthly", "2026-01-10", category="住房")
            paid_bill = ledger.create_bill("水电费", 12_000, "monthly", "2026-01-05", category="水电")
            ledger.generate_payment(paid_bill["id"], amount_cents=9_500, transaction_date="2026-01-04")
            planned_income = ledger.create_bill(
                "工资", 8_000, "monthly", "2026-01-20", kind="income", category="工资"
            )
            skipped_bill = ledger.create_bill("停车费", 3_000, "monthly", "2026-01-15")
            ledger.skip_occurrence(skipped_bill["id"])
            paused_bill = ledger.create_bill("健身房", 4_500, "monthly", "2026-01-18")
            ledger.set_paused(paused_bill["id"])

            before = (ledger.list_transactions(), ledger.list_bills(), ledger.list_payments())
            forecast = month_forecast(ledger, "2026-01")
            after = (ledger.list_transactions(), ledger.list_bills(), ledger.list_payments())

            self.assertEqual(before, after)
            self.assertEqual(forecast["opening_balance_cents"], 140_000)
            self.assertEqual(forecast["closing_balance_cents"], 119_500)

            days = {row["date"]: row for row in forecast["days"]}
            self.assertEqual(days["2026-01-02"]["closing_balance_cents"], 137_000)
            self.assertEqual(days["2026-01-04"]["closing_balance_cents"], 127_500)
            self.assertEqual(days["2026-01-08"]["closing_balance_cents"], 131_500)
            self.assertEqual(days["2026-01-10"]["closing_balance_cents"], 111_500)
            self.assertEqual(days["2026-01-20"]["closing_balance_cents"], 119_500)

            planned = [event for event in forecast["events"] if event["source"] == "planned"]
            events = {event["date"]: event for event in planned}
            self.assertEqual(events["2026-01-10"]["bill_id"], planned_expense["id"])
            self.assertEqual(events["2026-01-10"]["amount_cents"], -20_000)
            self.assertEqual(events["2026-01-20"]["bill_id"], planned_income["id"])
            self.assertEqual(events["2026-01-20"]["amount_cents"], 8_000)
            self.assertEqual({event["bill_id"] for event in planned}, {planned_expense["id"], planned_income["id"]})
            paid_events = [
                event for event in forecast["events"]
                if event["source"] == "actual" and event["label"] == "水电费"
            ]
            self.assertEqual(len(paid_events), 1)
            self.assertEqual(paid_events[0]["date"], "2026-01-04")
            self.assertEqual(paid_events[0]["amount_cents"], -9_500)
            self.assertTrue(all(event["kind"] != "refund_pending" for event in forecast["events"]))
