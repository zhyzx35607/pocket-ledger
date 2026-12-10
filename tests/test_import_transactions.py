from pathlib import Path

from pocket_ledger.import_transactions import (
    auto_mapping,
    commit_import,
    list_mappings,
    preview_csv,
    read_csv,
    save_mapping,
    undo_import,
)
from pocket_ledger.store import Ledger


def test_encoding_detection_keeps_utf8_and_reads_utf16(tmp_path: Path) -> None:
    samples = (
        ("utf8.csv", "日期,金额,摘要\n2026-12-01,1.00,咖啡\n".encode("utf-8"), "utf-8", "日期"),
        ("utf16.csv", "日期,金额,摘要\n2026-12-01,1.00,咖啡\n".encode("utf-16"), "utf-16", "日期"),
        ("ascii.csv", b"date,amount,description\n2026-12-01,1.00,cafe\n", "utf-8", "date"),
    )
    for filename, content, encoding, first_header in samples:
        source = tmp_path / filename
        source.write_bytes(content)
        parsed = read_csv(source)
        assert parsed["encoding"] == encoding
        assert parsed["headers"][0] == first_header
        assert len(parsed["rows"]) == 1


def test_bank_csv_preview_import_duplicate_and_undo(tmp_path: Path) -> None:
    db_path = tmp_path / "ledger.sqlite3"
    source = tmp_path / "bank.csv"
    original = (
        "交易日,对方,收支金额,我的分类\n"
        "2026/12/01,早餐店,12.30,餐饮\n"
        "2026/12/01,早餐店,12.30,餐饮\n"
        "2026/12/02,工资,-3200.00,收入\n"
        "错误日期,坏行,1.00,其他\n"
    ).encode("gb18030")
    source.write_bytes(original)

    parsed = read_csv(source)
    mapping = auto_mapping(parsed["headers"])
    assert parsed["encoding"] == "gb18030"
    preview = preview_csv(db_path, source, mapping, "expense_positive")
    assert preview["summary"] == {"total": 4, "ready": 2, "duplicates": 1, "errors": 1}
    assert preview["rows"][0]["amount_cents"] == -1230
    assert preview["rows"][2]["amount_cents"] == 320000
    assert preview["rows"][2]["kind"] == "income"

    save_mapping(db_path, "常用银行", mapping, "expense_positive")
    assert list_mappings(db_path)[0]["name"] == "常用银行"
    result = commit_import(db_path, preview)
    assert result["imported"] == 2
    assert result["duplicates"] == 1
    assert result["batch_id"]
    assert len(result["errors"]) == 1
    assert [tx["amount_cents"] for tx in Ledger(db_path).transactions()] == [320000, -1230]
    assert preview_csv(db_path, source, mapping, "expense_positive")["summary"]["duplicates"] == 3
    assert source.read_bytes() == original

    undo = undo_import(db_path, result["batch_id"])
    assert undo["removed"] == 2
    assert Ledger(db_path).transactions() == []


def test_negative_refund_and_chinese_merchant_reach_monthly_ledger(tmp_path: Path) -> None:
    db_path = tmp_path / "ledger.sqlite3"
    source = tmp_path / "bank.csv"
    source.write_text(
        "交易日,对方商户,收支金额,交易类型,分类\n"
        "2026/12/01,中文早餐店,12.30,支出,餐饮\n"
        "2026/12/03,中文早餐店退款,-3.20,退款,餐饮\n",
        encoding="utf-8",
    )
    mapping = {
        "date": "交易日", "description": "对方商户", "amount": "收支金额",
        "type": "交易类型", "category": "分类",
    }

    preview = preview_csv(db_path, source, mapping, "signed")
    assert preview["summary"] == {"total": 2, "ready": 2, "duplicates": 0, "errors": 0}
    assert preview["rows"][0]["date"] == "2026-12-01"
    assert preview["rows"][1]["amount_cents"] == 320
    assert preview["rows"][1]["kind"] == "refund"

    result = commit_import(db_path, preview)
    assert result["imported"] == 2
    ledger = Ledger(db_path)
    saved = ledger.transactions(month="2026-12", search="中文早餐店")
    assert [(tx["date"], tx["description"], tx["amount_cents"], tx["kind"]) for tx in saved] == [
        ("2026-12-03", "中文早餐店退款", 320, "refund"),
        ("2026-12-01", "中文早餐店", -1230, "expense"),
    ]
    assert len(ledger.transactions(month="2026-12", category="餐饮")) == 2
    summary = ledger.summary("2026-12")
    assert summary["expenses"] == 12.3
    assert summary["refunds"] == 3.2
    dining = next(item for item in summary["categories"] if item["category"] == "餐饮")
    assert dining["expenses"] == 12.3
