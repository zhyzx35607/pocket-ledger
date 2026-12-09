# 口袋账本 Pocket Ledger

口袋账本是一款本地优先的个人收支记录与分析工具。可管理现金和银行卡账户，记录账户转账与日常收支；也可以导入 CSV、关联退款、拆分交易分类、按月设置分类预算，并提前安排房租、订阅和保险等固定账单。账单只用于查看预计付款，不连接银行，也不会自动付款或生成真实交易。所有数据保存在本机 SQLite 数据库中。

## 功能亮点

- 导入收入、支出和退款 CSV；在交易详情关联退款，并按月份查看现金流与分类消费。
- 在月历中按天查看实际支出、收入和交易笔数；按月切换、点击日期核对原始交易，并下载逐日汇总 CSV。
- 为现金和银行卡建立账户，填写期初余额并随时查看账户余额；账户间转账独立记录，不计入收入、支出或分类预算。
- 将退款关联到原支出，支持一笔支出的多次部分退款；原始交易金额保持不变，统计中单独显示累计退款和实际支出。
- 在交易详情中把一笔支出拆到多个分类，交易列表仍显示原始总额；分类统计和预算按分摊金额计算，账户余额与现金流仍只计算这笔原始交易一次。
- 按月为餐饮、交通等分类设置预算；首页显示已用金额、剩余额度和进度，接近或超过预算时突出提示，并可直接编辑或删除预算。
- 从已有支出交易创建固定账单，也可手动创建；账单支持每周、每月和每年周期，以及编辑、暂停、恢复和删除。
- 在首页查看未来三十天的预计付款和月度固定支出。预计金额与已关联的真实支出分别列出，不会自动写成真实消费。
- 实际扣款后可关联账单与已有交易，也可解除关联；网页和命令行使用同一份本地账本数据。

## 安装与运行

需要 Python 3.10 或更新版本。克隆仓库后，在项目根目录安装主命令行工具并启动网页：

```bash
git clone https://github.com/zhyzx35607/pocket-ledger.git
cd pocket-ledger
python3 -m venv "${TMPDIR:-/tmp}/venv"
"${TMPDIR:-/tmp}/venv/bin/python" -m pip install .
export PATH="${TMPDIR:-/tmp}/venv/bin:$PATH"
pocket-ledger serve
```

打开 <http://127.0.0.1:8000>。首次运行会在本地创建 SQLite 数据库。也可以不安装命令行入口，直接运行 `python3 -m pocket_ledger` 启动网页。

命令行与网页共用同一份数据：

```bash
pocket-ledger --help
pocket-ledger account --help
pocket-ledger transfer --help
```

帮助和界面文案使用简体中文。也可通过 `--db 路径` 指定账本文件，方便在命令行与网页间共用独立的演示数据。

## 分类月预算

在首页选择月份后，可在“预算进度”面板为餐饮、交通等分类设置当月预算。再次为相同分类输入金额即可修改，列表中的编辑和删除操作可调整或移除预算。每个自然月的设置分别保存；切换月份会显示该月的预算和实际分类支出。录入一笔支出后，已用金额、剩余额度和进度会随月度概览更新；达到预算的 80% 时会突出提醒，超出预算时会标红。支出拆分后按各分类的分摊金额计入。

命令行可设置预算，并查看指定月份或当前月份的预算进度。下面在独立账本中为餐饮设置 300 元预算、记录一笔 68.50 元支出，再查看余额：

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本预算-XXXXXX.sqlite3")"
pocket-ledger budget set --month 2026-12 --category 餐饮 --amount 300 --db "$demo_db"
pocket-ledger transaction add --date 2026-12-08 --description "午餐" \
  --amount -68.50 --category 餐饮 --db "$demo_db"
