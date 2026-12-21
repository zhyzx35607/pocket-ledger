#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
TEMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/pocket-ledger-month-comparison.XXXXXX")"
VENV="$TEMP_DIR/venv"
DB="$TEMP_DIR/ledger.sqlite3"
CLI="${POCKET_LEDGER_CLI:-$VENV/bin/pocket-ledger}"
LAST_OUTPUT=""

cleanup() {
  rm -rf -- "$TEMP_DIR"
}
trap cleanup EXIT

if [[ -z "${POCKET_LEDGER_CLI:-}" ]]; then
  python3 -m venv "$VENV"
  "$VENV/bin/python" -m pip install --no-deps "$ROOT"
elif [[ ! -x "$CLI" ]]; then
  printf '找不到可执行的 pocket-ledger CLI：%s\n' "$CLI" >&2
  exit 1
fi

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

read_months() {
  python3 - <<'PY'
from datetime import date, timedelta

today = date.today()
current_month = today.strftime("%Y-%m")
previous_month = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
print(previous_month, current_month, today.isoformat())
PY
}

read -r PREVIOUS_MONTH CURRENT_MONTH AS_OF_DATE < <(read_months)

run_cli transaction add --date "${PREVIOUS_MONTH}-15" --description "上月拆分消费" --amount -1000 --category 临时
SPLIT_EXPENSE_ID="$(extract_id '已记录真实交易 #([0-9]+)' "拆分原消费")"
run_cli split-set "$SPLIT_EXPENSE_ID" --item "餐饮=800" --item "杂货=200" --yes
assert_contains '拆分已保存'

run_cli transaction refund "$SPLIT_EXPENSE_ID" --amount 100 --date "${CURRENT_MONTH}-01" --description "本月到账退款" --item "餐饮=80" --item "杂货=20" --yes
assert_contains '已登记已到账'

run_cli transaction add --date "${PREVIOUS_MONTH}-20" --description "上月餐饮补充消费" --amount -80 --category 餐饮
run_cli transaction add --date "${CURRENT_MONTH}-10" --description "本月餐饮消费" --amount -600 --category 餐饮
run_cli transaction add --date "${CURRENT_MONTH}-11" --description "新增分类消费" --amount -50 --category 新增分类

run_cli budget set --month "$PREVIOUS_MONTH" --category 餐饮 --amount 1000
run_cli budget set --month "$CURRENT_MONTH" --category 餐饮 --amount 1000

snapshot_database() {
  local destination="$1"

  python3 - "$DB" <<'PY' > "$destination"
import json
import sqlite3
import sys

connection = sqlite3.connect(sys.argv[1])
snapshot = {}
for table in ("transactions", "refund_links", "splits", "budgets"):
    columns = [row[1] for row in connection.execute(f"PRAGMA table_info({table})")]
    ordering = ", ".join(f'"{column}"' for column in columns)
    rows = connection.execute(f'SELECT * FROM "{table}" ORDER BY {ordering}').fetchall()
    snapshot[table] = rows
print(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")))
connection.close()
PY
}

BEFORE="$TEMP_DIR/before.json"
AFTER="$TEMP_DIR/after.json"
snapshot_database "$BEFORE"

run_cli transaction compare-months --months "$PREVIOUS_MONTH" "$CURRENT_MONTH"
assert_contains "月度分类净支出对比（按原消费月份）：$PREVIOUS_MONTH → $CURRENT_MONTH"
assert_contains "月份状态：$PREVIOUS_MONTH 已结束；$CURRENT_MONTH 数据读取截至 $AS_OF_DATE（自然月尚未结束），数据可能不完整。"
assert_contains '总计 | 980.00 元 | 650.00 元 | 减少 330.00 元 | 下降 33.7%'
assert_contains '餐饮 | 800.00 元 | 600.00 元 | 减少 200.00 元 | 下降 25.0%'
assert_contains '杂货 | 180.00 元 | 0.00 元 | 减少 180.00 元 | 下降 100.0%'
assert_contains '新增分类 | 0.00 元 | 50.00 元 | 增加 50.00 元 | 新增支出'
assert_contains '已到账退款按原消费月份抵扣'
assert_contains '拆分交易按拆分分类计入'
assert_contains '此命令只读，不修改账本'

run_cli transaction compare-months
assert_contains "月度分类净支出对比（按原消费月份）：$PREVIOUS_MONTH → $CURRENT_MONTH"

run_cli transaction compare-months --months 2000-01 2000-02
assert_contains '月份状态：2000-01 已结束；2000-02 已结束。'

snapshot_database "$AFTER"
if ! cmp -s "$BEFORE" "$AFTER"; then
  printf '断言失败：月度比较命令修改了交易、退款关联、拆分或预算记录\n' >&2
  diff -u "$BEFORE" "$AFTER" >&2 || true
  exit 1
fi

printf '两月分类净支出比较冒烟通过：月份选择、拆分退款归属、变化率、零基数及只读行为均正确。\n'
