"""少量退款金额核心回归测试。"""

import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch

from pocket_ledger import database
from pocket_ledger.__main__ import main as cli_main
from pocket_ledger.annual_tax_summary.service import build_annual_summary
from pocket_ledger.refund_links import calculate_summary, link_refund, search_candidates, unlink_refund
from pocket_ledger.spending_calendar.service import month_data
from pocket_ledger.store import Ledger, parse_money
from pocket_ledger.transaction_splits import service as split_service


class _InteractiveInput(StringIO):
    def isatty(self):
        return True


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
    def test_refund_detail_and_update_preserve_currency(self):
        with TemporaryDirectory() as directory:
            ledger = Ledger(Path(directory) / "ledger.sqlite3")
            expense = ledger.add_transaction(
                "2026-11-30", "外币消费", -30000, "家电", currency="USD"
            )
            refund = ledger.register_refund(
                expense["id"], 8000, date="2026-12-02"
            )

            detail = ledger.refund_detail(expense["id"])
            self.assertEqual(detail["transaction"]["currency"], "USD")
            self.assertEqual(detail["linked_refunds"][0]["currency"], "USD")

            updated = ledger.update_refund(refund["id"], amount_cents=7000)
            self.assertEqual(updated["currency"], "USD")
            self.assertEqual(
                ledger.refund_detail(refund["id"])["transaction"]["currency"],
                "USD",
            )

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

    def set_splits(self, expense_id, rows):
        conn = database.connect(self.db_path)
        try:
            split_service.set_splits(conn, expense_id, rows)
        finally:
            conn.close()

    def refund_allocations(self, refund_id):
        conn = database.connect(self.db_path)
        try:
            return [
                (row["category"], row["amount_cents"])
                for row in conn.execute(
                    "SELECT category, amount_cents FROM refund_allocations "
                    "WHERE refund_id = ? ORDER BY position",
                    (refund_id,),
                )
            ]
        finally:
            conn.close()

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

    def test_refund_cli_previews_then_requires_yes_in_noninteractive_mode(self):
        help_output = StringIO()
        with redirect_stdout(help_output), self.assertRaises(SystemExit):
            cli_main(["transaction", "refund", "--help"])
        self.assertIn("非交互模式须指定", help_output.getvalue())

        result, output, _ = self.run_cli(
            "transaction", "refund", str(self.first_expense["id"]),
            "--amount", "25.00", "--date", "2026-01-12",
        )

        self.assertEqual(result, 0)
        self.assertIn("退款登记预览", output)
        self.assertIn("增加 25.00 元", output)
        self.assertIn("按下列分配抵扣原消费月份（2026-01）的净支出", output)
        self.assertIn("请加 --yes 确认登记", output)
        self.assertEqual(Ledger(self.db_path).refund_detail(self.first_expense["id"])["linked_refunds"], [])

        with patch("pocket_ledger.cli.sys.stdin", StringIO("")), patch(
            "builtins.input", side_effect=AssertionError("--yes must not prompt")
        ):
            result, output, _ = self.run_cli(
                "transaction", "refund", str(self.first_expense["id"]),
                "--amount", "25.00", "--date", "2026-01-12", "--yes",
            )

        self.assertEqual(result, 0)
        self.assertIn("已登记已到账", output)
        self.assertEqual(len(Ledger(self.db_path).refund_detail(self.first_expense["id"])["linked_refunds"]), 1)

        result, output, error = self.run_cli(
            "transaction", "refund", str(self.second_expense["id"]),
            "--amount", "10.00", "--date", "2026-01-12", "--pending", "--yes",
        )
        self.assertEqual(result, 0, error)
        self.assertIn("待退款不改变原消费月份（2026-01）的净支出", output)

    def test_refund_cli_confirms_interactively(self):
        with patch("pocket_ledger.cli.sys.stdin", _InteractiveInput("确认\n")):
            result, output, _ = self.run_cli(
                "transaction", "refund", str(self.second_expense["id"]),
                "--amount", "10.00", "--date", "2026-01-12",
            )

        self.assertEqual(result, 0)
        self.assertIn("确认登记这笔退款", output)
        self.assertIn("已登记已到账", output)
        self.assertEqual(len(Ledger(self.db_path).refund_detail(self.second_expense["id"])["linked_refunds"]), 1)

    def test_detail_labels_each_received_refund_and_keeps_pending_separate(self):
        ledger = Ledger(self.db_path)
        expense_id = self.first_expense["id"]
        first = ledger.register_refund(expense_id, 2000, date="2026-02-01")
        second = ledger.register_refund(expense_id, 3000, date="2026-03-01")
        pending = ledger.register_refund(
            expense_id, 1000, date="2026-03-02", pending=True
        )

        for transaction_id in (expense_id, first["id"]):
            with self.subTest(transaction_id=transaction_id):
                result, output, error = self.run_cli(
                    "transaction", "detail", str(transaction_id)
                )
                self.assertEqual(result, 0, error)
                lines = output.splitlines()
                self.assertEqual(
                    [line for line in lines if line.startswith("已到账退款 #")],
                    [
                        f"已到账退款 #{first['id']}｜2026-02-01｜第一笔消费退款｜20.00 元",
                        f"已到账退款 #{second['id']}｜2026-03-01｜第一笔消费退款｜30.00 元",
                    ],
                )
                self.assertIn(
                    f"待退款 #{pending['id']}｜2026-03-02｜第一笔消费退款｜10.00 元",
                    lines,
                )
                self.assertIn(
                    "原金额 100.00 元｜已到账 50.00 元｜待退款 10.00 元｜"
                    "实际支出 50.00 元｜还可登记 40.00 元",
                    lines,
                )

    def test_split_refund_cli_requires_and_previews_category_allocations(self):
        self.set_splits(self.first_expense["id"], [
            {"category": "食品", "amount_cents": 6000},
            {"category": "家电", "amount_cents": 4000},
        ])

        result, _, error = self.run_cli(
            "transaction", "refund", str(self.first_expense["id"]),
            "--amount", "20.00", "--date", "2026-01-12", "--yes",
        )
        self.assertEqual(result, 2)
        self.assertIn("拆分消费退款须使用 --item", error)

        result, output, error = self.run_cli(
            "transaction", "refund", str(self.first_expense["id"]),
            "--amount", "20.00", "--date", "2026-01-12",
            "--item", "食品=12.00", "--item", "家电=8.00", "--yes",
        )
        self.assertEqual(result, 0, error)
        self.assertIn("食品  12.00 元", output)
        self.assertIn("家电  8.00 元", output)
        summary = Ledger(self.db_path).summary("2026-01")
        categories = {item["category"]: item for item in summary["categories"]}
        self.assertEqual(categories["食品"]["refund_cents"], 1200)
        self.assertEqual(categories["家电"]["refund_cents"], 800)
        refund = Ledger(self.db_path).refund_detail(self.first_expense["id"])["linked_refunds"][0]
        self.assertEqual(
            self.refund_allocations(refund["id"]),
            [("食品", 1200), ("家电", 800)],
        )

    def test_split_refund_cli_preserves_explicit_non_proportional_allocations(self):
        self.set_splits(self.first_expense["id"], [
            {"category": "食品", "amount_cents": 6000},
            {"category": "家电", "amount_cents": 4000},
        ])

        result, output, error = self.run_cli(
            "transaction", "refund", str(self.first_expense["id"]),
            "--amount", "20.00", "--date", "2026-01-12",
            "--item", "食品=5.00", "--item", "家电=15.00", "--yes",
        )

        self.assertEqual(result, 0, error)
        self.assertIn("食品  5.00 元", output)
        self.assertIn("家电  15.00 元", output)
        summary = Ledger(self.db_path).summary("2026-01")
        categories = {item["category"]: item for item in summary["categories"]}
        self.assertEqual(categories["食品"]["refund_cents"], 500)
        self.assertEqual(categories["家电"]["refund_cents"], 1500)
        refund = Ledger(self.db_path).refund_detail(self.first_expense["id"])["linked_refunds"][0]
        self.assertEqual(
            self.refund_allocations(refund["id"]),
            [("食品", 500), ("家电", 1500)],
        )

    def test_refund_allocations_follow_order_and_survive_restart_in_all_summaries(self):
        self.set_splits(self.first_expense["id"], [
            {"category": "食品", "amount_cents": 6000},
            {"category": "家电", "amount_cents": 4000},
        ])
        ledger = Ledger(self.db_path)
        ledger.register_refund(self.first_expense["id"], 2000, date="2026-01-12")
        ledger.register_refund(
            self.first_expense["id"],
            2000,
            date="2026-01-13",
            allocations=[
                {"category": "食品", "amount_cents": 500},
                {"category": "家电", "amount_cents": 1500},
            ],
        )

        reopened = Ledger(self.db_path)
        expected_refunds = {"食品": 1700, "家电": 2300}
        monthly = {
            item["category"]: item["refund_cents"]
            for item in reopened.summary("2026-01")["categories"]
        }
        self.assertEqual(monthly, expected_refunds)

        annual = {
            item["category"]: item["refund_cents"]
            for item in build_annual_summary(reopened, 2026)["categories"]
        }
        self.assertEqual(annual, expected_refunds)

        calendar = month_data(reopened, "2026-01")
        first_day = next(item for item in calendar["days"] if item["date"] == "2026-01-03")
        self.assertEqual(first_day["refund_cents"], 4000)
        self.assertEqual(first_day["expense_cents"], 6000)

    def test_split_refund_rejects_category_allocation_over_original_split(self):
        self.set_splits(self.first_expense["id"], [
            {"category": "食品", "amount_cents": 6000},
            {"category": "家电", "amount_cents": 4000},
        ])

        result, _, error = self.run_cli(
            "transaction", "refund", str(self.first_expense["id"]),
            "--amount", "70.00", "--date", "2026-01-12",
            "--item", "食品=70.00", "--yes",
        )

        self.assertEqual(result, 2)
        self.assertIn("分类退款不能超过原消费该分类金额", error)
        detail = Ledger(self.db_path).refund_detail(self.first_expense["id"])
        self.assertEqual(detail["linked_refunds"], [])

    def test_edit_relink_and_unlink_do_not_reuse_stale_allocations(self):
        self.set_splits(self.first_expense["id"], [
            {"category": "食品", "amount_cents": 6000},
            {"category": "家电", "amount_cents": 4000},
        ])
        self.set_splits(self.second_expense["id"], [
            {"category": "宠物", "amount_cents": 3000},
            {"category": "娱乐", "amount_cents": 2000},
        ])
        ledger = Ledger(self.db_path)
        refund = ledger.register_refund(
            self.first_expense["id"], 2000, date="2026-01-12",
            allocations=[
                {"category": "食品", "amount_cents": 1500},
                {"category": "家电", "amount_cents": 500},
            ],
        )

        ledger.update_refund(refund["id"], amount_cents=1000)
        after_edit_allocations = self.refund_allocations(refund["id"])
        self.assertTrue(
            not after_edit_allocations
            or sum(amount for _, amount in after_edit_allocations) == 1000
        )
        categories = {
            item["category"]: item
            for item in ledger.summary("2026-01")["categories"]
        }
        self.assertEqual(categories["食品"]["refund_cents"] + categories["家电"]["refund_cents"], 1000)

        ledger.link_refund(refund["id"], self.second_expense["id"])
        categories = {
            item["category"]: item
            for item in ledger.summary("2026-01")["categories"]
        }
        self.assertEqual(categories["食品"]["refund_cents"], 0)
        self.assertEqual(categories["家电"]["refund_cents"], 0)
        self.assertEqual(categories["宠物"]["refund_cents"] + categories["娱乐"]["refund_cents"], 1000)
        self.assertNotIn("食品", {category for category, _ in self.refund_allocations(refund["id"])})
        self.assertNotIn("家电", {category for category, _ in self.refund_allocations(refund["id"])})

        ledger.unlink_refund(refund["id"])
        self.assertEqual(self.refund_allocations(refund["id"]), [])
        categories = {
            item["category"]: item
            for item in ledger.summary("2026-01")["categories"]
        }
        self.assertEqual(categories["宠物"]["refund_cents"] + categories["娱乐"]["refund_cents"], 0)

    def test_metadata_edits_preserve_explicit_refund_allocations(self):
        self.set_splits(self.first_expense["id"], [
            {"category": "食品", "amount_cents": 6000},
            {"category": "家电", "amount_cents": 4000},
        ])
        ledger = Ledger(self.db_path)
        refund = ledger.register_refund(
            self.first_expense["id"], 2000, date="2026-01-12",
            allocations=[
                {"category": "食品", "amount_cents": 500},
                {"category": "家电", "amount_cents": 1500},
            ],
        )

        ledger.update_refund(
            refund["id"],
            tx_date="2026-01-14",
            description="调整后的退款说明",
            pending=True,
        )

        self.assertEqual(
            self.refund_allocations(refund["id"]),
            [("食品", 500), ("家电", 1500)],
        )
        categories = {
            item["category"]: item
            for item in ledger.summary("2026-01")["categories"]
        }
        self.assertEqual(categories["食品"]["pending_refund_cents"], 500)
        self.assertEqual(categories["家电"]["pending_refund_cents"], 1500)

    def test_unsplit_refunds_persist_inferred_allocations(self):
        for amount_cents, pending in ((2000, False), (3000, False), (1000, True)):
            with self.subTest(amount_cents=amount_cents, pending=pending):
                refund = Ledger(self.db_path).register_refund(
                    self.first_expense["id"], amount_cents,
                    date="2026-02-01", pending=pending,
                )
                self.assertEqual(
                    self.refund_allocations(refund["id"]), [("家电", amount_cents)]
                )

    def test_unsplit_refund_rejects_category_allocations(self):
        result, _, error = self.run_cli(
            "transaction", "refund", str(self.first_expense["id"]),
            "--amount", "20.00", "--date", "2026-01-12",
            "--item", "食品=20.00", "--yes",
        )

        self.assertEqual(result, 2)
        self.assertIn("原消费未拆分", error)


if __name__ == "__main__":
    unittest.main()