pocket-ledger budget --month 2026-12 --db "$demo_db"
pocket-ledger serve --db "$demo_db"
```

打开 <http://127.0.0.1:8000> 并选择 2026 年 12 月，首页“预算进度”会显示命令行创建的餐饮预算：已用 68.50 元、剩余 231.50 元和进度。网页与 CLI 使用同一账本文件，无需重复创建；也可通过表单为其他分类新建预算，或编辑、确认删除已有预算。网页保持运行时，可在另一个终端查看：

```bash
pocket-ledger budget --month 2026-12 --db "$demo_db"
```

省略 `--month` 时查看当前月。切换到其他月份会读取该月单独保存的预算和交易；在命令行查看时使用相同的 `--db`，即可核对网页中显示的结果。

## 月历查看每日收支

导入账单后启动网页，从首页进入“每日收支月历”，或直接打开 `/spending-calendar`。月历按自然月展示每天的实际支出、收入和交易笔数；切换月份可查看其他账期。无交易日期不显示金额，点击有交易的日期可核对交易明细，并从明细进入已有交易详情。交易拆分仍按原交易统计，已关联退款也沿用现有退款抵扣口径；固定账单的预计金额不会计入实际消费。

仓库中的示例账单覆盖 2026 年 11 月和 12 月，可直接用于浏览跨月数据：

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本月历-XXXXXX.sqlite3")"
pocket-ledger import examples/sample.csv --db "$demo_db"
pocket-ledger serve --db "$demo_db"
```

打开 <http://127.0.0.1:8000/spending-calendar>，在 2026 年 11 月和 12 月之间切换，点击有记录的日期查看明细，再点交易编号打开交易详情。月历中的月度合计与首页同月概览使用相同的实际收支口径。点击“下载逐日汇总 CSV”即可导出当前月份；文件会为所选月的每个自然日提供一行，无交易日期的金额和笔数为 0，并分别列出总支出、已关联退款、实际消费、收入、到账退款和交易笔数。也可直接请求指定月份：

```bash
curl -o 2026-12-每日汇总.csv \
  "http://127.0.0.1:8000/spending-calendar.csv?month=2026-12"
```

## 账户与转账

创建账户时填写期初余额。期初余额表示开始记录该账户账目时已有的钱，只影响账户余额，不会被记为收入。账户余额根据期初余额、归属到账户的真实交易及账户转账计算；未指定账户的历史账目不会被擅自分配到账户，也仍可按原有方式查看。

转账是把钱从自己的一个账户搬到另一个账户，不是收入或消费。转账单独展示，不计入月度收入、支出或分类预算；账户余额会同时按转出和转入更新。下面在一个新账本中创建两个示例账户，并转账 200 元：

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/pocket-ledger-account-demo-XXXXXX.sqlite3")"
demo_date="$(date +%F)"
demo_month="$(date +%Y-%m)"
pocket-ledger account add --name "日常现金" --opening-balance 1000 --db "$demo_db"
pocket-ledger account add --name "银行卡" --opening-balance 100 --db "$demo_db"
pocket-ledger transfer add --from-account 1 --to-account 2 --amount 200 \
  --date "$demo_date" --note "转入本月备用金" --db "$demo_db"
pocket-ledger account list --db "$demo_db"
pocket-ledger transfer list --month "$demo_month" --db "$demo_db"
```

新账本中账户编号依次为 `1` 和 `2`。转账后“日常现金”为 800 元、“银行卡”为 300 元，总额仍为 1,100 元；启动网页并选择 `$demo_month` 后，收入和支出统计都为零。账户和转账也可在网页使用：启动 `pocket-ledger serve --db "$demo_db"`，打开首页后选择“账户与转账”（页面地址为 `/transfers`），即可创建和查看账户、转账。转账可以修改、删除，详情可跳转到相关账户。

账户可以作为真实交易的归属账户。例如银行卡发生 50 元消费后，银行卡余额为 250 元。通过 `transaction list` 可以在命令行查看这笔消费；网页首页的 `$demo_month` 收支概览中，支出增加 50 元：

```bash
pocket-ledger transaction add --date "$demo_date" --description "午餐" \
  --amount -50 --category 餐饮 --account 2 --db "$demo_db"
