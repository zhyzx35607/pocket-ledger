#!/usr/bin/env bash
set -euo pipefail

if [[ $# -gt 1 ]]; then
  printf '用法：bash examples/account_transfer_demo.sh [新账本数据库文件]\n' >&2
  exit 2
fi

if [[ $# -eq 1 ]]; then
  demo_db="$1"
  if [[ -e "$demo_db" ]]; then
    printf '演示数据库已存在，为避免改动已有数据而退出：%s\n' "$demo_db" >&2
    exit 2
  fi
  mkdir -p "$(dirname "$demo_db")"
else
  demo_db="$(mktemp "${TMPDIR:-/tmp}/pocket-ledger-account-demo-XXXXXXXX.sqlite3")"
fi

demo_date="$(date +%F)"
demo_month="$(date +%Y-%m)"

pocket-ledger account add --name "日常现金" --opening-balance 1000 --db "$demo_db"
pocket-ledger account add --name "银行卡" --opening-balance 100 --db "$demo_db"
pocket-ledger transfer add --from-account 1 --to-account 2 --amount 200 \
  --date "$demo_date" --note "转入本月备用金" --db "$demo_db"

printf '演示账本：%s\n' "$demo_db"
pocket-ledger account list --db "$demo_db"
pocket-ledger transfer list --month "$demo_month" --db "$demo_db"
