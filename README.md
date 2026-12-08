# 口袋账本

口袋账本是一款本机运行的个人收支分析工具。导入 CSV 账单后，可以检查和筛选交易、按规则分类、查看月度收支与分类趋势、跟踪每月预算，也可以管理房租、订阅等固定账单。交易、预算和账单都保存在同一个本机 SQLite 数据库中。

## 功能

- 导入常见 CSV 账单，校验表头、日期和金额，并报告无法导入的行。
- 对重复交易去重，重复运行导入不会重复累计账单。
- 在本地网页中按月份、分类和关键词筛选交易，并调整交易分类。
- 添加按关键词匹配的分类规则，查看每月收入、支出和分类趋势。
- 设置分类月预算并查看已使用金额和进度。
- 管理每周、每月或每年的固定账单，查看未来三十天预计付款与当月固定支出。
- 将真实交易关联到账期后标记为已支付；预计账单不会自动计入真实收支。
- 自动处理月末日期，例如每月 31 日的账单会在二月最后一天显示，并在之后回到 31 日。
- 使用合成示例账单快速体验，不需要提供任何个人账单。

## 安装与一键体验

需要 Python 3.11 或更高版本，无需安装第三方 Python 依赖。进入仓库目录后运行：

```sh
python3 -m pocket_ledger demo --output .demo
python3 -m pocket_ledger serve --db .demo/ledger.sqlite3
```

第一条命令会在指定目录生成 `账单.csv`、`ledger.sqlite3` 和可核对月度汇总 `summary.json`，并在终端打印汇总。第二条命令启动本地网页服务，打开终端显示的地址即可查看账单。按 `Ctrl+C` 停止服务。

若希望使用默认数据库，可直接运行：

```sh
python3 -m pocket_ledger serve
```

默认数据库位于 `~/.local/share/pocket-ledger/ledger.sqlite3`。CLI 子命令都支持 `--db PATH`，可以为导入或演示指定另一个数据库文件。

## 导入账单

```sh
python3 -m pocket_ledger import examples/sample.csv
```

账单至少需要包含日期、交易摘要和金额列。分类列可选。常见中英文列名均可使用，推荐格式如下：

```csv
日期,摘要,金额,分类
2026-12-01,早餐,-18.50,餐饮
2026-12-05,工资,8500.00,收入
```

金额使用正负号表示方向，正数计为收入，负数计为支出。日期使用 `YYYY-MM-DD` 格式。导入器会检查必要列、日期和金额；错误信息会指出账单行及原因。重复导入会跳过已有交易。可使用 `--db PATH` 选择数据库，例如：

```sh
python3 -m pocket_ledger import examples/sample.csv --db ./my-ledger.sqlite3
```

## 网页分析

启动服务后，可在网页中选择月份，查看当月收入、支出、净额和分类趋势。交易列表支持分类与关键词筛选，并可直接修改分类。规则和预算也可以在网页界面中管理。

```sh
python3 -m pocket_ledger serve --host 127.0.0.1 --port 8765
```

服务默认只监听本机地址。修改某笔交易的分类会更新本地数据库。

## 分类规则与预算

添加规则后，匹配关键词的交易会按指定分类归类：

```sh
python3 -m pocket_ledger rules add --keyword 咖啡 --category 餐饮
```

设置和查看某月的分类预算：

```sh
python3 -m pocket_ledger budget set --month 2026-12 --category 餐饮 --amount 1200
python3 -m pocket_ledger budget list --month 2026-12
```

预算使用金额根据该分类当月的支出计算，网页会显示金额和使用进度。

## 交易拆分

遇到一笔同时包含食品、日用品和个护用品的超市消费，可以在交易详情中按明细分类。拆分沿用原交易编号、日期、摘要和导入文件名；它只改变分类统计和预算口径，月度支出及账户金额仍只计算原交易一次。金额以原账单的正负号表示方向，拆分支出时填写正的分项金额，合计须等于原支出绝对值。

下面用隔离的本地数据库导入原创示例账单，并为三个分类设置预算：

