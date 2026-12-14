#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
TEMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/pocket-ledger-reimbursement.XXXXXX")"
VENV="$TEMP_DIR/venv"
DB="$TEMP_DIR/ledger.sqlite3"
CSV="$TEMP_DIR/reimbursements.csv"
CLI="$VENV/bin/pocket-ledger"
LAST_OUTPUT=""

cleanup() {
  rm -rf -- "$TEMP_DIR"
}
trap cleanup EXIT

python3 -m venv "$VENV"
"$VENV/bin/python" -m pip install --no-deps "$ROOT"
cd -- "$TEMP_DIR"

run_cli() {
  local output

  printf '+'
  printf ' %q' "$CLI" "$@" --db "$DB"
  printf '\n'
  if ! output="$(env -u PYTHONPATH -u PYTHONHOME "$CLI" "$@" --db "$DB" 2>&1)"; then
    printf '%s\n' "$output"
    return 1
  fi
  printf '%s\n' "$output"
  LAST_OUTPUT="$output"
}

assert_contains() {
  local expected="$1"

  if [[ "$LAST_OUTPUT" != *"$expected"* ]]; then
    printf '断言失败：输出未包含：%s\n' "$expected" >&2
    exit 1
  fi
}

assert_not_contains() {
  local unexpected="$1"

  if [[ "$LAST_OUTPUT" == *"$unexpected"* ]]; then
    printf '断言失败：输出不应包含：%s\n' "$unexpected" >&2
    exit 1
  fi
}

extract_id() {
  local pattern="$1"
  local description="$2"

  if [[ "$LAST_OUTPUT" =~ $pattern ]]; then
    printf '%s' "${BASH_REMATCH[1]}"
  else
    printf '无法从输出解析%s编号\n' "$description" >&2
    exit 1
  fi
}

run_cli transaction add --date 2099-01-15 --description "客户交通垫付" --amount -120.00 --category 交通
FIRST_EXPENSE_ID="$(extract_id '已记录真实交易 #([0-9]+)' "第一笔支出")"
run_cli transaction reimbursement mark "$FIRST_EXPENSE_ID" --purpose "客户拜访交通"
assert_contains "已标记支出 #$FIRST_EXPENSE_ID 为可报销"
assert_contains "剩余 120.00"

run_cli transaction add --date 2099-01-15 --description "客户停车垫付" --amount -80.00 --category 交通
SECOND_EXPENSE_ID="$(extract_id '已记录真实交易 #([0-9]+)' "第二笔支出")"
run_cli transaction reimbursement mark "$SECOND_EXPENSE_ID" --purpose "客户拜访停车"
assert_contains "已标记支出 #$SECOND_EXPENSE_ID 为可报销"

run_cli transaction reimbursement pending
assert_contains "原支出 #$FIRST_EXPENSE_ID"
assert_contains "原支出 #$SECOND_EXPENSE_ID"
assert_contains "垫付 120.00 元｜已回款 0.00 元｜剩余 120.00 元"
assert_contains "垫付 80.00 元｜已回款 0.00 元｜剩余 80.00 元"

run_cli transaction add --date 2099-01-16 --description "客户交通报销第一笔" --amount 30.00 --category 收入
PARTIAL_INCOME_ID="$(extract_id '已记录真实交易 #([0-9]+)' "第一笔回款")"
run_cli transaction reimbursement pending
assert_contains "原支出 #$FIRST_EXPENSE_ID｜2099-01-15｜客户交通垫付"
assert_contains "垫付 120.00 元｜已回款 0.00 元｜剩余 120.00 元"
run_cli transaction reimbursement link "$FIRST_EXPENSE_ID" "$PARTIAL_INCOME_ID"
assert_contains "已关联报销支出 #$FIRST_EXPENSE_ID 与收入交易 #$PARTIAL_INCOME_ID"
assert_contains "垫付 120.00 元｜已回款 30.00 元｜剩余 90.00 元"

run_cli transaction add --date 2099-01-17 --description "客户交通报销结清" --amount 90.00 --category 收入
SETTLEMENT_INCOME_ID="$(extract_id '已记录真实交易 #([0-9]+)' "结清回款")"
run_cli transaction reimbursement link "$FIRST_EXPENSE_ID" "$SETTLEMENT_INCOME_ID"
assert_contains "垫付 120.00 元｜已回款 120.00 元｜剩余 0.00 元"

