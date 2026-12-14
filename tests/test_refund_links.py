"""少量退款金额核心回归测试。"""

import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from tempfile import TemporaryDirectory
from pathlib import Path

from pocket_ledger.__main__ import main as cli_main
from pocket_ledger.refund_links import calculate_summary, link_refund, search_candidates, unlink_refund
from pocket_ledger.store import Ledger, parse_money


class RefundLinksTests(unittest.TestCase):
    def setUp(self):
        self.transactions = [
            {"id": 1, "date": "2026-01-03", "description": "咖啡机", "category": "家电", "kind": "expense", "amount_cents": 120000},
            {"id": 2, "date": "2026-01-05", "description": "工资", "category": "收入", "kind": "income", "amount_cents": 500000},
            {"id": 3, "date": "2026-01-10", "description": "咖啡机退款一", "category": "退款", "kind": "refund", "amount_cents": 20000},
            {"id": 4, "date": "2026-02-02", "description": "咖啡机退款二", "category": "退款", "kind": "refund", "amount_cents": 30000},
        ]

    def test_two_partial_refunds_cap_and_unlink(self):
        links = link_refund(self.transactions, [], 3, 1)
        links = link_refund(self.transactions, links, 4, 1)
        self.assertEqual(self.transactions[0]["amount_cents"], 120000)
        with self.assertRaisesRegex(ValueError, "累计退款"):
            link_refund(self.transactions + [{"id": 5, "kind": "refund", "amount_cents": 80001}], links, 5, 1)
        self.assertEqual(len(unlink_refund(links, 3)), 1)

    def test_cross_month_cashflow_and_original_month_consumption(self):
        links = [{"refund_id": 3, "expense_id": 1}, {"refund_id": 4, "expense_id": 1}]
        january = calculate_summary(self.transactions, links, "2026-01")
        february = calculate_summary(self.transactions, links, "2026-02")
        self.assertEqual(january["cashflow"], {
            "income_cents": 500000, "refund_cents": 20000,
            "expense_cents": 120000, "net_cents": 400000,
        })
        self.assertEqual(january["consumption"]["net_expense_cents"], 70000)
        self.assertEqual(february["cashflow"]["refund_cents"], 30000)
        self.assertEqual(february["cashflow"]["income_cents"], 0)
        self.assertEqual(february["consumption"]["refund_cents"], 0)

    def test_candidates_show_actual_refunds_and_allow_relinking_current_refund(self):
        links = [
            {"refund_id": 3, "expense_id": 1},
            {"refund_id": 4, "expense_id": 1},
        ]

        candidate = search_candidates(self.transactions, links, 3)[0]

        self.assertEqual(candidate["linked_refund_cents"], 50000)
        self.assertEqual(candidate["remaining_cents"], 70000)
        self.assertTrue(candidate["can_link_refund"])

    def test_split_refund_uses_original_split_categories(self):
        self.transactions[0]["amount_cents"] = 1000
        self.transactions[2]["date"] = "2026-02-01"
        self.transactions[2]["amount_cents"] = 333
        links = [{"refund_id": 3, "expense_id": 1}]
        splits = [
            {"transaction_id": 1, "category": "食品", "amount_cents": 600},
            {"transaction_id": 1, "category": "家电", "amount_cents": 400},
        ]
        summary = calculate_summary(self.transactions, links, "2026-01", splits)
        categories = {item["category"]: item for item in summary["categories"]}
        self.assertEqual(categories["食品"]["refund_cents"], 200)
        self.assertEqual(categories["家电"]["refund_cents"], 133)
        self.assertEqual(summary["consumption"]["net_expense_cents"], 667)


