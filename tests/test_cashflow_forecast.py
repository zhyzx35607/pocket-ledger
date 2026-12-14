"""月度现金流预测的关键余额与只读行为。"""

from argparse import Namespace
from contextlib import redirect_stdout
from io import StringIO
import tempfile
import unittest
from pathlib import Path

from pocket_ledger.cashflow_forecast import forecast_months, month_forecast
from pocket_ledger.cli import run_recurring_command
from pocket_ledger.recurring_bills import Ledger
from pocket_ledger.store import Ledger as TransactionLedger


class CashflowForecastServiceTest(unittest.TestCase):
    def test_forecast_months_summarizes_flows_carries_balance_and_is_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Ledger(Path(directory) / "ledger.db")
            with ledger._connect() as db:
                db.execute(
                    "INSERT INTO accounts(name, opening_balance_cents) VALUES (?, ?)",
                    ("日常账户", 100_000),
                )
            ledger.add_transaction("2025-12-31", "月前消费", -10_000, "购物")
            ledger.add_transaction("2026-01-08", "首月收入", 20_000, "工资")
            ledger.add_transaction("2026-01-12", "首月消费", -5_000, "购物")
            ledger.add_transaction("2026-02-08", "次月收入", 3_000, "工资")
            ledger.add_transaction("2026-02-12", "次月消费", -4_000, "购物")
            ledger.create_bill("月租", 12_000, "monthly", "2026-01-10", category="住房")
            ledger.create_bill(
                "月薪", 8_000, "monthly", "2026-01-20", kind="income", category="工资"
            )

            before = (ledger.list_transactions(), ledger.list_bills(), ledger.list_payments())
            forecasts = forecast_months(ledger, "2026-01", 2)
            cli_output = StringIO()
            with redirect_stdout(cli_output):
                run_recurring_command(
                    Namespace(command="forecast", month="2026-01", months=2), ledger.db_path
                )
            after = (ledger.list_transactions(), ledger.list_bills(), ledger.list_payments())

            self.assertEqual(before, after)
            self.assertEqual(
                forecasts,
                [
                    {
                        "month": "2026-01",
                        "opening_balance_cents": 90_000,
                        "actual_inflows_cents": 20_000,
                        "actual_outflows_cents": 5_000,
                        "planned_inflows_cents": 8_000,
                        "planned_outflows_cents": 12_000,
                        "closing_balance_cents": 101_000,
                    },
                    {
                        "month": "2026-02",
                        "opening_balance_cents": 101_000,
                        "actual_inflows_cents": 3_000,
                        "actual_outflows_cents": 4_000,
                        "planned_inflows_cents": 8_000,
                        "planned_outflows_cents": 12_000,
                        "closing_balance_cents": 96_000,
                    },
                ],
            )

            output_lines = cli_output.getvalue().splitlines()
            self.assertIn(
                "2026-01 月｜期初余额 900.00 元｜已入账流入 200.00 元｜已入账流出 50.00 元｜"
                "预计流入 80.00 元｜预计流出 120.00 元｜期末预测余额 1,010.00 元",
                output_lines,
            )
            self.assertIn(
                "2026-02 月｜期初余额 1,010.00 元｜已入账流入 30.00 元｜已入账流出 40.00 元｜"
                "预计流入 80.00 元｜预计流出 120.00 元｜期末预测余额 960.00 元",
                output_lines,
            )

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
            cli_output = StringIO()
            with redirect_stdout(cli_output):
                run_recurring_command(Namespace(command="forecast", month="2026-01"), ledger.db_path)
            after = (ledger.list_transactions(), ledger.list_bills(), ledger.list_payments())

            self.assertEqual(before, after)
            self.assertEqual(forecast["opening_balance_cents"], 140_000)
            self.assertEqual(forecast["closing_balance_cents"], 119_500)

            inflows = sum(event["amount_cents"] for event in forecast["events"] if event["amount_cents"] > 0)
            outflows = -sum(event["amount_cents"] for event in forecast["events"] if event["amount_cents"] < 0)
            self.assertEqual(inflows, 12_000)
            self.assertEqual(outflows, 32_500)
            self.assertEqual(forecast["opening_balance_cents"] + inflows - outflows, forecast["closing_balance_cents"])

            days = {row["date"]: row for row in forecast["days"]}
            self.assertEqual(days["2026-01-01"]["opening_balance_cents"], 140_000)
            self.assertEqual(days["2026-01-02"]["opening_balance_cents"], 140_000)
            self.assertEqual(days["2026-01-02"]["closing_balance_cents"], 137_000)
            self.assertEqual(days["2026-01-04"]["opening_balance_cents"], 137_000)
            self.assertEqual(days["2026-01-04"]["closing_balance_cents"], 127_500)
            self.assertEqual(days["2026-01-08"]["opening_balance_cents"], 127_500)
            self.assertEqual(days["2026-01-08"]["closing_balance_cents"], 131_500)
            self.assertEqual(days["2026-01-10"]["closing_balance_cents"], 111_500)
            self.assertEqual(days["2026-01-20"]["opening_balance_cents"], 111_500)
            self.assertEqual(days["2026-01-20"]["closing_balance_cents"], 119_500)
            self.assertEqual(days["2026-01-31"]["closing_balance_cents"], 119_500)

            output = cli_output.getvalue()
            self.assertIn("2026-01 月度现金流预测｜月初余额 1,400.00 元｜预计月末余额 1,195.00 元", output)
            self.assertIn("计划收入｜工资｜80.00 元", output)
            self.assertIn("计划支出｜房租｜-200.00 元", output)
            self.assertIn("2026-01-01｜日初 1,400.00 元｜日末 1,400.00 元", output)
            self.assertIn("2026-01-31｜日初 1,195.00 元｜日末 1,195.00 元", output)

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