```sh
python3 -m pocket_ledger import examples/market-receipt.csv --db .demo/split-ledger.sqlite3
python3 -m pocket_ledger budget set --month 2026-12 --category 食品 --amount 120 --db .demo/split-ledger.sqlite3
python3 -m pocket_ledger budget set --month 2026-12 --category 日用品 --amount 50 --db .demo/split-ledger.sqlite3
python3 -m pocket_ledger budget set --month 2026-12 --category 个护用品 --amount 25 --db .demo/split-ledger.sqlite3
python3 -m pocket_ledger serve --host 127.0.0.1 --port 8000 --db .demo/split-ledger.sqlite3
```

打开 `http://127.0.0.1:8000/transactions/1`，把邻里优选超市的 **168.50 元**支出拆成食品 **100.20 元**、日用品 **48.30 元**和个护用品 **20.00 元**。保存后，月度支出仍为 168.50 元，分类趋势和三个预算立即按明细刷新。交易详情始终显示原日期、摘要和来源账单；页面可以撤销拆分并恢复原分类统计。

也可以通过 CLI 查看或设置拆分，导出的 CSV 每行都带有原交易编号：

```sh
python3 -m pocket_ledger splits 1 --db .demo/split-ledger.sqlite3
python3 -m pocket_ledger split-set 1 \
  --item '食品=100.20:蔬菜水果与牛奶' \
  --item '日用品=48.30:清洁用品' \
  --item '个护用品=20.00:洗护用品' \
  --db .demo/split-ledger.sqlite3
python3 -m pocket_ledger export-splits splits.csv --month 2026-12 --db .demo/split-ledger.sqlite3
python3 -m pocket_ledger split-undo 1 --db .demo/split-ledger.sqlite3
```

`examples/market-receipt.csv` 使用本账本支持的 `日期,摘要,金额,分类` 格式，金额为负数表示支出。运行以下端到端冒烟脚本可验证网页拆分、分类预算、CSV 导出、重启持久化和撤销：

```sh
python3 scripts/smoke_split.py
```

## 示例数据

`examples/sample.csv` 是跨多个自然月的虚构账单，仅用于体验功能和运行测试。你也可以用 demo 命令在临时目录重新生成独立的演示账单、数据库和汇总文件。

## 数据与隐私

所有账单和设置均保存在本机 SQLite 文件，不会由应用上传。默认数据库路径为 `~/.local/share/pocket-ledger/ledger.sqlite3`。请像保护原始账单一样保护该文件。备份时先停止服务，再复制数据库文件到你控制的位置。

## 开发与检查

```sh
python3 -m unittest discover -s tests -v
python3 -m pocket_ledger demo --output .ci-demo
```

GitHub Actions 会在 Python 3.11 和 3.12 上运行相同的精简功能测试，并执行演示导入冒烟检查。

## 固定账单

启动网页后，首页会显示未来三十天的账单、当月预计待付金额和已关联的实际支出。点击“固定账单”可以新增、编辑、暂停、恢复或删除账单，也可以把实际交易关联到付款账期或解除关联。命令行与网页读取同一数据库。

先在独立数据库中录入一笔房租交易，再从交易创建月度账单：

```sh
python3 -m pocket_ledger transaction add --db ./房租账本.sqlite3 --date 2026-12-01 --description "十二月房租" --amount -2800
python3 -m pocket_ledger bill add --db ./房租账本.sqlite3 --from-transaction 1 --cadence monthly --next-due 2027-01-01
python3 -m pocket_ledger upcoming --db ./房租账本.sqlite3
```

会员订阅可以手动设为每月账单，年度保险则设为每年账单：

```sh
python3 -m pocket_ledger bill add --name "音乐会员" --amount 18 --cadence monthly --next-due 2027-01-05
python3 -m pocket_ledger bill add --name "家庭年度保险" --amount 1260 --cadence yearly --next-due 2027-06-20
python3 -m pocket_ledger overview --month 2027-01
```

实际扣款后录入真实交易并关联到房租账单。关联会标记对应账期为已支付，并推进下次付款日；解除最新付款关联会恢复该期的待付状态：

```sh
python3 -m pocket_ledger transaction add --db ./房租账本.sqlite3 --date 2027-01-01 --description "一月房租扣款" --amount -2800
python3 -m pocket_ledger bill link --db ./房租账本.sqlite3 1 2
python3 -m pocket_ledger bill history --db ./房租账本.sqlite3
```

账单金额只用于预计；只有已经存在的真实交易才会计入月度收入、支出和预算。口袋账本不连接银行、不自动付款，也不发送通知。
