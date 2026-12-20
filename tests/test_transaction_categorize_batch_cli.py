"""未分类交易批量归类 CLI 测试。"""

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pocket_ledger.store import Ledger


ROOT = Path(__file__).resolve().parents[1]


class TransactionCategorizeBatchCliTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.temp.name) / "账本.sqlite3")
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"
        self.ledger = Ledger(self.db)
        self.ledger.add_transaction("2026-12-02", "分类样本", -100, "日用")
        self.ledger.add_transaction("2026-12-03", "青禾超市", -1000, "未分类")
        self.ledger.add_transaction("2026-12-04", "青禾超市", -250, "未分类", currency="USD")
        self.ledger.add_transaction("2026-11-30", "青禾超市", -300, "未分类")

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "pocket_ledger", *args, "--db", self.db],
            cwd=ROOT,
            env=self.env,
            text=True,
            capture_output=True,
        )

    def preview(self, *args):
        result = self.run_cli("transaction", "categorize-batch", "--keyword", "青禾超市", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        token = re.search(r"预览令牌：([0-9a-f]+)", result.stdout)
        self.assertIsNotNone(token, result.stdout)
        return result.stdout, token.group(1)

    def test_preview_is_read_only_and_totals_are_grouped_by_currency(self):
        before = self.ledger.transactions()
        output, _ = self.preview("--from-date", "2026-12-01", "--to-date", "2026-12-31")

        self.assertIn("匹配交易：2 笔", output)
        self.assertIn("合计（CNY）：CNY -10.00", output)
        self.assertIn("合计（USD）：USD -2.50", output)
        self.assertNotIn("2026-11-30", output)
        self.assertEqual(self.ledger.transactions(), before)

    def test_preview_with_category_still_only_reads_matching_uncategorized_transactions(self):
        self.ledger.add_transaction("2026-12-05", "其他商店", -500, "未分类")
        self.ledger.add_transaction("2026-12-06", "青禾超市 已分类", -200, "日用")
        before = self.ledger.transactions()

        output, _ = self.preview("--category", "日用")

        self.assertIn("匹配交易：3 笔", output)
        self.assertNotIn("其他商店", output)
        self.assertNotIn("青禾超市 已分类", output)
        self.assertEqual(self.ledger.transactions(), before)

    def test_preview_supports_inclusive_one_sided_date_ranges(self):
        cases = (
            ("--from-date", "2026-12-04", ["2026-12-04"]),
            ("--to-date", "2026-12-03", ["2026-12-03", "2026-11-30"]),
        )
        for option, boundary, expected_dates in cases:
            with self.subTest(option=option):
                output, _ = self.preview(option, boundary)

                self.assertIn(f"匹配交易：{len(expected_dates)} 笔", output)
                for transaction_date in ("2026-11-30", "2026-12-03", "2026-12-04"):
                    if transaction_date in expected_dates:
                        self.assertIn(f"｜{transaction_date}｜", output)
                    else:
                        self.assertNotIn(f"｜{transaction_date}｜", output)

    def test_invalid_keyword_or_dates_are_rejected_without_changes(self):
        before = self.ledger.transactions()
        cases = (
            (("--keyword", "  "), "关键词不能为空"),
            (("--keyword", "青禾超市", "--from-date", "2026-02-30"), "日期须采用有效的 YYYY-MM-DD 日期"),
            (("--keyword", "青禾超市", "--to-date", "2026/12/01"), "日期须采用有效的 YYYY-MM-DD 日期"),
            (("--keyword", "青禾超市", "--from-date", "2026-12-04", "--to-date", "2026-12-03"), "开始日期不能晚于结束日期"),
        )
        for arguments, message in cases:
            with self.subTest(arguments=arguments):
                result = self.run_cli("transaction", "categorize-batch", *arguments)

                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)
        self.assertEqual(self.ledger.transactions(), before)

    def test_explicit_confirmation_updates_only_current_matching_preview(self):
        _, token = self.preview("--from-date", "2026-12-01", "--to-date", "2026-12-31")
        result = self.run_cli(
            "transaction", "categorize-batch", "--keyword", "青禾超市",
            "--from-date", "2026-12-01", "--to-date", "2026-12-31",
            "--confirm", "--category", "日用", "--preview-token", token,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("已将 2 笔未分类交易归入“日用”", result.stdout)
        categories = {item["date"]: item["category"] for item in self.ledger.transactions()}
        self.assertEqual(categories, {
            "2026-12-02": "日用",
            "2026-12-03": "日用",
            "2026-12-04": "日用",
            "2026-11-30": "未分类",
        })

    def test_expired_preview_token_is_rejected_without_changes(self):
        _, token = self.preview("--from-date", "2026-12-01", "--to-date", "2026-12-31")
        self.ledger.add_transaction("2026-12-05", "青禾超市 新增", -200, "未分类")
        result = self.run_cli(
            "transaction", "categorize-batch", "--keyword", "青禾超市",
            "--from-date", "2026-12-01", "--to-date", "2026-12-31",
            "--confirm", "--category", "日用", "--preview-token", token,
        )

        self.assertEqual(result.returncode, 2)
        self.assertIn("预览已失效", result.stderr)
        self.assertTrue(all(
            item["category"] == "未分类"
            for item in self.ledger.transactions(month="2026-12")
            if item["description"].startswith("青禾超市")
        ))

    def test_confirmation_requires_category_and_preview_token(self):
        missing_category = self.run_cli(
            "transaction", "categorize-batch", "--keyword", "青禾超市", "--confirm",
            "--preview-token", "token",
        )
        missing_token = self.run_cli(
            "transaction", "categorize-batch", "--keyword", "青禾超市", "--confirm",
            "--category", "日用",
        )

        self.assertEqual(missing_category.returncode, 2)
        self.assertIn("必须指定 --category", missing_category.stderr)
        self.assertEqual(missing_token.returncode, 2)
        self.assertIn("必须指定 --preview-token", missing_token.stderr)

    def test_preview_token_requires_explicit_confirmation(self):
        before = self.ledger.transactions()
        _, token = self.preview()
        for preview_token in (token, ""):
            with self.subTest(preview_token=preview_token):
                result = self.run_cli(
                    "transaction", "categorize-batch", "--keyword", "青禾超市",
                    "--category", "日用", "--preview-token", preview_token,
                )

                self.assertEqual(result.returncode, 2)
                self.assertIn("--preview-token 仅可与 --confirm 一起使用", result.stderr)
        self.assertEqual(self.ledger.transactions(), before)

    def test_transaction_add_forwards_currency(self):
        result = self.run_cli(
            "transaction", "add", "--date", "2026-12-06", "--description", "境外商店",
            "--amount", "-3.25", "--currency", "usd",
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("USD -3.25", result.stdout)
        self.assertNotIn("元", result.stdout)
        transactions = self.ledger.transactions(month="2026-12")
        added = next(item for item in transactions if item["description"] == "境外商店")
        self.assertEqual(added["currency"], "USD")


if __name__ == "__main__":
    unittest.main()