run_cli transaction add --date 2099-01-18 --description "客户停车费报销" --amount 25.00 --category 收入
SECOND_PARTIAL_INCOME_ID="$(extract_id '已记录真实交易 #([0-9]+)' "第二笔支出的部分回款")"
run_cli transaction reimbursement link "$SECOND_EXPENSE_ID" "$SECOND_PARTIAL_INCOME_ID"
assert_contains "垫付 80.00 元｜已回款 25.00 元｜剩余 55.00 元"

run_cli transaction reimbursement pending
assert_not_contains "原支出 #$FIRST_EXPENSE_ID｜"
assert_contains "原支出 #$SECOND_EXPENSE_ID｜"
assert_contains "垫付 80.00 元｜已回款 25.00 元｜剩余 55.00 元"

run_cli transaction reimbursement export "$CSV"
assert_contains "已导出 2 条报销记录至 $CSV"
printf '+'
printf ' %q' python3 - "$CSV" "$FIRST_EXPENSE_ID" "$SECOND_EXPENSE_ID" \
  "$PARTIAL_INCOME_ID" "$SETTLEMENT_INCOME_ID" "$SECOND_PARTIAL_INCOME_ID"
printf '\n'
python3 - "$CSV" "$FIRST_EXPENSE_ID" "$SECOND_EXPENSE_ID" \
  "$PARTIAL_INCOME_ID" "$SETTLEMENT_INCOME_ID" "$SECOND_PARTIAL_INCOME_ID" <<'PY'
import csv
import sys
from pathlib import Path

path = Path(sys.argv[1])
first_expense_id, second_expense_id = sys.argv[2:4]
partial_income_id, settlement_income_id, second_partial_income_id = sys.argv[4:7]
expected_header = [
    "原支出编号", "日期", "原交易", "用途", "垫付金额", "已回款", "剩余金额", "回款交易编号"
]

if not path.read_bytes().startswith(b"\xef\xbb\xbf"):
    raise SystemExit("CSV 未使用 UTF-8 BOM 编码")

with path.open(encoding="utf-8-sig", newline="") as stream:
    reader = csv.DictReader(stream)
    if reader.fieldnames != expected_header:
        raise SystemExit(f"CSV 表头不匹配：{reader.fieldnames!r}")
    rows = {row["原支出编号"]: row for row in reader}

if len(rows) != 2:
    raise SystemExit(f"CSV 应导出两笔支出，实际为 {len(rows)} 笔")
expected_rows = {
    first_expense_id: {
        "日期": "2099-01-15",
        "原交易": "客户交通垫付",
        "用途": "客户拜访交通",
        "垫付金额": "120.00",
        "已回款": "120.00",
        "剩余金额": "0.00",
        "回款交易编号": f"{partial_income_id},{settlement_income_id}",
    },
    second_expense_id: {
        "日期": "2099-01-15",
        "原交易": "客户停车垫付",
        "用途": "客户拜访停车",
        "垫付金额": "80.00",
        "已回款": "25.00",
        "剩余金额": "55.00",
        "回款交易编号": second_partial_income_id,
    },
}
for expense_id, expected in expected_rows.items():
    if expense_id not in rows:
        raise SystemExit(f"CSV 缺少支出 #{expense_id}")
    for field, value in expected.items():
        if rows[expense_id][field] != value:
            raise SystemExit(
                f"支出 #{expense_id} 的 {field} 错误："
                f"预期 {value!r}，实际 {rows[expense_id][field]!r}"
            )

print("CSV 表头、UTF-8 BOM、两笔回款及余额断言通过")
PY

run_cli transaction list
assert_contains "#${FIRST_EXPENSE_ID} 2099-01-15｜客户交通垫付｜-120.00 元｜交通｜未归属"
assert_contains "#${SECOND_EXPENSE_ID} 2099-01-15｜客户停车垫付｜-80.00 元｜交通｜未归属"
assert_contains "#${PARTIAL_INCOME_ID} 2099-01-16｜客户交通报销第一笔"
assert_contains "#${SETTLEMENT_INCOME_ID} 2099-01-17｜客户交通报销结清"
assert_contains "#${SECOND_PARTIAL_INCOME_ID} 2099-01-18｜客户停车费报销"

run_cli transaction summary --month 2099-01
assert_contains "普通收入 145.00 元｜到账退款 0.00 元｜总支出 200.00 元｜净现金流 -55.00 元"

printf '报销冒烟通过：安装后跨进程记录、部分及全额回款、待回款筛选、CSV 导出和普通现金流统计均正确。\n'
