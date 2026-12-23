#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  printf '用法：bash examples/spending_change/seed.sh <新账本路径或空文件>\n' >&2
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
books_id=""
food_id=""

{
  read -r header
  while IFS=, read -r row_id day description category kind amount; do
    transaction_output="$("$ledger_cli" transaction add --date "$day" \
      --description "$description" --amount "$amount" --category "$category" \
      --currency CNY --db "$demo_db")"
    printf '%s\n' "$transaction_output"
    if [[ "$row_id" == "books-april" && "$transaction_output" =~ \#([0-9]+) ]]; then
      books_id="${BASH_REMATCH[1]}"
    fi
    if [[ "$row_id" == "food-this-week" && "$transaction_output" =~ \#([0-9]+) ]]; then
      food_id="${BASH_REMATCH[1]}"
    fi
  done
} < "$example_dir/transactions.csv"

if [[ -z "$books_id" || -z "$food_id" ]]; then
  printf '未能读取合成消费交易编号。\n' >&2
  exit 1
fi
"$ledger_cli" transaction refund "$books_id" --amount 20.00 --date 2026-05-05 \
  --description 合成跨月购书退款 --yes --db "$demo_db"
"$ledger_cli" transaction refund "$food_id" --amount 10.00 --date 2026-05-31 \
  --description 合成待到账餐饮退款 --pending --yes --db "$demo_db"

cash_output="$("$ledger_cli" account add --name 合成现金 --opening-balance 1000 --db "$demo_db")"
printf '%s\n' "$cash_output"
[[ "$cash_output" =~ \#([0-9]+) ]]
cash_id="${BASH_REMATCH[1]}"
bank_output="$("$ledger_cli" account add --name 合成银行卡 --opening-balance 1000 --db "$demo_db")"
printf '%s\n' "$bank_output"
[[ "$bank_output" =~ \#([0-9]+) ]]
bank_id="${BASH_REMATCH[1]}"
"$ledger_cli" transfer add --from-account "$cash_id" --to-account "$bank_id" \
  --amount 77.00 --date 2026-05-31 --note 合成账户调拨 --db "$demo_db"

printf '合成示例账本：%s\n' "$demo_db"
"$ledger_cli" transaction spending-change --as-of 2026-05-31 --db "$demo_db"