pocket-ledger account list --db "$demo_db"
pocket-ledger transaction list --db "$demo_db"
```

使用 `pocket-ledger transfer edit 编号` 可修改转账的账户、金额、日期或备注；`pocket-ledger transfer delete 编号` 会删除该转账并恢复对应余额。账户和转账列表会显示编号，后续命令使用实际编号。

例如，完成上面的 50 元消费后，把转账金额从 200 元改为 250 元，再删除该笔转账：

```bash
pocket-ledger transfer edit 1 --amount 250 --db "$demo_db"
pocket-ledger account list --db "$demo_db"
pocket-ledger transfer delete 1 --db "$demo_db"
pocket-ledger account list --db "$demo_db"
```

修改后余额为 750 元和 300 元；删除后恢复为 1,000 元和 50 元，银行卡的 50 元消费仍保留在当月支出中。

### 网页端完整核对

在另一个终端启动同一个演示账本：

```bash
pocket-ledger serve --db "$demo_db"
```

打开 <http://127.0.0.1:8000>，将月份选为 `$demo_month`，确认转账没有增加收入或支出。首页的“账户余额”会显示 800 元和 300 元。在首页“记录一笔收支”表单中选择“支出”，填写 50 元和“餐饮”，账户选择“银行卡”，保存后银行卡余额应为 250 元，当月支出增加 50 元。点击“账户与转账”，把 200 元转账修改为 250 元，余额应为 750 元和 300 元；删除这笔转账后，余额应为 1,000 元和 50 元，而当月 50 元支出仍保留。转账列表中的两端账户名称都可以点击，查看与该账户相关的转账。

仓库提供可重复使用的账户与转账演示脚本。它会通过已安装的命令行入口创建演示账户、转账，并输出当前余额和转账记录：

```bash
bash examples/account_transfer_demo.sh data/pocket-ledger-account-demo.sqlite3
```

演示脚本创建“日常现金”（期初 1,000 元）和“银行卡”（期初 100 元），并记录 200 元转账。网页端可通过上一节的启动命令查看账户与转账；本地账本的其他功能检查见下方“检查与验收”。

演示脚本会创建新账本。传入的数据库文件若已存在，脚本会退出并保留该文件；不传路径时会在临时目录新建账本。

## 固定账单示例

下面用一个独立的临时账本演示房租、会员订阅和年度保险。命令行与网页会读取同一份数据库；网页可从首页进入“固定账单”页面管理账单。示例账本中的编号从 1 开始。

### 从已有房租交易创建月度账单

先记录已经发生的房租，再从这笔真实支出创建下月账单。支出金额填写负数；固定账单只保存未来付款安排，不会再生成一笔消费。

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/pocket-ledger-账单-XXXXXX.sqlite3")"
pocket-ledger transaction add --date 2026-12-01 \
  --description "12月房租" --amount -3800 --category 房租 --db "$demo_db"
pocket-ledger bill add --from-transaction 1 \
  --cadence monthly --next-due 2027-01-01 --db "$demo_db"
```

### 手动添加会员订阅和年度保险

没有对应历史交易时，可以直接创建固定账单。周期支持 `weekly`（每周）、`monthly`（每月）和 `yearly`（每年）。如果每月按 31 日付款，二月会显示在当月最后一天，之后仍按 31 日锚点计算。

```bash
pocket-ledger bill add --name "云端音乐会员" --amount 12.99 \
  --cadence monthly --next-due 2027-01-18 --db "$demo_db"
pocket-ledger bill add --name "家庭年度保险" --amount 2680.00 \
  --cadence yearly --next-due 2027-02-28 --db "$demo_db"
```

### 查看、修改和关联实际付款

以下命令查看未来三十天的付款安排和 2027 年 1 月固定支出汇总，再把房租下次付款日改为 1 月 3 日。账单也可暂停、恢复或删除；暂停期间不会进入预计支出。

```bash
pocket-ledger upcoming --days 30 --from-date 2026-12-08 --db "$demo_db"
pocket-ledger overview --month 2027-01 --db "$demo_db"
pocket-ledger bill list --db "$demo_db"
pocket-ledger bill edit 1 --next-due 2027-01-03 --db "$demo_db"
pocket-ledger bill pause 1 --db "$demo_db"
pocket-ledger bill resume 1 --db "$demo_db"
```

实际扣款后，先把扣款记为真实交易，再关联到账单。下面的 `1`、`2` 分别是账单编号和交易编号；关联会标记账期已支付，不会创建或重复计算真实交易。可用 `bill history` 查看关联记录，或用 `bill unlink` 解除关联。

```bash
pocket-ledger transaction add --date 2027-01-03 \
  --description "1月房租扣款" --amount -3800 --category 房租 --db "$demo_db"
pocket-ledger bill link 1 2 --db "$demo_db"
pocket-ledger bill history --db "$demo_db"
pocket-ledger overview --month 2027-01 --db "$demo_db"
pocket-ledger bill unlink 1 2 --db "$demo_db"
```

首页和 `overview` 会分别显示预计账单金额与已关联交易的真实支出；预计金额不会计入真实收支。要删除账单可运行 `pocket-ledger bill delete 编号`。

### 在网页中完成同一流程

