# 月度分类预算示例

这个目录提供一份可复制运行的 2026 年 12 月合成账本。`transactions.csv` 保存三类支出，支出金额使用负数。`budgets.csv` 保存对应月份的正数预算金额，字段为 `month`、`category` 和 `amount`。

运行 `seed.py` 会通过 Pocket Ledger 正式 CLI 完成导入、预算设置和预算进度查询。命令会创建独立 SQLite 文件，不会修改默认账本。

```bash
python3 examples/monthly_budget/seed.py \
  --db "${TMPDIR:-/tmp}/pocket-ledger-monthly-budget.sqlite3" \
  --reset
```

`--reset` 会删除目标 SQLite 文件及其 WAL、共享内存辅助文件，再重新导入示例数据。目标文件已存在时，省略该参数会停止运行，避免误覆盖已有演示数据。

成功输出的预算进度包含三种状态。日用预算为 500 元，已用 250 元，处于预算内。餐饮预算为 500 元，已用 400 元，达到接近预算提示。交通预算为 300 元，已用 350 元，超支 50 元。

```text
日用｜预算 500.00 元｜已用 250.00 元｜剩余 250.00 元｜进度 50.0%｜进行中
餐饮｜预算 500.00 元｜已用 400.00 元｜剩余 100.00 元｜进度 80.0%｜接近预算
交通｜预算 300.00 元｜已用 350.00 元｜剩余 -50.00 元｜进度 116.7%｜超支提醒｜超支金额 50.00 元
```

脚本默认执行 `python3 -m pocket_ledger`。如需使用其他 CLI 可执行文件，可先设置 `POCKET_LEDGER_CLI`，例如 `POCKET_LEDGER_CLI=pocket-ledger python3 examples/monthly_budget/seed.py --db /tmp/monthly-budget.sqlite3 --reset`。
