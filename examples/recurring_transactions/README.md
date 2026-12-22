# 周期账目示例

本目录提供一份脱敏的周期账目示例。`seed.py` 通过正式 `pocket-ledger` CLI 创建合成房租和合成工资，不会写入仓库中的默认账本；目标数据库已存在时，必须显式传入 `--reset` 才会重建。

下面的流程把账本放在临时目录中：

```bash
db_dir="$(mktemp -d "${TMPDIR:-/tmp}/pocket-ledger-recurring-XXXXXX")"
db="$db_dir/ledger.sqlite3"

python3 examples/recurring_transactions/seed.py --db "$db" --reset
pocket-ledger bill list --db "$db"
pocket-ledger upcoming --from-date 2026-12-01 --days 31 --db "$db"

# 默认只预览，不会新增交易或推进账期
pocket-ledger bill generate-month --month 2026-12 --db "$db"

# 核对预览后才确认写入真实交易
pocket-ledger bill generate-month --month 2026-12 --confirm --db "$db"
pocket-ledger transaction list --db "$db"
```

预览命令 `bill list`、`bill month`、`upcoming` 以及不带 `--confirm` 的 `generate-month` 都是只读操作。只有带 `--confirm` 的月份生成命令才会创建真实交易；同一月份再次确认不会重复入账。

如需使用已安装的 CLI，可先设置 `POCKET_LEDGER_CLI`：

```bash
POCKET_LEDGER_CLI="$(command -v pocket-ledger)" \
  python3 examples/recurring_transactions/seed.py --db "$db" --reset
```

仓库根目录的端到端冒烟脚本会自动创建和清理临时账本，并核对预览前后的正式交易列表，验证确认后的日期、金额和分类正确，以及确认后再次预览只读、重复确认幂等：

```bash
python3 scripts/smoke_pocket_ledger_recurring.py
```
