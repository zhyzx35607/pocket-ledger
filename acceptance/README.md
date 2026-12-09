# 验收材料

## 账户与转账

通过 `python3 scripts/smoke_account_transfers.py` 在临时数据库中运行已安装的主 CLI 和真实本地网页服务。流程创建期初余额分别为 1,000 元和 100 元的两个账户，记录 200 元转账，检查余额为 800 元和 300 元、账户合计仍为 1,100 元，且转账未计入收入、支出或分类预算。随后由网页记录 50 元实际消费，再修改并删除转账，核对账户余额与月度支出；最后用旧版账本检查未归属交易、退款及分类拆分仍可查看。

此流程使用临时数据库并在结束时清理，不生成页面快照文件。可重复运行，也可通过 `bash examples/account_transfer_demo.sh 新账本.sqlite3` 创建两账户和转账演示数据，再用 `pocket-ledger serve --db 新账本.sqlite3` 在浏览器查看。

## 退款关联

这些文件由 `python3 scripts/smoke_refunds.py` 启动真实本地 HTTP 服务后生成。流程通过页面路由和账本 API 导入示例、关联两次部分退款、解除再关联，并在服务重启后核验保存状态。

- `page.html`：服务实际返回的账本页面。
- `summary-before-january.json`、`summary-linked-january.json`：关联前后的一月统计。
- `summary-linked-february.json`：跨月退款在二月现金流和消费统计中的口径。
- `summary-after-restart-january.json`：重启后仍保留的一月净支出。
- `export.csv`：服务实际生成、包含退款关联原支出编号、说明与原支出月份的导出。

示例账单核对结果：咖啡机原支出 1,200 元，两次退款合计 500 元，实际支出 700 元。一月消费从 1,500 元降至 1,000 元；一月现金流仍记录工资 5,000 元、退款到账 200 元和支出 1,500 元。二月现金流记录退款到账 300 元，但二月 500 元餐饮消费不受影响。

更完整的主账本退款关联验收材料由 `python3 scripts/smoke_refund_ledger.py` 生成，保存在 `artifacts/refunds/`。其中包括真实首页、退款关联页、退款和原支出详情、关联前后的一月与二月汇总、重启后的汇总、验收记录和导出的 CSV。该流程通过 README 的 `pocket-ledger serve --db ...` 入口启动应用，保存服务返回的页面，并调用服务接口执行导入、关联、解除、重新关联和重启检查。
