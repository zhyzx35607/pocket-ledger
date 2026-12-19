"""真实网页入口的固定账单冒烟测试。"""

import datetime as dt
import csv
import http.client
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

from pocket_ledger.recurring_bills import Ledger as RecurringLedger
from pocket_ledger.store import Ledger as TransactionLedger


ROOT = Path(__file__).resolve().parents[1]


class FormParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.forms = []
        self.current_form = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "form":
            self.current_form = {
                "method": attributes.get("method", "get").upper(),
                "action": attributes.get("action", ""),
                "fields": {},
            }
            self.forms.append(self.current_form)
        elif tag == "input" and self.current_form is not None and attributes.get("name"):
            self.current_form["fields"][attributes["name"]] = attributes.get("value", "")

    def handle_endtag(self, tag):
        if tag == "form":
            self.current_form = None


class RecurringWebSmokeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.temp.name) / "账本.sqlite3")
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            self.port = listener.getsockname()[1]
        self.start_server()

    def start_server(self):
        self.server = subprocess.Popen(
            [
                sys.executable, "-m", "pocket_ledger", "serve", "--db", self.db,
                "--host", "127.0.0.1", "--port", str(self.port),
            ],
            cwd=ROOT,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if self.server.poll() is not None:
                self.fail(f"网页服务意外退出：{self.server.stderr.read()}")
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.2):
                    return
            except OSError:
                time.sleep(0.1)
        self.fail("网页服务未能在限定时间内启动")

    def tearDown(self):
        self.stop_server()
        self.temp.cleanup()

    def stop_server(self):
        if not getattr(self, "server", None):
            return
        if self.server.poll() is None:
            self.server.terminate()
            try:
                self.server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.server.kill()
                self.server.wait(timeout=5)
        if self.server.stderr:
            self.server.stderr.close()
        self.server = None

    def request(self, method, path, fields=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        body = urlencode(fields).encode("utf-8") if fields is not None else None
        headers = {"Content-Type": "application/x-www-form-urlencoded"} if body is not None else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        result = response.status, response.headers, response.read()
        connection.close()
        return result

    def post_json(self, path, payload):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        body = json.dumps(payload).encode("utf-8")
        connection.request("POST", path, body=body, headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        result = response.status, response.headers, response.read()
        connection.close()
        return result

    def get(self, path):
        return self.request("GET", path)

    def dashboard(self, month):
        status, _, body = self.get(f"/api/dashboard?month={month}")
        self.assertEqual(status, 200)
        return json.loads(body)

    def accounts(self):
        status, _, body = self.get("/api/accounts")
        self.assertEqual(status, 200)
        return json.loads(body)["accounts"]

    def test_monthly_transaction_csv_download(self):
        ledger = TransactionLedger(self.db)
        ledger.add_transaction("2026-04-30", "上月消费", -9900, "旧分类")
        ledger.add_transaction("2026-05-01", "工资", 350000, "收入")
        ledger.add_transaction("2026-05-02", "咖啡", -1234, "餐饮", note="早晨")
        ledger.add_transaction("2026-06-01", "下月消费", -4500, "新分类")

        status, headers, body = self.get("/export.csv?month=2026-05")

        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "text/csv")
        self.assertEqual(headers.get_content_charset(), "utf-8")
        self.assertEqual(headers["Content-Disposition"], 'attachment; filename="ledger-2026-05.csv"')
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertTrue(body.startswith(b"\xef\xbb\xbf"))
        rows = list(csv.reader(io.StringIO(body.decode("utf-8-sig"), newline="")))
        self.assertEqual(
            rows[0],
            ["交易编号", "日期", "摘要", "分类", "收支类型", "金额（元）", "账户", "备注"],
        )
        self.assertEqual([row[2] for row in rows[1:]], ["咖啡", "工资"])
        self.assertEqual(rows[1][7], "早晨")

        page_status, _, page = self.get("/")
        self.assertEqual(page_status, 200)
        page_text = page.decode("utf-8")
        self.assertIn('id="exportTransactions"', page_text)
        self.assertIn("/export.csv?month='+encodeURIComponent(month.value)", page_text)

        for path in ("/export.csv?month=2026-13", "/export.csv"):
            with self.subTest(path=path):
                error_status, error_headers, error_body = self.get(path)
                self.assertEqual(error_status, 400)
                self.assertEqual(error_headers.get_content_type(), "application/json")
                self.assertIn("error", json.loads(error_body))

    def selected_month(self, body):
        page = body.decode("utf-8")
        marker = '<input type="month" name="month" value="'
        return page.split(marker, 1)[1].split('"', 1)[0]

    def monthly_section(self, body, month):
        page = body.decode("utf-8")
        year, month_number = month.split("-")
        heading = f"<section><h2>{year}年{int(month_number)}月账单清单</h2>"
        section = page.split(heading, 1)[1]
        return section.split("</section>", 1)[0]

    def assert_month_redirect(self, status, headers, month):
        self.assertEqual(status, 303)
        location = urlparse(headers["Location"])
        self.assertEqual(location.path, "/bills")
        self.assertEqual(parse_qs(location.query).get("month"), [month])

    def html_form(self, body, action):
        parser = FormParser()
        parser.feed(body.decode("utf-8"))
        forms = [form for form in parser.forms if form["action"] == action]
        self.assertEqual(len(forms), 1, f"应有且只有一个表单：{action}")
        return forms[0]

    def test_create_preview_then_monthly_backfill_is_read_only_until_confirmation(self):
        month = "2025-02"
        bills_path = f"/bills?month={month}"
        create_preview_path = f"/bills/create/preview?month={month}"
        create_path = f"/bills/create?month={month}"
        backfill_preview_path = f"/bills/backfill/preview?month={month}"
        backfill_path = f"/bills/backfill/confirm?month={month}"
        ledger = RecurringLedger(self.db)
        status, _, body = self.post_json("/api/accounts", {
            "name": "固定支出账户", "opening_balance": "1000.00",
        })
        self.assertEqual(status, 201)
        account_id = json.loads(body)["account"]["id"]
        status, headers, _ = self.request("POST", f"/bills/transaction?month={month}", {
            "date": "2025-01-01", "description": "分类示例", "amount": "1.01",
            "kind": "expense", "category": "住房",
        })
        self.assert_month_redirect(status, headers, month)
        transactions_before = ledger.list_transactions()
        summary_before = self.dashboard(month)["summary"]
        accounts_before = self.accounts()

        status, _, page = self.get(bills_path)
        self.assertEqual(status, 200)
        self.assertEqual(self.html_form(page, create_preview_path)["method"], "POST")
        self.assertIn(b'id="create-category" name="category" list="ledger-categories"', page)
        self.assertIn('<option value="住房">'.encode(), page)
        fields = {
            "name": "月度房租", "kind": "expense", "category": "住房", "amount": "128.51",
            "cadence": "monthly", "next_due": "2025-02-28",
            "account_id": str(account_id), "source_transaction_id": "",
        }
        status, _, preview = self.request("POST", create_preview_path, fields)
        self.assertEqual(status, 200)
        preview_text = preview.decode("utf-8")
        self.assertIn("首笔交易预览（尚未入账）", preview_text)
        self.assertIn("2025-02-28 · 月度房租 · 支出 ¥128.51 · 住房", preview_text)
        self.assertIn("本计划首月预计总额（2025年2月，1 笔）：¥128.51", preview_text)
        self.assertIn("确认创建计划（不入账）", preview_text)
        self.assertIn("固定支出账户", preview_text)
        self.assertIn(f'<a href="{bills_path}">取消创建</a>', preview_text)
        create_form = self.html_form(preview, create_path)
        self.assertEqual(create_form["fields"], fields)
        self.assertEqual(ledger.list_bills(), [])
        self.assertEqual(ledger.list_transactions(), transactions_before)
        self.assertEqual(ledger.list_payments(), [])
        self.assertEqual(self.dashboard(month)["summary"], summary_before)
        self.assertEqual(self.accounts(), accounts_before)

        status, _, _ = self.get(bills_path)
        self.assertEqual(status, 200)
        self.assertEqual(ledger.list_bills(), [])
        status, _, preview = self.request("POST", create_preview_path, fields)
        self.assertEqual(status, 200)
        create_form = self.html_form(preview, create_path)
        status, headers, _ = self.request(
            create_form["method"], create_form["action"], create_form["fields"],
        )
        self.assert_month_redirect(status, headers, month)
        bill, = ledger.list_bills()
        self.assertEqual(
            (bill["amount_cents"], bill["category"], bill["account_id"], bill["next_due_date"]),
            (12851, "住房", account_id, "2025-02-28"),
        )
        self.assertEqual(ledger.list_transactions(), transactions_before)
        self.assertEqual(ledger.list_payments(), [])
        self.assertEqual(self.dashboard(month)["summary"], summary_before)
        self.assertEqual(self.accounts(), accounts_before)

        status, _, page = self.get(headers["Location"])
        self.assertEqual(status, 200)
        self.assertEqual(self.selected_month(page), month)
        backfill_preview_form = self.html_form(page, backfill_preview_path)
        bills_before = ledger.list_bills()
        status, _, preview = self.request(
            backfill_preview_form["method"], backfill_preview_form["action"],
            backfill_preview_form["fields"],
        )
        self.assertEqual(status, 200)
        preview_text = preview.decode("utf-8")
        for expected in ("2025-02-28", "月度房租", "住房", "−¥128.51", "待补记合计 ¥128.51"):
            self.assertIn(expected, preview_text)
        confirm_form = self.html_form(preview, backfill_path)
        self.assertEqual(confirm_form["fields"], {"month": month})
        self.assertEqual(ledger.list_bills(), bills_before)
        self.assertEqual(ledger.list_transactions(), transactions_before)
        self.assertEqual(ledger.list_payments(), [])
        self.assertEqual(self.dashboard(month)["summary"], summary_before)
        self.assertEqual(self.accounts(), accounts_before)

        status, headers, _ = self.request(
            confirm_form["method"], confirm_form["action"], confirm_form["fields"],
        )
        self.assert_month_redirect(status, headers, month)
        paid = self.dashboard(month)
        transaction, = paid["transactions"]
        self.assertEqual(
            (transaction["date"], transaction["description"], transaction["amount_cents"],
             transaction["category"], transaction["account_id"]),
            ("2025-02-28", "月度房租", -12851, "住房", account_id),
        )
        self.assertEqual(paid["summary"]["expenses"], 128.51)
        self.assertEqual(paid["recurring_bills"]["summary"]["actual_expense_cents"], 12851)
        self.assertEqual(self.accounts()[0]["current_balance_cents"], 87149)
        transactions_after = ledger.list_transactions()
        payments_after = ledger.list_payments()
        self.assertEqual(len(payments_after), 1)

        for attempt in range(2):
            with self.subTest(replayed_confirmation=attempt):
                status, headers, _ = self.request(
                    confirm_form["method"], confirm_form["action"], confirm_form["fields"],
                )
                self.assert_month_redirect(status, headers, month)
                self.assertEqual(
                    parse_qs(urlparse(headers["Location"]).query)["notice"], ["已补记 0 笔交易"],
                )
                self.assertEqual(ledger.list_transactions(), transactions_after)
                self.assertEqual(ledger.list_payments(), payments_after)
                self.assertEqual(self.accounts()[0]["current_balance_cents"], 87149)
        status, _, preview = self.get(backfill_preview_path)
        self.assertEqual(status, 200)
        self.assertIn("待补记合计 ¥0.00".encode(), preview)
        self.assertNotIn(b'action="/bills/backfill/confirm', preview)

    def test_create_preview_first_month_total_and_invalid_input_do_not_write(self):
        ledger = RecurringLedger(self.db)
        fields = {
            "name": "每周订阅", "kind": "expense", "category": "订阅", "amount": "0.29",
            "cadence": "weekly", "next_due": "2025-01-03", "account_id": "",
            "source_transaction_id": "",
        }
        status, _, preview = self.request("POST", "/bills/create/preview?month=2025-01", fields)
        self.assertEqual(status, 200)
        preview_text = preview.decode("utf-8")
        self.assertIn("2025-01-03 · 每周订阅 · 支出 ¥0.29 · 订阅", preview_text)
        self.assertIn("本计划首月预计总额（2025年1月，5 笔）：¥1.45", preview_text)
        invalid_fields = (
            {"amount": "0.001"}, {"amount": "NaN"}, {"amount": "0"},
            {"name": " "}, {"category": " "}, {"next_due": "2025-02-30"},
            {"cadence": "daily"}, {"account_id": "99999"},
        )
        for invalid in invalid_fields:
            with self.subTest(invalid=invalid):
                status, headers, _ = self.request(
                    "POST", "/bills/create/preview?month=2025-01", {**fields, **invalid},
                )
                self.assert_month_redirect(status, headers, "2025-01")
                notice = parse_qs(urlparse(headers["Location"]).query)["notice"][0]
                self.assertIn("操作失败", notice)
                self.assertEqual(ledger.list_bills(), [])
                self.assertEqual(ledger.list_transactions(), [])
                self.assertEqual(ledger.list_payments(), [])

    def test_create_edit_view_and_pay_updates_monthly_expense(self):
        today = dt.date.today()
        month = today.strftime("%Y-%m")
        due_date = today.isoformat()

        status, _, body = self.post_json("/api/accounts", {
            "name": "临时工资卡", "opening_balance": "1000.00",
        })
        self.assertEqual(status, 201)
        account_id = json.loads(body)["account"]["id"]
        self.assertEqual(self.accounts()[0]["current_balance_cents"], 100000)

        status, _, home = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("固定账单与未来安排".encode(), home)
        status, _, bills_page = self.get("/bills")
        self.assertEqual(status, 200)
        self.assertIn("固定账单管理".encode(), bills_page)
        self.assertEqual(self.selected_month(bills_page), month)

        status, _, bills_page = self.get(f"/bills?month={month}")
        self.assertEqual(status, 200)
        self.assertEqual(self.selected_month(bills_page), month)
        self.assertIn(f"{today.year}年{today.month}月账单清单".encode(), bills_page)

        before = self.dashboard(month)
        self.assertEqual(before["summary"]["expenses"], 0)
        self.assertEqual(before["recurring_bills"]["summary"]["actual_expense_cents"], 0)

        status, headers, _ = self.request("POST", f"/bills/create?month={month}", {
            "name": "本月房租",
            "kind": "expense",
            "category": "住房",
            "amount": "128.50",
            "cadence": "monthly",
            "next_due": due_date,
            "account_id": str(account_id),
            "source_transaction_id": "",
        })
        self.assert_month_redirect(status, headers, month)

        status, _, bills_page = self.get(f"/bills?month={month}")
        self.assertEqual(status, 200)
        self.assertEqual(self.selected_month(bills_page), month)
        monthly_section = self.monthly_section(bills_page, month)
        self.assertIn("本月房租", monthly_section)
        self.assertIn(due_date, monthly_section)
        self.assertIn("即将到期", monthly_section)

        created = self.dashboard(month)
        scheduled = next(
            item for item in created["recurring_bills"]["month_occurrences"]
            if item["name"] == "本月房租" and item["due_date"] == due_date
        )
        self.assertEqual((scheduled["status"], scheduled["amount_cents"]), ("pending", 12850))
        self.assertEqual(scheduled["account_id"], account_id)
        status, _, bills_page = self.get(f"/bills?month={month}")
        self.assertEqual(status, 200)
        self.assertIn(b'list="ledger-categories"', bills_page)
        self.assertIn('value="住房"'.encode(), bills_page)
        status, _, home = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn(b'list="recurringCategoryChoices"', home)
        self.assertIn(b"/bills/preview/${encodeURIComponent(item.bill_id)}", home)
        bill_id = scheduled["bill_id"]

        status, headers, _ = self.request("POST", f"/bills/edit/{bill_id}?month={month}", {
            "name": "本月房租（已调整）",
            "kind": "expense",
            "category": "住房",
            "amount": "130.00",
            "cadence": "monthly",
            "next_due": due_date,
        })
        self.assert_month_redirect(status, headers, month)

        status, _, bills_page = self.get(f"/bills?month={month}")
        self.assertEqual(status, 200)
        self.assertEqual(self.selected_month(bills_page), month)
        monthly_section = self.monthly_section(bills_page, month)
        self.assertIn("本月房租（已调整）", monthly_section)
        self.assertIn("即将到期", monthly_section)
        edited = self.dashboard(month)
        scheduled = next(
            item for item in edited["recurring_bills"]["month_occurrences"]
            if item["bill_id"] == bill_id and item["due_date"] == due_date
        )
        self.assertEqual((scheduled["status"], scheduled["amount_cents"]), ("pending", 13000))

        month_start = dt.date(today.year, today.month, 1)
        previous_month = (month_start - dt.timedelta(days=1)).strftime("%Y-%m")
        next_month = (month_start + dt.timedelta(days=32)).replace(day=1).strftime("%Y-%m")
        previous_dashboard = self.dashboard(previous_month)
        self.assertEqual(previous_dashboard["recurring_bills"]["month_occurrences"], [])
        next_dashboard = self.dashboard(next_month)
        next_scheduled = next(
            item for item in next_dashboard["recurring_bills"]["month_occurrences"]
            if item["bill_id"] == bill_id
        )
        self.assertEqual(next_scheduled["status"], "pending")
        self.assertTrue(all(
            item["due_date"].startswith(next_month)
            for item in next_dashboard["recurring_bills"]["month_occurrences"]
        ))

        generation_fields = {
            "occurrence_date": due_date,
            "amount": "129.75",
            "transaction_date": due_date,
            "category": "其他支出",
            "account_id": str(account_id),
        }
        status, _, preview = self.request(
            "POST", f"/bills/preview/{bill_id}?month={month}", generation_fields,
        )
        self.assertEqual(status, 200)
        preview_page = preview.decode("utf-8")
        self.assertIn("生成前核对", preview_page)
        self.assertIn(f'action="/bills/generate/{bill_id}', preview_page)

        previewed = self.dashboard(month)
        self.assertEqual(previewed["transactions"], [])
        self.assertEqual(previewed["summary"]["expenses"], 0)
        self.assertEqual(previewed["recurring_bills"]["summary"]["actual_expense_cents"], 0)
        self.assertEqual(self.accounts()[0]["current_balance_cents"], 100000)

        status, headers, _ = self.request(
            "POST", f"/bills/generate/{bill_id}?month={month}", generation_fields,
        )
        self.assert_month_redirect(status, headers, month)

        status, _, bills_page = self.get(f"/bills?month={month}")
        self.assertEqual(status, 200)
        self.assertEqual(self.selected_month(bills_page), month)
        monthly_section = self.monthly_section(bills_page, month)
        self.assertIn("本月房租（已调整）", monthly_section)
        self.assertIn("已支付", monthly_section)

        paid = self.dashboard(month)
        paid_bill = next(
            item for item in paid["recurring_bills"]["month_occurrences"]
            if item["bill_id"] == bill_id and item["due_date"] == due_date
        )
        self.assertEqual(paid_bill["status"], "paid")
        self.assertEqual(paid["summary"]["expenses"], 129.75)
        self.assertEqual(paid["recurring_bills"]["summary"]["actual_expense_cents"], 12975)
        transaction = next(tx for tx in paid["transactions"] if tx["description"] == "本月房租（已调整）")
        self.assertEqual((transaction["date"], transaction["amount_cents"], transaction["category"]),
                         (due_date, -12975, "其他支出"))
        self.assertEqual(transaction["account_id"], account_id)
        self.assertEqual(self.accounts()[0]["current_balance_cents"], 87025)

    def test_paused_bill_is_excluded_from_due_lists(self):
        today = dt.date.today()
        month = today.strftime("%Y-%m")
        due_date = today.isoformat()
        status, headers, _ = self.request("POST", f"/bills/create?month={month}", {
            "name": "暂停的订阅",
            "kind": "expense",
            "category": "订阅",
            "amount": "29.00",
            "cadence": "monthly",
            "next_due": due_date,
            "source_transaction_id": "",
        })
        self.assert_month_redirect(status, headers, month)
        bill = next(
            item for item in self.dashboard(month)["recurring_bills"]["month_occurrences"]
            if item["name"] == "暂停的订阅"
        )

        status, headers, _ = self.request("POST", f"/bills/pause/{bill['bill_id']}?month={month}", {
            "paused": "1",
        })
        self.assert_month_redirect(status, headers, month)

        dashboard = self.dashboard(month)
        self.assertNotIn("暂停的订阅", {item["name"] for item in dashboard["recurring_bills"]["month_occurrences"]})
        self.assertNotIn("暂停的订阅", {item["name"] for item in dashboard["recurring_bills"]["upcoming"]})
        status, _, page = self.get(f"/bills?month={month}")
        self.assertEqual(status, 200)
        self.assertIn("暂停的订阅".encode(), page)
        self.assertIn("已暂停".encode(), page)

    def test_historical_backfill_preview_and_confirmation_across_year_boundary(self):
        ledger = RecurringLedger(self.db)
        expense = ledger.create_bill(
            "跨年服务费", 2500, "weekly", "2024-12-30", category="服务费",
        )
        income = ledger.create_bill(
            "月末工资", 50000, "monthly", "2024-12-31", kind="income", category="工资",
        )
        ledger.generate_payment(expense["id"])
        paid = ledger.generate_payment(
            expense["id"], amount_cents=2400, transaction_date="2025-01-07", category="其他支出",
        )
        month = "2025-01"
        before = self.dashboard(month)
        current_month = dt.date.today().strftime("%Y-%m")
        current_before = self.dashboard(current_month)
        transactions_before = ledger.list_transactions()
        payments_before = ledger.list_payments()
        bills_before = ledger.list_bills()

        status, _, page = self.get(f"/bills?month={month}")
        self.assertEqual(status, 200)
        self.assertEqual(self.selected_month(page), month)
        self.assertIn(f'action="/bills/backfill/preview?month={month}"'.encode(), page)
        status, _, december = self.get("/bills/backfill/preview?month=2024-12")
        self.assertEqual(status, 200)
        self.assertIn("2024-12-30".encode(), december)
        self.assertIn("已支付".encode(), december)

        for method in ("GET", "POST"):
            with self.subTest(method=method):
                status, _, body = self.request(method, f"/bills/backfill/preview?month={month}")
                self.assertEqual(status, 200)
                preview = body.decode("utf-8")
                self.assertIn("预览 2025-01 补记", preview)
                self.assertIn("此页仅供预览，不会写入账本", preview)
                self.assertIn("确认时会重新检查待补记账期，避免重复补记", preview)
                for due_date in ("2025-01-06", "2025-01-13", "2025-01-20", "2025-01-27", "2025-01-31"):
                    self.assertIn(due_date, preview)
                self.assertNotIn("2024-12-30", preview)
                self.assertIn("跨年服务费", preview)
                self.assertIn("服务费", preview)
                self.assertIn("−¥25.00", preview)
                self.assertIn("+¥500.00", preview)
                self.assertIn("已支付", preview)
                self.assertIn("待补记", preview)
                self.assertIn(f'交易 #{paid["transaction_id"]}', preview)
                self.assertIn("2025-01-07 · −¥24.00 · 其他支出", preview)
                self.assertIn("待补记合计 ¥575.00，其中支出 ¥75.00，收入 ¥500.00", preview)
                self.assertIn(f'action="/bills/backfill/confirm?month={month}"', preview)
                self.assertEqual(ledger.list_transactions(), transactions_before)
                self.assertEqual(ledger.list_payments(), payments_before)
                self.assertEqual(ledger.list_bills(), bills_before)
                self.assertEqual(self.dashboard(month)["summary"], before["summary"])

        # A payment made after preview must be retained when confirmation recomputes.
        ledger.generate_payment(expense["id"], amount_cents=2300, transaction_date="2025-01-14")
        due_before = {
            bill["id"]: bill["next_due_date"] for bill in ledger.list_bills()
        }
        status, headers, _ = self.request("POST", f"/bills/backfill/confirm?month={month}")
        self.assert_month_redirect(status, headers, month)
        self.assertEqual(parse_qs(urlparse(headers["Location"]).query)["notice"], ["已补记 3 笔交易"])
        status, _, page = self.get(headers["Location"])
        self.assertEqual(status, 200)
        self.assertEqual(self.selected_month(page), month)
        monthly_section = self.monthly_section(page, month)
        self.assertEqual(monthly_section.count('class="status paid"'), 5)
        self.assertIn("跨年服务费", monthly_section)
        self.assertIn("月末工资", monthly_section)

        after = self.dashboard(month)
        self.assertEqual(after["summary"]["expenses"], 97)
        self.assertEqual(after["summary"]["income"], 500)
        self.assertEqual(after["recurring_bills"]["summary"]["actual_expense_cents"], 9700)
        self.assertEqual(after["recurring_bills"]["summary"]["actual_income_cents"], 50000)
        self.assertEqual(
            {(tx["date"], tx["amount_cents"], tx["category"]) for tx in after["transactions"]},
            {
                ("2025-01-07", -2400, "其他支出"),
                ("2025-01-14", -2300, "服务费"),
                ("2025-01-20", -2500, "服务费"),
                ("2025-01-27", -2500, "服务费"),
                ("2025-01-31", 50000, "工资"),
            },
        )
        self.assertEqual(self.dashboard("2024-12")["summary"]["expenses"], 25)
        current_after = self.dashboard(current_month)
        self.assertEqual(current_after["summary"], current_before["summary"])
        self.assertEqual(current_after["recurring_bills"]["summary"], current_before["recurring_bills"]["summary"])
        self.assertEqual(
            {bill["id"]: bill["next_due_date"] for bill in ledger.list_bills()}, due_before,
        )
        self.assertEqual(ledger.get_bill(income["id"])["next_due_date"], "2024-12-31")

        transactions_after = ledger.list_transactions()
        payments_after = ledger.list_payments()
        self.stop_server()
        self.start_server()
        status, _, page = self.get(f"/bills?month={month}")
        self.assertEqual(status, 200)
        self.assertEqual(self.selected_month(page), month)
        for transaction in after["transactions"]:
            self.assertIn(f'交易 #{transaction["id"]}'.encode(), page)
        restarted = self.dashboard(month)
        self.assertEqual(restarted["summary"], after["summary"])
        self.assertEqual(
            {tx["id"] for tx in restarted["transactions"]},
            {tx["id"] for tx in after["transactions"]},
        )

        status, headers, _ = self.request("POST", "/bills/backfill/confirm", {"month": month})
        self.assert_month_redirect(status, headers, month)
        self.assertEqual(parse_qs(urlparse(headers["Location"]).query)["notice"], ["已补记 0 笔交易"])
        self.assertEqual(ledger.list_transactions(), transactions_after)
        self.assertEqual(ledger.list_payments(), payments_after)
        status, _, preview = self.get(f"/bills/backfill/preview?month={month}")
        self.assertEqual(status, 200)
        self.assertIn("待补记合计 ¥0.00".encode(), preview)
        self.assertNotIn(b'action="/bills/backfill/confirm', preview)

    def test_backfill_requires_an_explicit_valid_month(self):
        ledger = RecurringLedger(self.db)
        ledger.create_bill("历史订阅", 1000, "monthly", "2024-12-31")
        for query in ("", "?month=", "?month=2025-1", "?month=2025-13"):
            with self.subTest(query=query):
                status, _, _ = self.get("/bills/backfill/preview" + query)
                self.assertEqual(status, 400)
                for action in ("preview", "confirm"):
                    status, headers, _ = self.request("POST", f"/bills/backfill/{action}" + query)
                    self.assertEqual(status, 303)
                    notice = parse_qs(urlparse(headers["Location"]).query)["notice"][0]
                    self.assertIn("操作失败", notice)
                self.assertEqual(ledger.list_transactions(), [])
                self.assertEqual(ledger.list_payments(), [])
                self.assertEqual(ledger.get_bill(1)["next_due_date"], "2024-12-31")


if __name__ == "__main__":
    unittest.main()
