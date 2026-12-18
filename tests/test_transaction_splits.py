"""交易拆分的金额与账本口径回归测试。"""

import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from pocket_ledger import database
from pocket_ledger.account_transfers import Ledger
from pocket_ledger.__main__ import main
from pocket_ledger.transaction_splits import service


class TransactionSplitsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "ledger.sqlite3"
        self.ledger = Ledger(self.db_path)
        self.account = self.ledger.create_account("日常账户", 20000)
        self.expense = self.ledger.add_transaction(
            "2026-12-12", "超市账单", 12000, "未分类", self.account["id"], "expense"
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_split_reclassifies_without_changing_transaction_or_balance(self):
        conn = database.connect(self.db_path)
        try:
            before = self.ledger.list_accounts()[0]["balance_cents"]
            rows = service.set_splits(conn, self.expense["id"], [
                {"category": "食品", "amount_cents": 7000, "note": "蔬果"},
                {"category": "日用品", "amount_cents": 3000, "note": "清洁用品"},
                {"category": "个护用品", "amount_cents": 2000, "note": "洗护用品"},
            ])
            self.assertEqual(sum(row["amount_cents"] for row in rows), 12000)
            self.assertEqual(service.monthly_total(conn, "2026-12"), 12000)
            self.assertEqual(service.category_totals(conn, "2026-12"), {
                "个护用品": 2000, "日用品": 3000, "食品": 7000,
            })
            self.assertEqual(sum(service.category_totals(conn, "2026-12").values()), 12000)
            self.assertEqual(self.ledger.transactions()[0]["amount_cents"], -12000)
            self.assertEqual(self.ledger.list_accounts()[0]["balance_cents"], before)
        finally:
            conn.close()

    def test_split_preserves_all_original_transaction_fields(self):
        expense = self.ledger.add_transaction(
            "2026-12-12", "有备注的采购", 12000, "未分类", self.account["id"],
            "expense", note="原始交易备注",
        )
        conn = database.connect(self.db_path)
        try:
            conn.execute(
                "UPDATE transactions SET source_name=? WHERE id=?",
                ("purchase.csv", expense["id"]),
            )
            conn.commit()
            before = dict(conn.execute(
                "SELECT * FROM transactions WHERE id=?", (expense["id"],)
            ).fetchone())

            service.set_splits(conn, expense["id"], [
                {"category": "食品", "amount_cents": 7000},
                {"category": "日用品", "amount_cents": 5000},
            ])

            after = dict(conn.execute(
                "SELECT * FROM transactions WHERE id=?", (expense["id"],)
            ).fetchone())
            self.assertEqual(after, before)
        finally:
            conn.close()

    def test_only_negative_expense_transactions_can_be_split(self):
        invalid_transactions = [
            self.ledger.add_transaction(
                "2026-12-15", f"异常负金额 {kind}", 12000, "未分类", kind=kind
            )
            for kind in ("income", "refund", "refund_pending")
        ]
        conn = database.connect(self.db_path)
        try:
            for transaction in invalid_transactions:
                conn.execute(
                    "UPDATE transactions SET amount_cents=-12000 WHERE id=?",
                    (transaction["id"],),
                )
                with self.subTest(kind=transaction["kind"]):
                    with self.assertRaisesRegex(ValueError, "只有支出交易可以拆分"):
                        service.set_splits(conn, transaction["id"], [
                            {"category": "食品", "amount_cents": 7000},
                            {"category": "日用品", "amount_cents": 5000},
                        ])
            conn.commit()
        finally:
            conn.close()

    def test_transfer_only_id_is_not_treated_as_transaction(self):
        destination = self.ledger.create_account("备用账户")
        self.ledger.create_transfer(
            self.account["id"], destination["id"], 100, "2026-12-10"
        )
        transfer = self.ledger.create_transfer(
            self.account["id"], destination["id"], 100, "2026-12-11"
        )
        self.assertNotEqual(transfer["id"], self.expense["id"])

        conn = database.connect(self.db_path)
        try:
            with self.assertRaisesRegex(ValueError, f"找不到交易：{transfer['id']}"):
                service.set_splits(conn, transfer["id"], [
                    {"category": "食品", "amount_cents": 50},
                    {"category": "日用品", "amount_cents": 50},
                ])
        finally:
            conn.close()

    def test_aggregates_and_export_ignore_malformed_negative_non_expenses(self):
        invalid_transactions = []
        for kind in ("income", "refund", "refund_pending"):
            invalid_transactions.append(self.ledger.add_transaction(
                "2026-12-16", f"异常负金额 {kind}", 12000, "错误分类", kind=kind
            ))

        conn = database.connect(self.db_path)
        try:
            with conn:
                for transaction in invalid_transactions:
                    conn.execute(
                        "UPDATE transactions SET amount_cents=-12000 WHERE id=?",
                        (transaction["id"],),
                    )
                    conn.executemany(
                        "INSERT INTO splits(transaction_id,category,amount_cents,note,position) "
                        "VALUES(?,?,?,?,?)",
                        [
                            (transaction["id"], "错误分类一", 7000, "", 0),
                            (transaction["id"], "错误分类二", 5000, "", 1),
                        ],
                    )

            self.assertEqual(service.monthly_total(conn, "2026-12"), 12000)
            self.assertEqual(service.category_totals(conn, "2026-12"), {"未分类": 12000})

            csv_path = Path(self.temp.name) / "splits.csv"
            self.assertEqual(service.export_splits(conn, csv_path, "2026-12"), 0)
            self.assertEqual(
                csv_path.read_text(encoding="utf-8-sig").splitlines(),
                ["transaction_id,date,merchant,source,category,amount,note"],
            )
        finally:
            conn.close()

    def test_cli_split_preserves_reimbursement_expense_and_income_link(self):
        reimbursement_income = self.ledger.add_transaction(
            "2026-12-14", "超市购物报销", 4000, "收入", self.account["id"], "income"
        )
        self.ledger.mark_reimbursable(self.expense["id"], "工作用品垫付")
        before = self.ledger.link_reimbursement(self.expense["id"], reimbursement_income["id"])
        transactions_before = self.ledger.transactions()
        balance_before = self.ledger.list_accounts()[0]["balance_cents"]

        output = StringIO()
        with redirect_stdout(output):
            result = main([
                "split-set", str(self.expense["id"]),
                "--item", "食品=70", "--item", "日用品=50",
                "--yes", "--db", str(self.db_path),
            ])

        self.assertEqual(result, 0)
        self.assertIn("拆分已保存", output.getvalue())
        after = self.ledger.list_reimbursements(self.expense["id"])[0]
        self.assertEqual(after["expense_id"], self.expense["id"])
        self.assertEqual(after["purpose"], before["purpose"])
        self.assertEqual(after["expense_amount_cents"], 12000)
        self.assertEqual(after["linked_amount_cents"], 4000)
        self.assertEqual(after["remaining_amount_cents"], 8000)
        self.assertEqual(after["income_transactions"], before["income_transactions"])
        self.assertEqual(self.ledger.transactions(), transactions_before)
        self.assertEqual(self.ledger.list_accounts()[0]["balance_cents"], balance_before)

    def test_split_amount_must_equal_original_and_failed_edit_keeps_saved_rows(self):
        conn = database.connect(self.db_path)
        try:
            service.set_splits(conn, self.expense["id"], [
                {"category": "食品", "amount_cents": 7000},
                {"category": "日用品", "amount_cents": 5000},
            ])
            with self.assertRaisesRegex(ValueError, "拆分金额之和"):
                service.set_splits(conn, self.expense["id"], [
                    {"category": "食品", "amount_cents": 7000},
                    {"category": "日用品", "amount_cents": 4000},
                ])
            self.assertEqual(sum(row["amount_cents"] for row in service.get_splits(conn, self.expense["id"])), 12000)
        finally:
            conn.close()

    def test_split_set_without_items_prompts_and_saves_interactively(self):
        output = StringIO()
        with patch("sys.stdin.isatty", return_value=True), patch(
            "builtins.input", side_effect=["食品=70:蔬菜", "日用品=50", "", "确认"]
        ):
            with redirect_stdout(output):
                result = main(["split-set", str(self.expense["id"]), "--db", str(self.db_path)])

        self.assertEqual(result, 0)
        self.assertIn("超市账单", output.getvalue())
        self.assertIn("拆分已保存", output.getvalue())
        conn = database.connect(self.db_path)
        try:
            self.assertEqual(
                [(row["category"], row["amount_cents"], row["note"])
                 for row in service.get_splits(conn, self.expense["id"])],
                [("食品", 7000, "蔬菜"), ("日用品", 5000, "")],
            )
        finally:
            conn.close()

    def test_interactive_split_validation_error_preserves_existing_splits(self):
        conn = database.connect(self.db_path)
        try:
            service.set_splits(conn, self.expense["id"], [
                {"category": "食品", "amount_cents": 7000},
                {"category": "日用品", "amount_cents": 5000},
            ])
        finally:
            conn.close()

        output = StringIO()
        errors = StringIO()
        with patch("sys.stdin.isatty", return_value=True), patch(
            "builtins.input", side_effect=["食品=70", "日用品=40", ""]
        ):
            with redirect_stdout(output), redirect_stderr(errors):
                result = main(["split-set", str(self.expense["id"]), "--db", str(self.db_path)])

        self.assertEqual(result, 2)
        self.assertIn("差额（合计－原支出）：-¥10.00", output.getvalue())
        self.assertNotIn("确认保存这份拆分", output.getvalue())
        self.assertIn(
            "错误：拆分金额合计与原支出金额不符，差额（合计－原支出）：-¥10.00；未写入账本",
            errors.getvalue(),
        )
        conn = database.connect(self.db_path)
        try:
            self.assertEqual(
                [(row["category"], row["amount_cents"]) for row in service.get_splits(conn, self.expense["id"])],
                [("食品", 7000), ("日用品", 5000)],
            )
        finally:
            conn.close()

    def test_zero_split_amount_is_rejected_before_preview(self):
        output = StringIO()
        errors = StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            result = main([
                "split-set", str(self.expense["id"]),
                "--item", "食品=0", "--item", "日用品=120",
                "--yes", "--db", str(self.db_path),
            ])

        self.assertEqual(result, 2)
        self.assertNotIn("拆分预览", output.getvalue())
        self.assertIn("错误：每项拆分金额必须大于 0 元", errors.getvalue())
        conn = database.connect(self.db_path)
        try:
            self.assertEqual(service.get_splits(conn, self.expense["id"]), [])
        finally:
            conn.close()

    def test_single_split_item_is_rejected_before_preview(self):
        output = StringIO()
        errors = StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            result = main([
                "split-set", str(self.expense["id"]),
                "--item", "食品=120", "--yes", "--db", str(self.db_path),
            ])

        self.assertEqual(result, 2)
        self.assertNotIn("拆分预览", output.getvalue())
        self.assertIn("错误：拆分至少需要两个分类", errors.getvalue())
        conn = database.connect(self.db_path)
        try:
            self.assertEqual(service.get_splits(conn, self.expense["id"]), [])
        finally:
            conn.close()

    def test_noninteractive_split_without_items_returns_error(self):
        output = StringIO()
        errors = StringIO()
        with patch("sys.stdin.isatty", return_value=False), patch(
            "builtins.input", side_effect=AssertionError("非交互模式不应要求输入")
        ), redirect_stdout(output), redirect_stderr(errors):
            result = main(["split-set", str(self.expense["id"]), "--db", str(self.db_path)])

        self.assertEqual(result, 2)
        self.assertIn("错误：非交互模式须使用 --item 提供拆分明细", errors.getvalue())
        self.assertNotIn("拆分预览", output.getvalue())

    def test_noninteractive_split_without_yes_only_previews(self):
        output = StringIO()
        with patch("sys.stdin.isatty", return_value=False), patch(
            "builtins.input", side_effect=AssertionError("只读预览不应要求输入")
        ), redirect_stdout(output):
            result = main([
                "split-set", str(self.expense["id"]),
                "--item", "食品=70", "--item", "日用品=50",
                "--db", str(self.db_path),
            ])

        self.assertEqual(result, 0)
        self.assertIn("拆分预览", output.getvalue())
        self.assertIn("非交互预览未指定 --yes，账本未修改", output.getvalue())
        conn = database.connect(self.db_path)
        try:
            self.assertEqual(service.get_splits(conn, self.expense["id"]), [])
        finally:
            conn.close()

    def test_split_set_yes_rejects_mismatch_before_confirmation_and_preserves_saved_rows(self):
        conn = database.connect(self.db_path)
        try:
            service.set_splits(conn, self.expense["id"], [
                {"category": "食品", "amount_cents": 7000},
                {"category": "日用品", "amount_cents": 5000},
            ])
        finally:
            conn.close()

        output = StringIO()
        errors = StringIO()
        with patch("builtins.input", side_effect=AssertionError("金额不符时不应要求确认")):
            with redirect_stdout(output), redirect_stderr(errors):
                result = main([
                    "split-set", str(self.expense["id"]),
                    "--item", "食品=70", "--item", "日用品=40",
                    "--yes", "--db", str(self.db_path),
                ])

        self.assertEqual(result, 2)
        self.assertIn("合计：¥110.00 / 原支出：¥120.00", output.getvalue())
        self.assertIn("差额（合计－原支出）：-¥10.00", output.getvalue())
        self.assertIn(
            "错误：拆分金额合计与原支出金额不符，差额（合计－原支出）：-¥10.00；未写入账本",
            errors.getvalue(),
        )
        self.assertNotIn("确认保存这份拆分", output.getvalue())
        conn = database.connect(self.db_path)
        try:
            self.assertEqual(
                [(row["category"], row["amount_cents"]) for row in service.get_splits(conn, self.expense["id"])],
                [("食品", 7000), ("日用品", 5000)],
            )
        finally:
            conn.close()

    def test_interactive_prompt_shows_reenterable_amounts_without_grouping(self):
        large_expense = self.ledger.add_transaction(
            "2026-12-13", "大型采购", 1_200_000, "未分类", self.account["id"], "expense"
        )
        conn = database.connect(self.db_path)
        try:
            service.set_splits(conn, large_expense["id"], [
                {"category": "食品", "amount_cents": 1_000_000, "note": "家电"},
                {"category": "日用品", "amount_cents": 200_000},
            ])
        finally:
            conn.close()

        output = StringIO()
        with patch("sys.stdin.isatty", return_value=True), patch(
            "builtins.input", side_effect=["食品=10000:家电", "日用品=2000", "", "确认"]
        ):
            with redirect_stdout(output):
                result = main(["split-set", str(large_expense["id"]), "--db", str(self.db_path)])

        self.assertEqual(result, 0)
        self.assertIn("食品=10000.00:家电", output.getvalue())
        self.assertNotIn("食品=10,000.00", output.getvalue())

    def test_split_set_with_items_cancels_after_preview_without_changing_existing_splits(self):
        conn = database.connect(self.db_path)
        try:
            service.set_splits(conn, self.expense["id"], [
                {"category": "食品", "amount_cents": 7000},
                {"category": "日用品", "amount_cents": 5000},
            ])
        finally:
            conn.close()

        output = StringIO()
        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input", side_effect=["取消"]):
            with redirect_stdout(output):
                result = main([
                    "split-set", str(self.expense["id"]),
                    "--item", "食品=60", "--item", "日用品=60",
                    "--db", str(self.db_path),
                ])

        self.assertEqual(result, 0)
        self.assertIn("拆分预览", output.getvalue())
        self.assertIn("已取消拆分，账本未修改", output.getvalue())
        conn = database.connect(self.db_path)
        try:
            self.assertEqual(
                [(row["category"], row["amount_cents"]) for row in service.get_splits(conn, self.expense["id"])],
                [("食品", 7000), ("日用品", 5000)],
            )
        finally:
            conn.close()

    def test_split_set_with_yes_shows_full_preview_without_prompting(self):
        output = StringIO()
        with patch("builtins.input", side_effect=AssertionError("--yes must not prompt")):
            with redirect_stdout(output):
                result = main([
                    "split-set", str(self.expense["id"]),
                    "--item", "食品=70:蔬菜", "--item", "日用品=50",
                    "--yes", "--db", str(self.db_path),
                ])

        self.assertEqual(result, 0)
        self.assertIn(f"交易编号：{self.expense['id']}", output.getvalue())
        self.assertIn("日期：2026-12-12", output.getvalue())
        self.assertIn("商户：超市账单", output.getvalue())
        self.assertIn("原分类：未分类", output.getvalue())
        self.assertIn("原金额：¥120.00", output.getvalue())
        self.assertIn("食品  ¥70.00（蔬菜）", output.getvalue())
        self.assertIn("日用品  ¥50.00", output.getvalue())
        self.assertIn("拆分已保存", output.getvalue())

    def test_split_set_yes_without_items_returns_error(self):
        errors = StringIO()
        with redirect_stderr(errors):
            result = main(["split-set", str(self.expense["id"]), "--yes", "--db", str(self.db_path)])

        self.assertEqual(result, 2)
        self.assertIn("至少提供两个 --item", errors.getvalue())

    def test_linked_refund_is_apportioned_once_without_changing_cashflow_month(self):
        conn = database.connect(self.db_path)
        try:
            service.set_splits(conn, self.expense["id"], [
                {"category": "食品", "amount_cents": 7000},
                {"category": "日用品", "amount_cents": 3000},
                {"category": "个护用品", "amount_cents": 2000},
            ])
        finally:
            conn.close()

        refund = self.ledger.add_transaction(
            "2027-01-03", "超市部分退款", 3000, "退款", kind="refund"
        )
        self.ledger.link_refund(refund["id"], self.expense["id"])

        december = self.ledger.summary("2026-12")
        categories = {row["category"]: row for row in december["categories"]}
        self.assertEqual(december["cashflow"]["expense_cents"], 12000)
        self.assertEqual(december["cashflow"]["refund_cents"], 0)
        self.assertEqual(sum(row["expenses"] for row in december["categories"]), 120)
        self.assertEqual(sum(row["refund_cents"] for row in december["categories"]), 3000)
        self.assertEqual(sum(row["net_expense_cents"] for row in december["categories"]), 9000)
        self.assertEqual({name: row["refund_cents"] for name, row in categories.items()}, {
            "食品": 1750, "日用品": 750, "个护用品": 500,
        })

        january = self.ledger.summary("2027-01")
        self.assertEqual(january["cashflow"]["expense_cents"], 0)
        self.assertEqual(january["cashflow"]["refund_cents"], 3000)
        self.assertEqual(january["net"], 30)
        self.assertEqual(sum(row["refund_cents"] for row in january["categories"]), 0)


if __name__ == "__main__":
    unittest.main()