继续使用上面的 `$demo_db` 启动网页，打开首页的“固定账单”入口（`/bills`）。在账单列表中编辑“12月房租”，调整下次付款日并保存；也可以在“新增固定账单”表单手动创建会员订阅或保险。实际扣款后，在页面底部添加真实交易，再到对应账单旁选择该交易并关联。页面会显示“已支付”，首页月度概览只把真实交易计入实际支出。

在当前终端启动网页并完成上述操作：

```bash
pocket-ledger serve --db "$demo_db"
```

按 `Ctrl+C` 停止服务后，在同一个终端检查 CLI 读取到的账单和付款状态；然后重新执行 `serve`，网页仍会显示保存后的数据：

```bash
pocket-ledger bill list --db "$demo_db"
pocket-ledger upcoming --days 30 --from-date 2026-12-08 --db "$demo_db"
pocket-ledger serve --db "$demo_db"
```


## 导入 CSV

先用一个新建的演示账本启动网页，再打开退款关联页导入 CSV：

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/pocket-ledger-refunds-XXXXXX.sqlite3")"
pocket-ledger serve --db "$demo_db"
```

打开 <http://127.0.0.1:8000/refund-links>，选择并导入 [`examples/refund_example.csv`](examples/refund_example.csv)。文件需包含 `date,description,category,kind,amount` 列，日期格式为 `YYYY-MM-DD`，金额用正数填写；`kind` 可填 `income`、`expense`、`refund`，也可填“收入”“支出”“退款”。金额最多精确到分。示例账单包含两笔普通收入、三笔支出，以及同一笔购物支出的两次部分退款，其中第二笔退款在次月到账。

导入示例后，在 `/refund-links` 的交易列表中找到一月“咖啡机部分退款”，点击“搜索并关联原支出”，搜索并选择“咖啡机”；再把二月“咖啡机第二次退款”关联到同一笔支出。也可以从主账本交易明细打开退款详情进行关联；需要撤销时，在退款记录旁或退款详情中点击“解除关联”。原支出金额保持 1,200 元，累计退款为 500 元，实际支出为 700 元。关联前一月消费统计为 1,500 元；关联后是一月 1,000 元，其中“家电”净支出 700 元、“食品”300 元。二月的 300 元退款仍按到账日期计入二月现金流的退款流入，但消费统计留在一月原支出中，不会把退款再算作普通收入或扣减二月消费。

消费统计的退款抵扣只针对已关联退款；未关联退款仍会作为退款流入出现在现金流中，但不会猜测其原支出。未拆分交易按原分类抵扣；已拆分交易按原支出的分类金额比例分配退款，分配结果精确到分且合计等于退款金额。

下表展示示例账单在两笔退款都关联后的口径。关联和解除关联只改变消费抵扣，现金流始终按实际到账、付款日期计算。

| 月份 | 普通收入 | 退款流入 | 实际付款 | 净现金流 | 关联前消费 | 关联后净消费 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2026 年 1 月 | 5,000 元 | 200 元 | 1,500 元 | 3,700 元 | 1,500 元 | 1,000 元 |
| 2026 年 2 月 | 4,000 元 | 300 元 | 500 元 | 3,800 元 | 500 元 | 500 元 |

解除一月 200 元退款的关联后，一月累计退款抵扣变为 300 元、净消费恢复为 1,200 元；重新关联后恢复为 1,000 元。两个月的净现金流始终分别为 3,700 元和 3,800 元。

## 把一笔超市消费拆到多个分类

拆分只改变支出的分类归属，不会新增交易。下面在全新演示账本中记录一笔 120 元超市消费，再拆成食品 70 元、日用品 30 元和个护用品 20 元。交易金额始终是原始的 120 元，账户余额只减少一次；月度现金流也仍将它作为一笔 120 元支出。

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/pocket-ledger-splits-XXXXXX.sqlite3")"
demo_date="$(date +%F)"
demo_month="$(date +%Y-%m)"
pocket-ledger account add --name "日常账户" --opening-balance 500 --db "$demo_db"
pocket-ledger transaction add --date "$demo_date" --description "超市购物" \
  --amount -120 --category "超市购物" --account 1 --db "$demo_db"
pocket-ledger split-set 1 \
  --item "食品=70:蔬菜、水果和牛奶" \
  --item "日用品=30:清洁用品" \
  --item "个护用品=20:洗护用品" --db "$demo_db"
pocket-ledger splits 1 --db "$demo_db"
pocket-ledger transaction list --db "$demo_db"
pocket-ledger account list --db "$demo_db"
```

