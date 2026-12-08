# 退款关联验收材料

这些文件由 `python3 scripts/smoke_refunds.py` 启动真实本地 HTTP 服务后生成。流程通过页面路由和账本 API 导入示例、关联两次部分退款、解除再关联，并在服务重启后核验保存状态。

- `page.html`：服务实际返回的账本页面。
- `summary-before-january.json`、`summary-linked-january.json`：关联前后的一月统计。
- `summary-linked-february.json`：跨月退款在二月现金流和消费统计中的口径。
- `summary-after-restart-january.json`：重启后仍保留的一月净支出。
- `export.csv`：服务实际生成、包含退款关联原支出编号、说明与原支出月份的导出。

示例账单核对结果：咖啡机原支出 1,200 元，两次退款合计 500 元，实际支出 700 元。一月消费从 1,500 元降至 1,000 元；一月现金流仍记录工资 5,000 元、退款到账 200 元和支出 1,500 元。二月现金流记录退款到账 300 元，但二月 500 元餐饮消费不受影响。
