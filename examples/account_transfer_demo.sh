#!/usr/bin/env bash
set -euo pipefail

demo_db="${1:-data/account-transfer-demo-$(date +%Y%m%d-%H%M%S).sqlite3}"
mkdir -p "$(dirname "$demo_db")"

pocket-ledger account add --name "日常现金" --opening-balance 1000 --db "$demo_db"
pocket-ledger account add --name "银行卡" --opening-balance 100 --db "$demo_db"
pocket-ledger transfer add --from-account 1 --to-account 2 --amount 200 \
  --date 2026-12-08 --note "转入本月备用金" --db "$demo_db"

printf '演示账本：%s\n' "$demo_db"
pocket-ledger account list --db "$demo_db"
pocket-ledger transfer list --month 2026-12 --db "$demo_db"
