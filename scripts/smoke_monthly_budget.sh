#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
TEMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/pocket-ledger-monthly-budget.XXXXXX")"
VENV="$TEMP_DIR/venv"
DB="$TEMP_DIR/ledger.sqlite3"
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

JANUARY=2099-01
FEBRUARY=2099-02
CATEGORY=餐饮

run_cli budget set --month "$JANUARY" --category "$CATEGORY" --amount 1000
assert_contains "已保存 $JANUARY $CATEGORY 月预算 1,000.00 元"

run_cli transaction add --date 2099-01-15 --description "一月午餐" --amount -300 --category "$CATEGORY"
EXPENSE_ID="$(extract_id '已记录真实交易 #([0-9]+)' "原消费")"

run_cli budget list --month "$JANUARY"
assert_contains "$CATEGORY｜预算 1,000.00 元｜已用 300.00 元｜剩余 700.00 元｜进度 30.0%｜进行中"

run_cli transaction summary --month "$JANUARY"
assert_contains "消费总计（归原消费月份）｜原始支出 300.00 元｜已退款 0.00 元｜待退款 0.00 元｜实际支出 300.00 元"

run_cli transaction refund "$EXPENSE_ID" --amount 50 --date 2099-02-02 --description "二月退款" --yes
REFUND_ID="$(extract_id '已登记已到账 #([0-9]+)' "退款")"
assert_contains "原金额 300.00 元｜已到账 50.00 元｜待退款 0.00 元｜实际支出 250.00 元"

run_cli budget list --month "$JANUARY"
assert_contains "$CATEGORY｜预算 1,000.00 元｜已用 250.00 元｜剩余 750.00 元｜进度 25.0%｜进行中"

run_cli transaction summary --month "$JANUARY"
assert_contains "到账退款 0.00 元｜总支出 300.00 元｜净现金流 -300.00 元"
assert_contains "消费总计（归原消费月份）｜原始支出 300.00 元｜已退款 50.00 元｜待退款 0.00 元｜实际支出 250.00 元"

run_cli transaction summary --month "$FEBRUARY"
assert_contains "到账退款 50.00 元｜总支出 0.00 元｜净现金流 50.00 元"
assert_contains "消费总计（归原消费月份）｜原始支出 0.00 元｜已退款 0.00 元｜待退款 0.00 元｜实际支出 0.00 元"

run_cli transaction refund-unlink "$REFUND_ID"
assert_contains "已解除退款 #$REFUND_ID 与原消费 #$EXPENSE_ID 的关联"

run_cli budget list --month "$JANUARY"
assert_contains "$CATEGORY｜预算 1,000.00 元｜已用 300.00 元｜剩余 700.00 元｜进度 30.0%｜进行中"

run_cli transaction refund-link "$REFUND_ID" "$EXPENSE_ID"
assert_contains "已关联退款 #$REFUND_ID 与原消费 #$EXPENSE_ID"
assert_contains "实际支出 250.00 元"

run_cli budget list --month "$JANUARY"
assert_contains "$CATEGORY｜预算 1,000.00 元｜已用 250.00 元｜剩余 750.00 元｜进度 25.0%｜进行中"

run_cli transaction add --date 2099-01-20 --description "一月超预算支出" --amount -800 --category "$CATEGORY"
run_cli budget list --month "$JANUARY"
assert_contains "$CATEGORY｜预算 1,000.00 元｜已用 1,050.00 元｜剩余 -50.00 元｜进度 105.0%｜超支提醒"

run_cli transaction template save "未确认模板" --description "不应入账的午餐" --amount -42 --category "$CATEGORY"
TEMPLATE_ID="$(extract_id '已保存交易模板 #([0-9]+)' "模板")"

run_cli transaction template use "$TEMPLATE_ID" --date 2099-01-25
assert_contains "当前为非交互模式，未新增真实交易"

run_cli transaction list
assert_not_contains "不应入账的午餐"

run_cli transaction summary --month "$JANUARY"
assert_contains "消费总计（归原消费月份）｜原始支出 1,100.00 元｜已退款 50.00 元｜待退款 0.00 元｜实际支出 1,050.00 元"

run_cli budget list --month "$JANUARY"
assert_contains "$CATEGORY｜预算 1,000.00 元｜已用 1,050.00 元｜剩余 -50.00 元｜进度 105.0%｜超支提醒"

run_cli transaction add --date 2099-01-27 --description "未设预算的交通消费" --amount -20 --category 交通
run_cli budget list --month "$JANUARY"
assert_contains "交通｜实际消费 20.00 元｜未设置预算"
assert_not_contains "交通｜预算 0.00 元"

printf '月预算冒烟通过：跨月退款归属、关联解除与恢复、新进程持久化、超支及未确认模板不入账均正确。\n'