`splits` 显示三项合计 120 元；交易列表保留“超市购物”原交易的 120 元金额，账户余额为 380 元。金额之和必须等于原支出，支持填写分类、金额和说明。可在网页核对本月分类统计：

```bash
pocket-ledger serve --db "$demo_db"
```

打开 <http://127.0.0.1:8000>，分类支出应分别为食品 70 元、日用品 30 元、个护用品 20 元；本月支出仍为 120 元，账户余额仍为 380 元。进入交易详情可修改分摊行、查看尚未分配金额，也可取消拆分以恢复原分类。关联退款仍按原支出记录一次：退款在实际到账月份计入现金流；对消费分类的抵扣按各分摊金额比例分配，不会额外创建分摊退款或重复计入总额。

## 检查与验收

在安装项目后的环境中运行账户与转账端到端冒烟流程。该流程使用临时 SQLite 账本，通过安装后的主 CLI 创建账户和转账，再启动真实网页检查账户与转账的创建、查看、修改、删除，核对余额、月度收支和分类预算；还会用含有未归属历史账目、退款关联和分类拆分的旧数据库验证原记录仍可查看：

```bash
python3 scripts/smoke_account_transfers.py
```

独立运行账户与转账 CLI 演示时，脚本会在给定的新路径创建账本并显示账户余额和转账记录：

```bash
bash examples/account_transfer_demo.sh "${TMPDIR:-/tmp}/account-transfer-demo.sqlite3"
```

也可通过 `pocket-ledger serve --db 路径` 在浏览器打开同一个演示账本，进入“账户与转账”页面继续查看和管理。

运行固定账单的真实网页与命令行冒烟流程。流程使用临时账本，验证两种入口对同一份数据的读取、账单操作和服务重启后的数据保存：

```bash
python3 scripts/smoke_recurring_bills.py
```

运行本地 HTTP 冒烟流程，实际启动应用、导入示例、关联和解除退款、核对统计，并重启验证保存状态：

```bash
python3 scripts/smoke_refunds.py
```

运行分类月预算网页与命令行冒烟测试，验证预算创建、修改和删除，共享账本交易计入、月份切换及进度展示：

```bash
python3 -m unittest tests.test_budget_envelopes -v
```

运行交易拆分真实入口冒烟流程，使用真实 CLI 和网页将一笔 120 元支出拆为 70、30、20 元，核对分类统计、原交易金额与账户余额，并验证重启读取及取消拆分：

```bash
python3 scripts/smoke_split.py
```

运行主账本退款关联验收流程。它通过 README 中的启动方式运行真实应用，保存实际返回的页面，并调用服务接口导入原创示例账单、关联与解除退款；流程核对关联前后的一月、二月现金流和分类净支出，重启后确认关联仍保存，并导出 CSV。页面、汇总、验收记录和导出文件保存在 `artifacts/refunds/`：

```bash
python3 scripts/smoke_refund_ledger.py
```

完整 CI 还会执行以下检查：

```bash
python3 -m venv "${TMPDIR:-/tmp}/venv"
"${TMPDIR:-/tmp}/venv/bin/python" -m pip install .
python3 -m compileall -q pocket_ledger scripts
PATH="${TMPDIR:-/tmp}/venv/bin:$PATH" \
  bash examples/account_transfer_demo.sh "${TMPDIR:-/tmp}/account-transfer-demo.sqlite3"
PATH="${TMPDIR:-/tmp}/venv/bin:$PATH" \
  "${TMPDIR:-/tmp}/venv/bin/python" scripts/smoke_account_transfers.py
python3 scripts/smoke_refunds.py
python3 scripts/smoke_refund_ledger.py
python3 scripts/smoke_split.py
POCKET_LEDGER_CLI="${TMPDIR:-/tmp}/venv/bin/pocket-ledger" \
  python3 scripts/smoke_recurring_bills.py
python3 -m unittest discover -s tests -v
POCKET_LEDGER_CLI="${TMPDIR:-/tmp}/venv/bin/pocket-ledger" \
  python3 -m unittest discover -s tests -p 'test_smoke.py' -k test_cli_help_uses_simplified_chinese -v
```

这些命令在安装后的真实主 CLI 上运行账户转账演示及网页冒烟流程；在本地单独运行账户转账演示时，可传入任意 SQLite 文件路径。退款网页验收的页面 HTML、检查用汇总、验收记录及 CSV 导出保存在 `artifacts/refunds/`。
