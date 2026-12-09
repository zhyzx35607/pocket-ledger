"""少量退款金额核心回归测试。"""

import unittest

from pocket_ledger.refund_links import calculate_summary, link_refund, search_candidates, unlink_refund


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


if __name__ == "__main__":
    unittest.main()
