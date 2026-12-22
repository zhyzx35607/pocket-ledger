#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  printf '用法：bash examples/month_comparison/seed.sh <新账本路径或空文件>\n' >&2
  exit 2
fi

demo_db="$1"
if [[ -s "$demo_db" || -d "$demo_db" ]]; then
  printf '账本路径须为新路径或空文件：%s\n' "$demo_db" >&2
  exit 2
fi
mkdir -p "$(dirname "$demo_db")"

ledger_cli="${POCKET_LEDGER_CLI:-pocket-ledger}"
if ! command -v "$ledger_cli" >/dev/null 2>&1; then
  printf '找不到可执行 CLI：%s\n' "$ledger_cli" >&2
  exit 2
fi
example_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
import_output="$("$ledger_cli" import "$example_dir/transactions.csv" \
  --amount-direction expense_positive --map-date date --map-amount amount \
  --map-description description --map-category category --yes --db "$demo_db")"
printf '%s\n' "$import_output"
if [[ "$import_output" != *"导入完成：新增 10 笔"* ]]; then
  printf '合成 CSV 未能完整导入。\n' >&2
  exit 1
fi

listing_output="$("$ledger_cli" transaction list --db "$demo_db")"
books_id=""
while IFS= read -r transaction_line; do
  if [[ "$transaction_line" == *"｜合成一月购书｜"* && "$transaction_line" =~ ^#([0-9]+)[[:space:]] ]]; then
    books_id="${BASH_REMATCH[1]}"
    break
  fi
done <<< "$listing_output"

if [[ -z "$books_id" ]]; then
  printf '正式 CSV 导入后未能读取合成购书交易编号。\n' >&2
  exit 1
fi
"$ledger_cli" transaction refund "$books_id" --amount 30.00 --date 2026-02-05 \
  --description 合成跨月购书退款 --yes --db "$demo_db"

"$ledger_cli" transaction add --date 2026-01-06 --description 合成一月美元餐饮 \
  --amount -20.00 --category 餐饮 --currency USD --db "$demo_db"
"$ledger_cli" transaction add --date 2026-01-16 --description 合成一月美元购书 \
  --amount -15.00 --category 书籍 --currency USD --db "$demo_db"
"$ledger_cli" transaction add --date 2026-02-06 --description 合成二月美元餐饮 \
  --amount -30.00 --category 餐饮 --currency USD --db "$demo_db"
"$ledger_cli" transaction add --date 2026-02-13 --description 合成二月美元娱乐 \
  --amount -10.00 --category 娱乐 --currency USD --db "$demo_db"

cash_output="$("$ledger_cli" account add --name 合成现金 --opening-balance 1000 --db "$demo_db")"
printf '%s\n' "$cash_output"
[[ "$cash_output" =~ \#([0-9]+) ]]
cash_id="${BASH_REMATCH[1]}"
bank_output="$("$ledger_cli" account add --name 合成银行卡 --opening-balance 1000 --db "$demo_db")"
printf '%s\n' "$bank_output"
[[ "$bank_output" =~ \#([0-9]+) ]]
bank_id="${BASH_REMATCH[1]}"
"$ledger_cli" transfer add --from-account "$cash_id" --to-account "$bank_id" \
  --amount 77.00 --date 2026-02-10 --note 合成账户调拨 --db "$demo_db"

printf '合成示例账本：%s\n' "$demo_db"
"$ledger_cli" transaction compare-months --months 2026-01 2026-02 --db "$demo_db"
