# 口袋账本 Pocket Ledger

口袋账本是一款本地优先的个人收支记录与分析工具。导入 CSV 后可以按月查看收支和消费分类，也可以把退款归回原支出、拆分交易分类、管理预算，并提前安排房租、订阅和保险等固定账单。交易与账单保存在本机 SQLite 数据库中。

## 功能亮点

- 导入收入、支出和退款 CSV；按月份查看现金流与分类消费。
- 将退款关联到原支出，支持一笔支出的多次部分退款；原始交易金额保持不变，统计中单独显示累计退款和实际支出。
- 查看交易详情，按分类拆分一笔交易，并为分类设置月度预算。
- 从已有支出交易创建固定账单，也可手动创建；账单支持每周、每月和每年周期，以及编辑、暂停、恢复和删除。
- 在首页查看未来三十天的预计付款和月度固定支出。预计金额与已关联的真实支出分别列出，不会自动写成真实消费。
- 实际扣款后可关联账单与已有交易，也可解除关联；网页和命令行使用同一份本地账本数据。

## 安装与运行

需要 Python 3.10 或更新版本，无需安装第三方依赖。克隆仓库后，在项目根目录启动网页：

```bash
git clone https://github.com/zhyzx35607/pocket-ledger.git
cd pocket-ledger
python3 -m pocket_ledger
```

打开 <http://127.0.0.1:8000>。首页展示月度收支、交易和未来三十天的固定账单；选择“固定账单”可创建、编辑和管理账单。首次运行会在本地创建 SQLite 数据库。

命令行也可使用同一份数据：

```bash
python3 -m pocket_ledger --help
python3 -m pocket_ledger bill --help
```

帮助和账单状态使用简体中文。网页和 CLI 都不会自动付款，也不会把预计账单计入真实收入或消费。

## 固定账单示例

### 从房租交易创建月度账单

先记录一笔已经发生的房租支出，支出金额以负数填写：

```bash
python3 -m pocket_ledger transaction add \
  --date 2026-06-01 --description "6月房租" --amount -3800 --category 房租
python3 -m pocket_ledger transaction list
```

从列表中找到这笔交易的编号，再创建每月账单。下面的 `1` 仅为示例编号，请替换成实际编号：

```bash
python3 -m pocket_ledger bill add \
  --from-transaction 1 --cadence monthly --next-due 2026-07-01
```

账单会沿用交易说明和金额。也可以直接手动创建会员订阅或年度保险账单：

```bash
python3 -m pocket_ledger bill add \
  --name "云端音乐会员" --amount 12.00 --cadence monthly --next-due 2026-07-18
python3 -m pocket_ledger bill add \
  --name "家庭年度保险" --amount 2680.00 --cadence yearly --next-due 2027-02-28
```

周期参数为 `weekly`（每周）、`monthly`（每月）和 `yearly`（每年）。如果每月账单按 31 日付款，二月会显示在当月最后一天；之后仍按原来的 31 日锚点计算。

### 查看、修改和关联实际付款

```bash
python3 -m pocket_ledger upcoming --days 30
python3 -m pocket_ledger overview --month 2026-07
python3 -m pocket_ledger bill list
python3 -m pocket_ledger bill edit 1 --next-due 2026-07-03
python3 -m pocket_ledger bill pause 1
python3 -m pocket_ledger bill resume 1
```

付款实际发生后，先记录或导入真实支出，再查看它的交易编号并关联到账单：

```bash
python3 -m pocket_ledger bill link 1 2
python3 -m pocket_ledger bill history
```

这里的 `1` 和 `2` 分别是账单编号与真实交易编号。关联只用于标记对应账期已支付，不会创建新的交易。需要更正时可用 `python3 -m pocket_ledger bill unlink 1 2` 解除关联；`bill delete` 可删除账单。

## 导入 CSV

网页提供 CSV 导入框。文件需包含 `date,description,category,kind,amount` 列，日期格式为 `YYYY-MM-DD`，金额用正数填写；`kind` 可填 `income`、`expense`、`refund`，也可填“收入”“支出”“退款”。金额最多精确到分。示例账单位于 [`examples/refund_example.csv`](examples/refund_example.csv)，包含普通收入、两笔支出和同一笔购物支出的两次部分退款。

导入示例后，在一月的“咖啡机部分退款”记录中选择“咖啡机”，再把二月的“咖啡机第二次退款”也关联到它。原支出金额为 1,200 元，累计退款为 500 元，实际支出为 700 元。关联前一月消费统计仍为 1,500 元；关联后是一月 1,000 元，其中“家电”净支出 700 元、“食品”300 元。二月的 300 元退款仍按到账日期计入二月现金流的退款流入，但消费统计留在一月原支出中，不会把退款再算作普通收入或扣减二月消费。

消费统计的退款抵扣只针对已关联退款；未关联退款仍会作为退款流入出现在现金流中，但不会猜测其原支出。退款按原交易分类抵扣。

## 检查与验收

运行实际 HTTP 冒烟流程（启动应用、导入示例、关联和解除退款、核对统计、重启并验证保存状态）：

```bash
python3 scripts/smoke_refunds.py
```

页面 HTML、检查用汇总及 CSV 导出保存在 `acceptance/`。仓库 CI 会运行编译检查和退款关联冒烟流程。
