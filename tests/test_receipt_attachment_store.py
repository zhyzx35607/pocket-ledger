"""凭证在账本重开后仍可读取，并随交易删除级联清理。"""

from datetime import date
from pathlib import Path
import tempfile
import unittest

from pocket_ledger.receipt_attachments import add_attachment, get_attachment, list_for_transaction
from pocket_ledger.store import Ledger


class ReceiptAttachmentStoreTest(unittest.TestCase):
    def test_attachment_survives_reopen_and_cascades_with_transaction(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "ledger.sqlite3"
            transaction = Ledger(db_path).add_transaction(date.today(), "凭证存储验证", -1200)
            content = b"\x89PNG\r\n\x1a\nlocal receipt"
            attachment = add_attachment(db_path, transaction["id"], "receipt.png", "image/png", content)

            Ledger(db_path)  # 模拟应用退出后重新打开同一账本
            self.assertEqual(get_attachment(db_path, attachment["id"])["data"], content)
            self.assertEqual(len(list_for_transaction(db_path, transaction["id"])), 1)

            ledger = Ledger(db_path)
            with ledger._connection() as db:
                db.execute("DELETE FROM transactions WHERE id = ?", (transaction["id"],))
            self.assertIsNone(get_attachment(db_path, attachment["id"]))
            self.assertEqual(list_for_transaction(db_path, transaction["id"]), [])


if __name__ == "__main__":
    unittest.main()