class MainLedgerRefundTests(unittest.TestCase):
    def test_partial_received_and_pending_refunds_survive_restart_and_edit(self):
        with TemporaryDirectory() as directory:
            db_path = Path(directory) / "ledger.sqlite3"
            ledger = Ledger(db_path)
            expense = ledger.add_transaction(
                "2026-11-30", "跨月消费", -parse_money("300"), "家电"
            )
            first = ledger.register_refund(
                expense["id"], parse_money("80"), date="2026-12-02"
            )
            second = ledger.register_refund(
                expense["id"], parse_money("40"), date="2026-12-05"
            )
            pending = ledger.register_refund(
                expense["id"], parse_money("25"), date="2026-12-07", pending=True
            )
            with self.assertRaisesRegex(ValueError, "累计退款"):
                ledger.register_refund(
                    expense["id"], parse_money("156"), date="2026-12-08"
                )

            november = ledger.summary("2026-11")
            december = ledger.summary("2026-12")
            self.assertEqual(november["consumption"], {
                "gross_expense_cents": 30000, "refund_cents": 12000,
                "pending_refund_cents": 2500, "net_expense_cents": 18000,
            })
            self.assertEqual(december["cashflow"]["refund_cents"], 12000)
            self.assertEqual(december["consumption"]["gross_expense_cents"], 0)
            self.assertEqual(december["cashflow"]["net_cents"], 12000)

            reopened = Ledger(db_path)
            detail = reopened.refund_detail(expense["id"])
            self.assertEqual([item["id"] for item in detail["linked_refunds"]], [first["id"], second["id"]])
            self.assertEqual(detail["pending_refunds"][0]["id"], pending["id"])
            reopened.update_refund(second["id"], amount_cents=parse_money("50"))
            self.assertEqual(reopened.summary("2026-11")["consumption"]["net_expense_cents"], 17000)
            self.assertEqual(reopened.summary("2026-12")["cashflow"]["refund_cents"], 13000)


class RefundLinkCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "ledger.sqlite3"
        ledger = Ledger(self.db_path)
        self.first_expense = ledger.add_transaction(
            "2026-01-03", "第一笔消费", -10000, "家电"
        )
        self.second_expense = ledger.add_transaction(
            "2026-01-05", "第二笔消费", -5000, "家电"
        )
        self.imported_refund = ledger.add_transaction(
            "2026-01-10", "导入的退款", 4000, "退款", kind="refund"
        )
        self.excessive_refund = ledger.add_transaction(
            "2026-01-11", "超额退款", 7000, "退款", kind="refund"
        )

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *args):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            result = cli_main([*args, "--db", str(self.db_path)])
        return result, stdout.getvalue(), stderr.getvalue()

    def test_link_relink_unlink_historical_refund(self):
        refund_id = str(self.imported_refund["id"])
        first_expense_id = str(self.first_expense["id"])
        second_expense_id = str(self.second_expense["id"])

        result, output, _ = self.run_cli(
            "transaction", "refund-link", refund_id, first_expense_id
        )
        self.assertEqual(result, 0)
        self.assertIn(f"已关联退款 #{refund_id} 与原消费 #{first_expense_id}", output)
        self.assertEqual(
            Ledger(self.db_path).summary("2026-01")["consumption"]["net_expense_cents"],
            11000,
        )

        result, output, _ = self.run_cli(
            "transaction", "refund-link", refund_id, second_expense_id
        )
        self.assertEqual(result, 0)
        self.assertIn(f"原消费 #{second_expense_id}", output)
        self.assertEqual(
            Ledger(self.db_path).refund_detail(refund_id)["linked_expense"]["id"],
            int(second_expense_id),
        )

        result, output, _ = self.run_cli("transaction", "refund-unlink", refund_id)
        self.assertEqual(result, 0)
        self.assertIn(f"已解除退款 #{refund_id} 与原消费 #{second_expense_id} 的关联", output)
        self.assertIsNone(Ledger(self.db_path).refund_detail(refund_id)["linked_expense"])

    def test_link_rejects_over_refund_and_unlink_rejects_non_refund(self):
        result, _, error = self.run_cli(
            "transaction", "refund-link",
            str(self.excessive_refund["id"]), str(self.second_expense["id"]),
        )
        self.assertEqual(result, 2)
        self.assertIn("累计退款不能超过原支出金额", error)

        result, _, error = self.run_cli(
            "transaction", "refund-unlink", str(self.first_expense["id"])
        )
        self.assertEqual(result, 2)
        self.assertIn("只能解除退款记录的关联", error)


if __name__ == "__main__":
    unittest.main()
