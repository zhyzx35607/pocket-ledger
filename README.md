# 口袋账本 Pocket Ledger

口袋账本是一款本地优先的个人收支记录与分析工具。可管理现金和银行卡账户，记录账户转账与日常收支；也可以导入 CSV、关联退款、拆分交易分类、按月设置分类预算、跟踪储蓄目标，并管理房租、水电、订阅等周期账单及固定收入。首页与账单页面会展示未来预计收支，用户确认账期和实付金额后，付款才会作为真实交易写入账本。应用不连接银行或自动付款，所有数据保存在本机 SQLite 数据库中。

本文中的账目名称、日期和金额均为虚构示例，不代表真实个人账目。

## 功能亮点

- 通过 CSV 导入向导批量导入银行或支付平台账单；预览字段映射、金额方向、重复行和分类后写入交易，并可撤销整批导入。
- 将银行 CSV 流水与指定账户的账本交易逐笔核对；按金额和可调整的日期范围查找候选，手动确认关联，逐笔确认后才补记漏项。
- 按年度汇总收入、支出和分类金额，可筛选年度交易明细并导出 CSV，便于自行核对报税资料。
- 在网页或命令行比较两个月的分类净支出，查看各分类增加或减少的金额、变化率，并展开交易与关联退款明细。
- 在“商家汇总”按日期范围查看各商家的消费笔数、退款抵扣后的实际支出和最近消费日期，并按实际支出排序；进入详情查看月度趋势与账单，并跳转到原交易修改。
- 从历史交易识别连续至少三个月出现的月度重复扣款候选，按币种汇总目标月份的实际扣款，并保留原交易供人工核对。
- 按日期、商户、币种和金额精确列出疑似重复支出，可并排核对导入来源并跳转原交易；只读检查不会删除账目或改变统计。
- 需要整理历史账单时，可导入收入、支出和退款 CSV；日常退款从原消费详情登记，并按月份查看现金流与分类消费。
- 在月历中按天查看收入、支出和收支净额，并用支出颜色发现消费集中的日期；按月切换、点击日期核对交易并跳转到交易详情。
- 为现金和银行卡建立账户，填写期初余额并随时查看账户余额；账户间转账独立记录，不计入收入、支出或分类预算。
- 从消费详情登记多次部分退款或待退款；原金额保持不变，到账退款按实际日期进入现金流、抵扣则归回原消费月份，并单独显示待退款和实际支出。
- 可将垫付支出标记为待报销，并把已有普通收入手动关联为回款；可查看待回款清单并导出 CSV，但不提供报销申请或审批流程。
- 在交易详情中把一笔支出拆到多个分类，交易列表仍显示原始总额；分类统计和预算按分摊金额计算，账户余额与现金流仍只计算这笔原始交易一次。
- 为聚餐或旅行建立独立活动，维护成员、记录多笔垫付并按参与人等额或指定金额分摊；页面显示已付、应付、净额和精简转账建议，可逐笔标记结清并复制中文分享文本。活动数据单独保存在本地，不会写入个人交易或分类统计。
- 为收入或支出附加一张或多张本地小票照片、发票图片或付款截图；交易详情以缩略图展示附件，可打开原图或逐张删除。附件保存在本地 SQLite 账本中，交易列表会标出有凭证的记录。
- 按月为餐饮、交通等分类设置预算；首页显示已用金额、剩余额度和进度，接近或超过预算时突出提示，并可直接编辑或删除预算。
- 创建和编辑储蓄目标，设置目标金额、期限并可关联账本账户；首页汇总目标进度，详情按账户余额自动更新已存金额和每月变化，也可标记完成、归档或删除目标。
- 创建周期支出和固定收入，支持每周、每月和每年周期；账单可编辑、停用、恢复和删除，也可从已有交易复制信息。月末遇到缺少原定日期的月份时，该期顺延到当月最后一天，之后恢复原定日。
- 按月份查看账单日期、金额、分类及待支付、即将到期、逾期、已支付或已跳过状态；首页还会列出未来三十天的账单。预计金额不会提前写入真实收支。
- 可单次跳过账期并在后续重开。确认付款时可修改实际金额、交易日期、账户和分类，生成并关联真实交易，月度支出随之更新；同一期不会重复记账。网页和命令行共用本地账本数据。
- 在月度概览查看周期账单与已记录交易对余额的逐日影响，按日期核对计划收入、计划支出、实际交易和预测余额；已支付账单通过关联的真实交易计算，不会重复计入。

## 安装与运行

需要 Git、Python 3.10 或更新版本，以及该 Python 的 `venv` 和 `pip` 支持。以下命令适用于 Linux/macOS 终端；安装时需要访问 Python 包源。克隆仓库后，在项目根目录创建独立临时虚拟环境，安装主命令行工具并启动网页：

```bash
git clone https://github.com/zhyzx35607/pocket-ledger.git
cd pocket-ledger
ledger_venv="$(mktemp -d "${TMPDIR:-/tmp}/pocket-ledger-venv-XXXXXX")"
python3 -m venv "$ledger_venv"
"$ledger_venv/bin/python" -m pip install .
export PATH="$ledger_venv/bin:$PATH"
pocket-ledger serve
```

打开 <http://127.0.0.1:8000>。首次运行会在本地创建 SQLite 数据库；按 `Ctrl+C` 停止服务。安装后可用下面任一命令一键启动同一个网页服务：

```bash
pocket-ledger serve
pocket-ledger
python3 -m pocket_ledger
```

其中前两条使用已安装的命令行入口，最后一条可在项目根目录直接运行。基础安装不需要 Playwright 或 Chromium；只有后文的真实浏览器验收需要浏览器可选依赖。

命令行与网页共用同一份数据：

```bash
pocket-ledger --help
pocket-ledger account --help
pocket-ledger transfer --help
pocket-ledger transaction --help
pocket-ledger import --help
```

帮助和界面文案使用简体中文。网页服务支持 `--db 路径`、`--host 地址` 和 `--port 端口`；也可使用 `POCKET_LEDGER_DB`、`POCKET_LEDGER_HOST` 和 `POCKET_LEDGER_PORT` 环境变量设置默认值。显式命令行参数优先于环境变量，例如：

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/pocket-ledger-demo-XXXXXX.sqlite3")"
POCKET_LEDGER_DB="$demo_db" POCKET_LEDGER_HOST=127.0.0.1 \
  POCKET_LEDGER_PORT=8000 pocket-ledger
```

命令行与网页都可通过 `--db 路径` 指定账本文件，方便共用独立的演示数据。

完成安装后，可直接运行下文的[月度分类对比示例](#复制即跑的双月对比示例)或[截至日期的支出变化示例](#复制即跑的支出变化示例)，在临时账本中查看分类变化。

## 本地启动与交易模板

在本机启动网页后，打开 <http://127.0.0.1:8000>；按 `Ctrl+C` 停止服务。命令行和网页共用同一份本地 SQLite 账本。下面使用临时数据库演示交易模板，不会读取或修改个人账本；金额为负数表示支出：

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/pocket-ledger-templates-XXXXXX.sqlite3")"
pocket-ledger transaction template save "咖啡" \
  --description "咖啡" --amount -4.50 --category 餐饮 --db "$demo_db"
pocket-ledger transaction template list --db "$demo_db"
```

不带 `--yes` 时会先预览拟记录的交易；交互终端会继续询问是否确认，非交互调用则不会入账。下面用 `</dev/null` 演示取消预览，再显式确认入账：

```bash
pocket-ledger transaction template use 1 --db "$demo_db" </dev/null
pocket-ledger transaction list --db "$demo_db"
pocket-ledger transaction template use 1 --yes --db "$demo_db"
pocket-ledger transaction list --db "$demo_db"
```

上例使用 `list` 显示的模板编号 `1`；确认后，交易列表中会出现一笔 4.50 元的咖啡支出。

使用模板时也可为本次交易单独覆盖日期和金额，未覆盖的字段继续使用模板内容。先预览，再添加 `--yes` 确认；这不会修改模板本身：

```bash
pocket-ledger transaction template use 1 --date 2026-12-16 --amount -5.00 --db "$demo_db" </dev/null
pocket-ledger transaction template use 1 --date 2026-12-16 --amount -5.00 --yes --db "$demo_db"
pocket-ledger transaction list --db "$demo_db"
```

删除模板只会删除可复用的模板，不会删除已经确认入账的交易：

```bash
pocket-ledger transaction template delete 1 --db "$demo_db"
```

如需在网页中查看同一演示账本，请在保留 `$demo_db` 变量的同一终端运行 `pocket-ledger serve --db "$demo_db"`，然后打开 <http://127.0.0.1:8000>。运行交易模板 CLI 端到端冒烟流程（使用独立临时账本）：

```bash
python3 scripts/smoke_transaction_templates.py
```

验证使用交易模板时覆盖日期和金额，并确认生成的真实交易使用覆盖值：

```bash
python3 scripts/smoke_entry_templates.py
```

运行模板记账、两笔部分退款、全额退款与跨月统计的端到端冒烟流程，核对原消费金额不变、退款抵扣原消费月份、现金流归到账月份及新进程读取后的数据：

```bash
bash scripts/smoke_linked_refund.sh
```

## 交易小票和付款凭证

在首页“记录一笔收支”填写日期、说明、金额和分类时，可同时选择一张或多张本地图片；也可以先保存交易，再从本月交易列表进入详情添加图片或 PDF。交易创建后会出现在本月交易列表中，并标出附件数量。点击交易说明或附件入口打开详情，图片会显示为缩略图；点击缩略图可查看原图。可逐张删除不再需要的附件，删除附件不会删除交易。

网页接受常见图片和 PDF，单个文件最大 10 MiB。附件数据随交易保存在同一个本地 SQLite 账本中；关闭后重新启动网页并使用相同的数据库路径，凭证仍可查看。删除交易时，界面会明确提示该交易关联的附件也将一并删除。

例如，为隔离的演示账本录入交易并启动网页：

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本凭证-XXXXXX.sqlite3")"
pocket-ledger transaction add --date "$(date +%F)" --description "午餐" \
  --amount -68.50 --category 餐饮 --db "$demo_db"
pocket-ledger serve --db "$demo_db"
```

打开 <http://127.0.0.1:8000>，在交易列表中搜索“午餐”，打开该笔交易详情并添加小票图片或付款截图 PDF。也可以在新建交易时一次选择多张图片。重启网页服务后，继续使用同一账本数据库即可查看凭证。

在新交易表单中多选图片并保存，可验证新增交易时上传；在交易详情中可打开或逐张删除附件。以下精简冒烟测试会启动真实网页服务，在临时账本中新增交易、上传附件、经列表和详情查看，并检查附件读取和删除：

```bash
python3 -m unittest tests.test_receipt_attachments -v
```

## 年度收支汇总与报税核对

启动网页后，从顶部导航进入“年度报税清单”，也可以直接打开 <http://127.0.0.1:8000/annual-tax-summary>。页面选择年份后会显示收入、支出、到账退款、分类汇总和来源交易明细。选择分类或收支类型后，合计、分类汇总和明细会同步按筛选条件更新，点击“下载报税清单 CSV”即可导出当前结果。命令行使用 `pocket-ledger annual-summary`，`--year YYYY` 指定年度，省略时使用当前年。`--category` 和 `--kind income|expense` 可筛选，`--export 路径` 会把同一筛选结果导出为 CSV。命令行与网页读取同一份本地账本数据。

下面的示例在临时账本中录入工资、餐饮支出和交通支出，然后查看全年汇总，并导出餐饮支出清单。支出金额使用负数，收入使用正数：

```bash
annual_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本年度汇总-XXXXXX.sqlite3")"
pocket-ledger transaction add --date 2026-01-15 --description "工资" \
  --amount 8000 --category 工资 --db "$annual_db"
pocket-ledger transaction add --date 2026-02-03 --description "午餐" \
  --amount -68.50 --category 餐饮 --db "$annual_db"
pocket-ledger transaction add --date 2026-03-11 --description "地铁" \
  --amount -12 --category 交通 --db "$annual_db"

pocket-ledger annual-summary --year 2026 --db "$annual_db"
pocket-ledger annual-summary --year 2026 --kind expense --category 餐饮 \
  --export "${TMPDIR:-/tmp}/2026-餐饮支出.csv" --db "$annual_db"
pocket-ledger serve --db "$annual_db"
```

第一条汇总命令会列出全年收入 8,000.00 元、支出 80.50 元，以及工资、餐饮和交通分类金额；第二条命令按支出和餐饮分类筛选明细并导出 CSV。启动网页后可在“年度报税清单”页面选择年份及筛选条件，并查看相同账本中的汇总和交易记录。

可以用仓库提供的精简真实流程一次检查 CLI、网页导航、年度筛选、分类汇总和 CSV 内容。流程会在临时 SQLite 账本中录入跨年度收入与支出，结束后自动清理临时文件：

```bash
python3 scripts/smoke_annual_summary.py
```

收入和支出按交易日期归入年度，支出合计保留原始支出金额。到账退款按到账日期年份单列，不计为收入；分类中的退款抵扣归回原支出日期及分类。新登记的拆分消费退款会保存指定的分类分配；没有保存分类分配的历史退款按原拆分金额比例分摊，待退款不抵扣。CSV 保留来源交易编号及来源金额；拆分交易会按分类展开，核对原交易时请按编号辨认，避免把重复列出的来源总额相加。筛选条件应用于当前查看与导出的结果。转账和未确认的预计账单不计入收支。

导出的清单以已有交易记录为依据，供个人整理和核对使用，不会判断收入或支出的税务性质，也不是正式纳税申报或税务建议；申报前请按适用规定自行核实。

## 按商家查看实际消费

从账本首页的“商家汇总”入口打开商家列表，也可直接访问 <http://127.0.0.1:8000/merchants>。选择开始和结束日期后，页面会按交易说明中的商家名称汇总该范围内的支出笔数、实际支出及最近消费日期，并按实际支出从高到低排序。实际支出为原始支出减去已到账且已关联的退款；待退款和未关联退款不抵扣。退款归入原消费日期所在的筛选范围和月份，现金流仍按实际到账日期记录。导入账单时，向导识别的“商户”或 `merchant` 字段会作为交易说明；手动记账时，请在“说明”中填写商家名称，相同名称的交易会合并统计。

点击商家可查看该日期范围内的逐月消费趋势和交易明细。详情页可以继续查看该商家的账单；点击某笔交易则打开已有交易详情，可在那里修改交易信息。商家统计使用账本中的真实支出交易，不包含收入和未确认的预计账单。

下面在一个临时账本中录入三家商户的消费并启动网页：

```bash
merchant_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本商家汇总-XXXXXX.sqlite3")"
pocket-ledger transaction add --date 2026-12-01 --description "青禾超市" \
  --amount -128.50 --category 日用 --db "$merchant_db"
pocket-ledger transaction add --date 2026-12-08 --description "青禾超市" \
  --amount -36.00 --category 日用 --db "$merchant_db"
pocket-ledger transaction add --date 2026-12-05 --description "南街面馆" \
  --amount -42.00 --category 餐饮 --db "$merchant_db"
pocket-ledger transaction add --date 2026-12-10 --description "星河书店" \
  --amount -89.90 --category 购物 --db "$merchant_db"
pocket-ledger transaction refund 1 --amount 20.00 --date 2026-12-12 --yes --db "$merchant_db"
pocket-ledger serve --db "$merchant_db"
```

打开商家汇总并选择 2026 年 12 月，青禾超市应显示 2 笔、实际支出 144.50 元（原支出 164.50 元减去已到账退款 20 元）、最近消费日期为 2026-12-08；点击商家可查看按原消费月份抵扣退款后的趋势和交易明细。

## 核对疑似重复交易

只读报告按交易日期、去除商家名称首尾空白后的文本、币种和金额完全一致来分组候选；仅检查支出，不做近似日期、商家或金额的模糊匹配。候选组不是已确认的重复交易，报告不会自动删除记录，也不会改变收支或分类统计。该功能只读取本地账本，不调用外部服务。请逐组核对：网页报告会并列展示交易和来源信息，点击组内交易编号可打开原交易详情；命令行可用报告列出的编号运行 `pocket-ledger transaction detail <交易编号>` 查看原记录。

命令行报告：

```bash
pocket-ledger transaction duplicate-review
```

网页报告可从首页进入“重复交易人工核对”，也可直接访问 <http://127.0.0.1:8000/duplicate-review>。

下面用仓库样例在临时 SQLite 账本中准备核对数据：账单重复导入的同日咖啡消费会列为候选；同日不同金额、同日同商家但币种不同，以及单笔消费作为对照。先创建临时目录，再把尚不存在的账本文件交给 seed 脚本：

```bash
duplicate_review_dir="$(mktemp -d "${TMPDIR:-/tmp}/pocket-ledger-duplicate-review-XXXXXX")"
duplicate_review_db="$duplicate_review_dir/ledger.sqlite3"
POCKET_LEDGER_CLI="$(command -v pocket-ledger)" \
  python3 examples/duplicate_review/seed.py --db "$duplicate_review_db"
pocket-ledger transaction duplicate-review --db "$duplicate_review_db"
pocket-ledger transaction detail 1 --db "$duplicate_review_db"
pocket-ledger transaction detail 6 --db "$duplicate_review_db"
pocket-ledger serve --db "$duplicate_review_db"
```

报告应列出 2026-12-01 的两笔同日咖啡记录，并注明候选尚未确认且命令只读。CLI 可用编号 1 和 6 查看两笔原记录；保持网页服务运行后，打开 <http://127.0.0.1:8000/duplicate-review>，逐笔点击交易编号查看详情。也可在另一终端再次运行 `pocket-ledger transaction duplicate-review --db "$duplicate_review_db"`，确认核对前后报告一致。人工判断后如需更正，请到原交易详情中自行处理；候选报告本身不会执行删除或合并。

完成基础安装后，可在当前虚拟环境中安装真实浏览器冒烟依赖并运行端到端检查。检查会另建临时账本，通过正式 CLI 导入样例，启动本地网页并用 Chromium 逐笔打开候选原交易；需要当前环境已有 Playwright Chromium。脚本会在临时目录保存 CLI 输出、账本不变性核对、页面截图和原交易跳转记录：

```bash
python3 -m pip install '.[browser-smoke]'
python scripts/smoke_ledger_duplicate_review.py
```

## 识别月度重复扣款

命令行使用 `pocket-ledger transaction recurring-charges` 从全部历史真实支出中寻找重复扣款候选。

```bash
pocket-ledger transaction recurring-charges --month 2026-12
pocket-ledger transaction recurring-charges --month 2026-12 --json
```

候选需要满足交易说明去除首尾空白后完全相同、币种相同、单笔正数扣款金额相同，并在至少连续三个自然月出现。断开的月份会分成不同连续区间。同一月份的多笔同额交易会全部保留，月份数只计算一次。输出包括商家、币种、每笔金额、连续区间、月份数、最近扣款日期、原交易编号、日期、分类和金额。识别只纳入普通负支出，因此会排除收入、转账、退款、撤销类流水和已关联退款的原支出，包含部分到账退款和待退款原支出。

`--month YYYY-MM` 默认当前月，只改变目标月份的候选实际扣款汇总，候选识别始终遍历全部历史。汇总按原交易日期计算，并按币种分别列出。文本输出适合直接查看，`--json` 会返回 `month`、`min_months`、`candidates`、`monthly_totals_by_currency_cents` 和 `scope` 字段，候选内含 `transactions` 原交易明细。候选的 `amount_cents` 为每笔扣款的正数绝对值，`transactions.amount_cents` 保留原交易的负数金额，金额字段均以整数分表示。该命令以只读方式分析账本，候选仍需人工核对是否属于订阅或固定扣款。

网页首页的“月度重复扣款”入口对应 <http://127.0.0.1:8000/recurring-charges?month=2026-12>，接口为 <http://127.0.0.1:8000/api/recurring-charges?month=2026-12>。页面显示商家、币种、正数扣款金额、连续月份和原交易明细。点击交易编号可打开 `/transactions/<id>` 继续核对原记录。

下面的合成样例会写入连续扣款、同月重复、断月以及退款、收入和转账等对照数据。

```bash
recurring_charges_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本月度重复扣款-XXXXXX.sqlite3")"
python3 examples/recurring_charges/seed.py --db "$recurring_charges_db"
pocket-ledger transaction recurring-charges --month 2026-12 --db "$recurring_charges_db"
pocket-ledger transaction recurring-charges --month 2026-12 --json --db "$recurring_charges_db"
pocket-ledger serve --db "$recurring_charges_db"
```

样例的 2026 年 12 月候选实际扣款合计按币种分别列出 CNY 39.89 和 USD 9.99。启动网页后打开上面的月度重复扣款地址即可查看相同账本。

运行以下端到端冒烟流程可核对样例导入、候选识别、退款排除、连续月份和按币种汇总。指定独立输出目录后，脚本会保存实际 CLI 命令及 stdout/stderr、JSON 报告、HTTP API 响应、浏览器检查记录和截图；`browser-observations.json` 逐笔记录候选交易链接、目标详情 URL，以及详情页核对到的摘要、日期和分类。SQLite 样例账本只在临时目录创建，不会写入仓库。

```bash
python3 scripts/smoke_ledger_recurring_charges.py \
  --output-dir "${TMPDIR:-/tmp}/pocket-ledger-recurring-charges-evidence"
```

## 按月查看分类收支汇总

在命令行使用 `pocket-ledger transaction summary --month YYYY-MM` 查看指定月份的收入、支出和分类金额；省略 `--month` 时默认查看当前月份。也可通过 `--db` 指定账本：

```bash
pocket-ledger transaction summary --month 2026-12 --db "$demo_db"
```

结果会显示所选月份的现金流合计、按分类列出的收入和原始支出，以及退款抵扣、待退款和实际支出合计。没有交易时会提示“本月暂无交易”。命令只读账本，不会修改交易。

月份筛选按交易日期进行：普通收入、原始支出和到账退款现金流分别按其发生或到账日期统计；关联退款抵扣则归回原消费月份和分类，待退款不抵扣实际支出。拆分支出按拆分分类统计，转账不计入收支。输出会同时区分现金流与按原消费月份计算的实际消费，避免把跨月到账退款误认为当月消费减少。

要连续查看多个月的现金流，可指定结束月份和月份数：

```bash
pocket-ledger transaction cashflow --month 2026-09 --months 3 --db "$demo_db"
```

`--month` 是结束月份，默认当前月；`--months N` 表示向前连续统计 N 个月，区间包含起始月和结束月。例如上例以 2026 年 9 月为结束月，统计 2026 年 7 月至 9 月。即使某月没有交易，也会保留在结果和月份范围中。普通收入与支出按交易月份统计，退款按实际到账月份计入现金流。网页首页的月度现金流趋势也可按月浏览，展示所选月份及其前五个月的收支。

## 按月份、日期范围和分类导出交易 CSV

`pocket-ledger transaction export CSV_PATH` 会把逐笔交易写入 CSV。下面先创建一个临时账本并导出 2026 年 12 月的餐饮交易，复制到同一终端即可运行：

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本导出-XXXXXX.sqlite3")"
pocket-ledger transaction add --date 2026-12-01 --description "午餐" \
  --amount -28.50 --category 餐饮 --db "$demo_db"
pocket-ledger transaction export "${TMPDIR:-/tmp}/2026-12-餐饮.csv" \
  --month 2026-12 --category 餐饮 --db "$demo_db"
```

也可以只使用某一种筛选，或将分类与月份、日期范围组合：

```bash
# 按月份
pocket-ledger transaction export 2026-12.csv --month 2026-12 --db "$demo_db"

# 按日期范围，起止日期都包含在内
pocket-ledger transaction export 2026-12-01-to-12-31.csv \
  --from-date 2026-12-01 --to-date 2026-12-31 --db "$demo_db"

# 只按分类
pocket-ledger transaction export 餐饮.csv --category 餐饮 --db "$demo_db"

# 日期范围和分类同时筛选
pocket-ledger transaction export 2026-12-餐饮.csv \
  --from-date 2026-12-01 --to-date 2026-12-31 --category 餐饮 --db "$demo_db"
```

`--month YYYY-MM` 与 `--from-date`、`--to-date` 互斥。日期范围的两个参数须同时提供，格式为 `YYYY-MM-DD`，且开始日期不能晚于结束日期；两个边界都包含当天。`--category` 可单独使用，也可与月份或完整日期范围组合。至少须提供月份、完整日期范围或分类中的一种筛选条件。`--db` 指定账本，省略时使用默认账本；输出路径的父目录不存在时会自动创建。

CSV 使用 UTF-8 BOM 编码，表头及含义如下：

| 字段 | 含义 |
| --- | --- |
| `交易编号` | 账本中的交易编号。 |
| `日期` | 交易日期，格式为 `YYYY-MM-DD`。 |
| `摘要` | 交易说明或商户摘要。 |
| `分类` | 交易原有分类；拆分支出命中分类筛选时仍保留原交易分类。 |
| `收支类型` | `收入`、`支出`、`退款` 或 `待退款`。 |
| `金额（元）` | 保留两位小数；支出为负数，收入、退款和待退款为正数。 |
| `币种` | 该笔交易金额使用的币种代码。 |
| `账户` | 交易所属账户名称；未指定账户时为空。 |
| `备注` | 交易备注；没有备注时为空。 |

导出的 CSV 在逐笔交易明细后按币种附加合计行，每种币种各一行。合计行的“摘要”为“合计”，金额为该币种已导出交易金额的带符号总和；不同币种不会合并求和或相互换算。没有匹配记录时仍会生成表头和一行合计，金额为 0.00、币种留空；CLI 会显示“已导出 0 条交易明细”并提示“未找到符合筛选条件的交易”，导出行数只统计交易明细。导出只读取账本，不会修改交易。分类筛选沿用账目查询规则，拆分支出按拆分分类匹配，但每笔原交易仍只导出一行，保留完整原金额。

### 日期范围与分类筛选的可核对示例

下面的示例使用正式 `pocket-ledger` CLI 在临时账本中写入六笔账目，再从同一个账本导出。日期范围 `2026-05-01` 至 `2026-05-15` 两端都包含；分类筛选为 `餐饮`，因此会命中起始日、结束日和范围内的外币午餐，排除 `交通`、范围前和范围后的餐饮账目：

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本日期分类导出-XXXXXX.sqlite3")"
pocket-ledger transaction add --date 2026-05-01 --description "期初咖啡" \
  --amount -12.34 --category 餐饮 --note "筛选起始日" --currency CNY --db "$demo_db"
pocket-ledger transaction add --date 2026-05-15 --description "期末午餐" \
  --amount -28.00 --category 餐饮 --note "筛选结束日" --currency CNY --db "$demo_db"
pocket-ledger transaction add --date 2026-05-10 --description "日期内交通" \
  --amount -3.50 --category 交通 --currency CNY --db "$demo_db"
pocket-ledger transaction add --date 2026-05-12 --description "外币午餐" \
  --amount -10.00 --category 餐饮 --currency USD --db "$demo_db"
pocket-ledger transaction add --date 2026-04-30 --description "日期前餐饮" \
  --amount -8.00 --category 餐饮 --currency CNY --db "$demo_db"
pocket-ledger transaction add --date 2026-05-16 --description "日期后餐饮" \
  --amount -19.00 --category 餐饮 --currency CNY --db "$demo_db"

pocket-ledger transaction export /tmp/餐饮筛选.csv \
  --from-date 2026-05-01 --to-date 2026-05-15 --category 餐饮 --db "$demo_db"
```

导出命令的实际 CLI 提示如下，清楚显示日期两端和分类条件，以及命中的 3 条交易：

```text
已导出 3 条交易明细（日期：2026-05-01 至 2026-05-15；类别：餐饮）至 /tmp/餐饮筛选.csv
```

`/tmp/餐饮筛选.csv`（以下为去掉 UTF-8 BOM 后的 CSV 原文）为：

```csv
交易编号,日期,摘要,分类,收支类型,金额（元）,币种,账户,备注
2,2026-05-15,期末午餐,餐饮,支出,-28.00,CNY,,筛选结束日
4,2026-05-12,外币午餐,餐饮,支出,-10.00,USD,,
1,2026-05-01,期初咖啡,餐饮,支出,-12.34,CNY,,筛选起始日
,,合计,,,-40.34,CNY,,
,,合计,,,-10.00,USD,,
```

因此，`2026-05-01` 和 `2026-05-15` 的边界记录均保留，`交通` 分类以及日期范围外的三笔餐饮记录均被排除；CNY 和 USD 的合计分别为 `-40.34` 和 `-10.00`，不会跨币种相加。若筛选不存在的分类，仍会生成表头和零合计：

```bash
pocket-ledger transaction export /tmp/空结果.csv \
  --from-date 2026-05-01 --to-date 2026-05-15 --category 不存在的分类 --db "$demo_db"
```

```text
已导出 0 条交易明细（日期：2026-05-01 至 2026-05-15；类别：不存在的分类）至 /tmp/空结果.csv
未找到符合筛选条件的交易。
```

```csv
交易编号,日期,摘要,分类,收支类型,金额（元）,币种,账户,备注
,,合计,,,0.00,,,
```

CI 执行的日期范围与分类筛选冒烟命令是 `python scripts/smoke_transaction_csv_export.py`。该脚本会在临时账本中用同一组正式 CLI 命令写入上述六笔账目，并打印命令追踪、两次 CLI 输出和实际 CSV 原文，便于核对脚本与本节示例一致。脚本原有的筛选边界、分类集合、字段与 UTF-8 BOM、分币种合计、空结果以及账本只读快照断言均保留并通过；本次仅增加证据输出，没有删除或弱化断言。

## 按关键词批量归类未分类交易

可通过网页首页或 `pocket-ledger transaction categorize-batch` 整理**已经入账**、当前分类为“未分类”的交易：先按摘要关键词及可选日期范围生成只读预览，核对后再显式确认，统一归入已有分类。这不是 CSV 导入预览中的逐行编辑，不会重新导入交易，也不会新增自动分类规则。

关键词必填且不能全为空白，按摘要中的连续文字匹配，忽略英文字母大小写，不搜索备注；前后空白会去除。日期格式为 `YYYY-MM-DD`，开始和结束日期均含当天，可只设一端，也可都不设；两端都设置时，开始日期不能晚于结束日期。筛选只以交易本身的当前分类为准，不会覆盖已经归入其他分类的交易，也不会改写拆分明细。确认只更新匹配交易的分类，金额、日期、摘要、账户和备注保持不变。

目标分类必须已在账本的交易、拆分明细、预算或自动分类规则中使用；不能是空白、“未分类”或尚未被账本数据引用的新分类。任一来源中已存在即可，本功能不负责创建分类。预览和取消都不会修改交易。

下面使用独立临时账本演示；先录入一笔已有“餐饮”分类的示例交易，再录入两笔未分类交易。金额为负数表示支出，未指定币种时默认为 CNY：

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本批量归类-XXXXXX.sqlite3")"
pocket-ledger transaction add --date 2026-12-01 --description "已有分类示例" \
  --amount -28.00 --category 餐饮 --db "$demo_db"
pocket-ledger transaction add --date 2026-12-02 --description "青禾餐厅午餐" \
  --amount -68.50 --category 未分类 --db "$demo_db"
pocket-ledger transaction add --date 2026-12-03 --description "青禾餐厅晚餐" \
  --amount -12.00 --currency USD --category 未分类 --db "$demo_db"

pocket-ledger transaction categorize-batch --keyword "青禾餐厅" \
  --from-date 2026-12-01 --to-date 2026-12-31 --db "$demo_db"
```

检查预览中的交易日期、摘要、金额和匹配笔数；上例匹配 2 笔，合计分别为 CNY -68.50 和 USD -12.00。金额始终按币种分别列出，不会把不同币种相加，也不会进行汇率换算。初次运行不带 `--confirm` 时只生成预览及令牌，即使提供 `--category` 也不会写入交易。

确认结果正确后，从输出复制预览令牌，使用**相同账本、关键词和日期范围**，附上 `--confirm`、目标 `--category` 以及 `--preview-token`；将下面的占位文字替换为实际令牌：

```bash
pocket-ledger transaction categorize-batch --keyword "青禾餐厅" \
  --from-date 2026-12-01 --to-date 2026-12-31 \
  --confirm --category 餐饮 --preview-token "粘贴上次预览输出的令牌" \
  --db "$demo_db"
```

确认时缺少分类或令牌会报错；`--preview-token` 只能与 `--confirm` 一起使用。不执行确认命令即可放弃 CLI 预览；若只想处理部分结果，先缩小关键词或日期范围并重新预览。`--db` 可指定账本，省略时使用默认账本。

网页操作也采用相同的两步流程。可不执行上述 CLI 确认，改用 `pocket-ledger serve --db "$demo_db"` 启动同一演示账本，打开首页的“批量归类未分类交易”面板：

1. 输入“摘要关键词”和可选的“开始日期”“结束日期”，点击“预览交易”。这些日期独立于首页的月份选择；不填日期不会自动限制为当前月。
2. 核对匹配笔数、每笔日期、摘要、带币种金额，以及各币种分别列出的合计。修改关键词或日期会清除旧预览，需重新预览；没有匹配项时不能确认。
3. 不想继续时点击“取消预览”，账本不变；也可取消后修改筛选条件，再次预览。
4. 从“目标分类”下拉框选择已有分类，点击“确认批量归类”才会写入；成功后显示更新笔数并刷新交易与统计。没有选择目标分类时不能确认。

CLI 和网页在确认时都会重新核对预览。若预览后匹配范围内新增、删除或修改了交易，或交易已被其他操作归类，旧预览会失效，整批确认被拒绝，不会部分写入。CLI 应重新运行预览、检查最新结果并使用新令牌；网页会停用旧预览的确认操作，应重新点击“预览交易”、核对并确认，也可先取消旧预览，不要反复提交旧预览。

## 按月对比分类净支出

从首页导航进入“月份分类对比”，选择“基准月份”和“对比月份”，点击“开始对比”。默认比较上个自然月与当前月，结果按分类净支出差额降序排列，增加项优先。差额等于对比月净支出减去基准月净支出，变化率等于差额除以基准月净支出。基准月为零时，网页显示“—”，CLI 将新增消费标为“新增支出”。

点击分类可展开两个月的原始支出、退款抵扣与分类净贡献，再点击交易编号查看详情。只有一侧有净支出的分类也会列出，另一侧金额为零。两个月均无净支出时显示空结果，CLI 同时列出零额总计。对比查询只读账本。

### 复制即跑的双月对比示例

先按“安装与运行”安装主 CLI，然后在项目根目录的同一终端执行下面的命令。示例使用独立临时账本，合成账目保存在 `examples/month_comparison/transactions.csv`，初始化脚本还会关联退款并建立账户转账。

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/pocket-ledger-month-comparison-XXXXXX.sqlite3")"
bash examples/month_comparison/seed.sh "$demo_db"
pocket-ledger transaction compare-months --months 2026-01 2026-02 --db "$demo_db"
```

`--months` 后依次是基准月与对比月，上例即 `2026-01 → 2026-02`。金额单位为人民币元（CNY），主要结果如下。

| 分类 | 2026-01（基准） | 2026-02（对比） | 净支出差额 | 变化率 |
| --- | ---: | ---: | ---: | --- |
| 总计 | 1,080.00 | 1,150.00 | 增加 70.00 | 上升 6.5% |
| 娱乐 | 0.00 | 200.00 | 增加 200.00 | 新增支出 |
| 交通 | 120.00 | 250.00 | 增加 130.00 | 上升 108.3% |
| 日用 | 50.00 | 50.00 | 无变化 | 无变化 |
| 通讯 | 50.00 | 50.00 | 无变化 | 无变化 |
| 书籍 | 60.00 | 0.00 | 减少 60.00 | 下降 100.0% |
| 餐饮 | 800.00 | 600.00 | 减少 200.00 | 下降 25.0% |

其中 1 月的 90 元书籍消费在 2 月收到 30 元退款，抵扣后归入 1 月的书籍净支出为 60 元。示例中的 77 元账户转账独立记录。

可继续展开某个分类，或省略 `--months` 查看默认的上月与本月对比。

```bash
pocket-ledger transaction compare-months --months 2026-01 2026-02 \
  --category 书籍 --db "$demo_db"
pocket-ledger transaction compare-months --db "$demo_db"
pocket-ledger transaction compare-months --help
```

在同一终端启动网页，继续查看这个演示账本。

```bash
pocket-ledger serve --db "$demo_db"
```

打开 <http://127.0.0.1:8000/month-category-comparison>，将基准月份设为 `2026-01`、对比月份设为 `2026-02`，点击“开始对比”即可核对同一结果。按 `Ctrl+C` 停止服务。

### 金额与统计口径

- 金额以整数分存储，命令行 `--amount` 接受元金额，例如 `--amount -12.34` 表示 12.34 元支出。普通收入用正数、支出用负数，展示金额保留两位小数。未指定币种时默认为 CNY。
- 分类净支出按原消费月计算，等于原始支出减去已到账且关联原消费的退款。跨月到账退款归回原消费月份和分类抵扣一次，现金流按实际到账月记录。待退款单独展示，到账前不抵扣分类净支出。
- 拆分交易按保存的分类分摊计入，拆分退款按分类分配抵扣。未指定分类的支出归入“未分类”。普通收入与账户转账均排除在分类净支出之外。
- 月度对比要求单一币种，结果显示币种。遇到多币种会拒绝合计并提示使用单一币种账本。应用不进行汇率换算。
- 当前自然月会显示“数据读取截至 YYYY-MM-DD（自然月尚未结束）”，日期使用运行应用的本机日期，表示读取账本的时间。统计包含所选自然月的全部已记账记录，也包括该月内未来日期的记录。已结束月份标记为“已结束”，未来月份标记为“尚未开始”。

## 按截至日期查看支出变化

使用 `transaction spending-change --as-of YYYY-MM-DD`，对比截至指定日期的本月与上月同期。两个区间都含首尾日期；若上月没有对应日（例如对比 3 月 31 日），上月区间会截到该月最后一天。省略 `--as-of` 时使用运行机器的本地日期。该命令按分类净支出差额排列结果，并以“差额 ÷ 上期金额 × 100%”计算变化率；上期为零而本期大于零时显示“新增支出”，两期都没有支出的分类不列出。

本功能和上文按月选择完整自然月的 `compare-months` 用途不同：前者是可固定参考日的本月／上月同期变化；后者仍按两个完整自然月统计，包括自然月内所有已记账日期。两者都只读账本，不做汇率换算；`spending-change` 按币种分组展示，不跨币种合计，`compare-months` 仍要求单一币种。关联的已到账退款使用项目既有净支出口径，抵扣原消费所属月份和分类一次；待退款、未关联退款、收入和账户转账不抵扣净支出。与月度分类对比一样，已到账退款即使晚于 `--as-of` 日期到账，也仍按关联的原消费计算。

### 复制即跑的支出变化示例

先按“安装与运行”安装 CLI，再在项目根目录同一终端运行。示例在新临时账本中载入完全合成的 CNY 收支，种子脚本通过真实 CLI 登记消费、退款、账户与转账：

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/pocket-ledger-spending-change-XXXXXX.sqlite3")"
bash examples/spending_change/seed.sh "$demo_db"
pocket-ledger transaction spending-change --as-of 2026-05-31 --db "$demo_db"
```

详细输入账目和核对清单见 `examples/spending_change/README.md`。参考日为 2026-05-31，前一对比区间为 2026-04-01 至 2026-04-30，本期为 2026-05-01 至 2026-05-31；本月 CNY 净支出 500.00 元，对比上月的 400.00 元增加 100.00 元（上升 25.0%）。四月书籍 90.00 元支出于五月收到 20.00 元关联退款，抵扣原消费后四月书籍净支出为 70.00 元。五月的 10.00 元待退款、2000.00 元普通收入和 77.00 元账户转账不改变支出统计；三月和六月的边界外支出也不计入区间。

分类差额能显示从零起步的“新增支出”，而非无穷大百分比；例如示例中的购物从 0.00 元变为 70.00 元，娱乐从 0.00 元变为 60.00 元。两个币种如同时出现，会分别列出各自比较结果，不会合并金额或按汇率换算。

### 真实浏览器与命令行验收

在项目根目录安装浏览器可选依赖，并优先复用本机已有的、与 Playwright 版本匹配的 Chromium。以下命令沿用安装步骤中的 `$ledger_venv`；已设置 `PLAYWRIGHT_BROWSERS_PATH` 时保留原值，否则使用当前用户的 Playwright 缓存目录：

```bash
"$ledger_venv/bin/python" -m pip install '.[browser-smoke]'
export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-${XDG_CACHE_HOME:-$HOME/.cache}/ms-playwright}"
"$ledger_venv/bin/python" scripts/smoke_ledger_month_comparison.py \
  --output-dir /tmp/pocket-ledger-month-comparison-evidence
```

缓存中没有匹配的 Chromium 时，才需要下载一次：

```bash
"$ledger_venv/bin/python" -m playwright install chromium
```

Linux 缺少 Chromium 所需系统库时，可改用 `"$ledger_venv/bin/python" -m playwright install --with-deps chromium`。安装系统库需要相应权限。

脚本默认启动真实浏览器，并使用临时账本核对 CLI、页面、分类明细与退款口径。命令行日志和截图保存在指定的 `/tmp/pocket-ledger-month-comparison-evidence` 目录，实际文件名以脚本输出为准。

现有分类对比回归流程仍可独立运行。加上 `--browser` 可同时检查真实浏览器，命令沿用上面已安装浏览器依赖的环境。

```bash
"$ledger_venv/bin/python" scripts/smoke_category_month_comparison.py --browser
"$ledger_venv/bin/python" -m compileall -q pocket_ledger scripts
"$ledger_venv/bin/python" -m unittest discover -s tests -v
```

如需按现有 CI 流程隔离重跑 CLI、API 和真实浏览器检查，可使用恢复脚本，完整 CI 步骤见 `.github/workflows/ci.yml`。

```bash
"$ledger_venv/bin/python" scripts/smoke_ledger_ci_recovery.py
```

## 分类月预算

预算按“月份 + 分类”分别保存，可沿用交易中已有的分类，不需要另建分类表。在首页选择月份后，可在“预算进度”面板新增预算、编辑金额或删除预算；从首页顶栏的“分类预算”可打开独立预算页，也可直接访问 <http://127.0.0.1:8000/category-budgets>。预算页支持按月切换，页面只展示当前所选月份的预算与真实交易，并按分类显示预算、已花金额、剩余额度或超支金额；未设置预算但有支出的分类也会显示实际消费和“尚未设置预算”，方便发现后补设。若所选月份既没有预算也没有交易，页面会显示“还没有支出分类”，提示先记录一笔支出或直接输入分类名称预设预算。点击分类卡片内的“查看分类交易”，可在卡片中展开当前所选月份和分类的交易明细。提交交易或预算后，首页会重新计算并显示进度；在其他页面或命令行录入交易后，重新载入网页即可查看更新结果。达到预算的 80% 后显示接近预算提示，超过预算时显示超支金额。

首页“本月分类净消费”按分类展示所选月份的实际净支出；月度交易摘要 `pocket-ledger transaction summary --month YYYY-MM` 还会列出分类预算对比。摘要中有支出但未设置预算的分类仍会显示实际消费，并标注“未设置预算”；已设预算的分类会显示预算、实际消费和剩余或超支状态。可在首页预算表单设置或调整当月预算，也可用 `pocket-ledger budget set` 新增或保存、用 `pocket-ledger budget edit` 修改金额。

预算已用金额根据所选月份的真实分类消费计算。普通支出按交易分类计入；拆分交易按每项分摊金额计入对应分类。已到账且关联原消费的退款抵扣原消费月份的分类实际支出，即使退款在次月到账也不移到到账月份；现金流仍按实际到账日期记入到账月份。待退款不抵扣预算，收入和账户转账也不计入预算。剩余额度等于预算金额减去已用金额，超支时可以为负数。

展开的明细表逐笔列出该分类的支出、关联到账退款的分类分配和预算净贡献；退款列在原消费下，金额以负数显示，日期保留实际到账日。每笔支出和关联退款都可点击编号与说明，打开现有交易详情核对记录。跨月到账退款按原消费月份抵扣分类预算，待退款不抵扣；拆分支出按拆分项分类计入，拆分退款按已保存的分类分配抵扣，历史上未保存分类分配的退款按原拆分金额比例分摊。

运行真实浏览器验收，核对分类预算卡片内的逐笔交易明细、关联退款的净预算贡献及交易详情链接：

```bash
python3 scripts/smoke_budget_transaction_detail.py
```

新月份可复制上月已启用的分类预算，复制时只补入目标月份尚未设置的分类；目标月份已有预算（包括已停用的预算）不会被覆盖。预算可暂时停用或恢复：停用后该项不显示在预算进度中，但预算记录和交易都保留；恢复后会按该月现有交易重新计算进度。停用预算不等于删除预算。

### 复制即跑

`examples/monthly_budget/` 提供固定为 2026 年 12 月的合成脱敏交易。运行下面的命令会创建独立账本，导入日用、餐饮和交通三类支出，并设置对应的月预算：

```bash
python3 examples/monthly_budget/seed.py \
  --db "${TMPDIR:-/tmp}/pocket-ledger-monthly-budget.sqlite3" \
  --reset
```

输出中的日用会处于预算内，餐饮会显示接近预算，交通会显示超支 50 元。重复运行时保留 `--reset`，避免覆盖已有账本。月度预算冒烟命令如下：

```bash
python3 scripts/smoke_pocket_ledger_monthly_budget.py
```

命令行支持新增或保存、编辑、删除和按月查看预算。`pocket-ledger budget list --month YYYY-MM` 在该月没有预算时会显示“暂无分类预算”；`pocket-ledger transaction summary --month YYYY-MM` 在该月没有交易时会提示“本月暂无交易”。下面在 `mktemp` 创建的独立临时账本中走一遍可复制执行的路径：先为 2026 年 11 月设置交通预算，再设置 12 月餐饮预算、录入一笔真实支出并查看剩余额度。示例中的 `--db "$demo_db"` 会让命令行和网页共同使用这个临时账本，不会修改个人账本：

可用 `pocket-ledger budget list --month YYYY-MM` 单独查看预算，也可用 `pocket-ledger transaction summary --month YYYY-MM` 查看月度交易摘要与分类预算进度。`pocket-ledger overview --month YYYY-MM` 的月度固定支出概览也会列出该月分类预算进度。

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本预算-XXXXXX.sqlite3")"
pocket-ledger budget set --month 2026-11 --category 交通 --amount 100 --db "$demo_db"
pocket-ledger budget set --month 2026-12 --category 餐饮 --amount 300 --db "$demo_db"
pocket-ledger transaction add --date 2026-12-08 --description "午餐" \
  --amount -68.50 --category 餐饮 --db "$demo_db"
pocket-ledger budget list --month 2026-12 --db "$demo_db"
```

以下命令将 2026 年 11 月已启用的预算复制到 12 月，并演示停用与恢复单项预算。交通预算会被复制到 12 月，已有的餐饮预算不会被覆盖；可先用中文帮助查看预算子命令及参数：

```bash
pocket-ledger budget --help
pocket-ledger budget copy --help
pocket-ledger budget copy --month 2026-12 --db "$demo_db"
pocket-ledger budget deactivate --month 2026-12 --category 餐饮 --db "$demo_db"
pocket-ledger budget activate --month 2026-12 --category 餐饮 --db "$demo_db"
```

命令行会显示餐饮预算 300 元、已用 68.50 元、剩余 231.50 元和进度。若这笔 2026 年 12 月消费后来关联一笔 2027 年 1 月到账的 10 元退款，12 月已用金额会降为 58.50 元、剩余额度增至 241.50 元；这 10 元现金流记在 2027 年 1 月，1 月预算不会因它而抵扣。完成命令行示例后，可在当前终端运行 `pocket-ledger serve --db "$demo_db"` 启动网页服务；服务会占用终端，按 `Ctrl+C` 停止后再继续执行后续 CLI 命令。打开 <http://127.0.0.1:8000> 并选择 2026 年 12 月，首页“预算进度”面板会显示同一数据。网页与命令行共用 `$demo_db`；在网页录入交易后，月度概览会更新预算进度。命令行录入的交易也会计入预算，网页重新加载后即可查看。网页表单可编辑或删除预算，命令行也可执行相同操作：

可用以下冒烟脚本在临时账本中真实运行预算设置、记账、进度查询，并通过独立 CLI 进程核对预算和交易已持久化：

```bash
python3 scripts/smoke_monthly_category_budgets.py
```

也可运行精简的月预算实跑验收，在隔离账本中切换月份查看分类支出、剩余额度与超支提醒：

```bash
python scripts/smoke_monthly_budget.py
```

若只需核对 Pocket Ledger 正式模块入口，可运行更精简的月预算端到端冒烟。脚本会在临时账本中设置预算、录入两笔真实支出，并检查预算进度和超支提醒：

```bash
python3 scripts/smoke_pocket_ledger_monthly_budget.py
```

```bash
pocket-ledger budget edit --month 2026-12 --category 餐饮 --amount 100 --db "$demo_db"
pocket-ledger transaction add --date 2026-12-09 --description "晚餐" \
  --amount -50 --category 餐饮 --db "$demo_db"
pocket-ledger budget list --month 2026-12 --db "$demo_db"
pocket-ledger budget delete --month 2026-12 --category 餐饮 --db "$demo_db"
```

编辑并新增晚餐后，餐饮已用 118.50 元，预算 100 元，剩余额度为 -18.50 元，命令行会显示超支提醒。删除命令会移除该月该分类的预算，不会删除交易。省略 `--month` 时，新增、编辑、删除和查看操作都使用当前月份；切换首页月份或传入不同的 `--month YYYY-MM` 可查看其他月份各自保存的预算。`pocket-ledger budget --month YYYY-MM` 也可直接查看指定月份。预算和交易都保存在同一个 SQLite 账本中。停止网页服务后，再用同一数据库查看预算，可确认已保存的额度和实际支出仍在：

```bash
pocket-ledger budget list --month 2026-12 --db "$demo_db"
pocket-ledger serve --db "$demo_db"
```

## 储蓄目标与每月进度

打开首页的储蓄目标摘要可查看目标进度，选择目标可进入详情；也可从导航栏打开“储蓄目标”。创建目标时填写名称、目标金额和计划完成日期，并可选择关联账户。之后可编辑目标名称、金额、期限或关联账户。目标详情展示累计已存、完成比例、剩余金额和月度变化；首页摘要便于查看目标进展。

关联账户后，已存金额按该账户当前余额计算。录入归属该账户的真实交易，或在账户间转入、转出资金，账户余额变化会自动反映到目标进度和月度净变化中，不必再手工登记同一笔存入。账户的现有余额也会计入目标，所以建议为每个储蓄计划选择专用账户。未关联账户的目标可在详情中使用“记录存入”登记金额，并查看每月存入记录。

下面用临时账本创建储蓄账户并录入一笔真实交易，然后启动网页：

```bash
goal_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本储蓄目标-XXXXXX.sqlite3")"
pocket-ledger account add --name "旅行储蓄账户" --opening-balance 0 --db "$goal_db"
pocket-ledger transaction add --date "$(date +%F)" --description "存入旅行基金" \
  --amount 2500 --category 储蓄 --account 1 --db "$goal_db"
pocket-ledger serve --db "$goal_db"
```

打开 <http://127.0.0.1:8000/savings-goals>，创建“旅行基金”目标，填写目标金额 10,000 元、计划完成日期，并关联刚创建的“旅行储蓄账户”。页面应显示已存 2,500 元、剩余 7,500 元、完成 25%。首页的储蓄目标摘要也会显示目标进度。保持网页运行，在另一个终端向同一账户再录入一笔 1,500 元交易：

```bash
pocket-ledger transaction add --date "$(date +%F)" --description "继续存入旅行基金" \
  --amount 1500 --category 储蓄 --account 1 --db "$goal_db"
```

刷新目标页面后，进度会显示已存 4,000 元、剩余 6,000 元、完成 40%；目标详情的月度概览会显示当月净变化，以及月末累计已存金额、完成比例和剩余金额，只列出有交易、转账或手工存入的月份。达到计划后，可将目标标记为已完成，目标仍会留在列表中供查看。归档会将目标移出默认列表，可勾选“显示已归档目标”查看。删除会移除目标及其手工存入记录，关联账户和账本交易仍保留。账户关联可在编辑目标时调整，账户的全部当前余额都会计入目标。

运行精简的真实网页冒烟流程，可验证创建关联账户的目标、新增真实交易后的金额计算及重启后的数据持久化：

```bash
python3 scripts/smoke_savings_goals.py
```

## 按月查看每日收支

启动网页后，从首页进入“每日收支月历”，或直接打开 `/spending-calendar`。月历按自然月汇总每天的普通收入、到账退款、总支出和净额，并用支出颜色标出消费较集中的日期。每日净额 = 当日普通收入 + 当日到账退款 − 当日总支出；退款单独显示并按到账日期计入净额，已关联退款抵扣原消费仅用于消费统计。待退款会出现在对应日期的交易明细和交易笔数中，但不会计入现金流金额。使用月份选择框、前后月份按钮或“本月”按钮查看其他账期。无交易的日期保留在月历中；点击某天可查看当日交易明细，再点击交易名称或金额即可打开现有交易详情。交易拆分不会重复计数，固定账单的预计金额不会计入实际收支。

仓库中的示例账单覆盖 2026 年 11 月和 12 月，可直接用于浏览跨月数据：

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本月历-XXXXXX.sqlite3")"
pocket-ledger import examples/sample.csv --db "$demo_db"
pocket-ledger serve --db "$demo_db"
```

服务会持续占用当前终端；保持服务运行，在浏览器查看月历，并在另一个终端执行后续的 `curl` 请求。按 `Ctrl+C` 可停止服务。打开 <http://127.0.0.1:8000/spending-calendar>，在 2026 年 11 月和 12 月之间切换，观察每天的收入、支出和净额，点击有记录的日期查看明细，再点交易名称或金额打开交易详情。月度汇总与首页所选月份使用同一账本数据。点击“下载逐日汇总 CSV”可导出当前月份；文件按所选月的每个自然日提供汇总，并分别列出总支出、已关联退款、实际消费、收入、到账退款、净额和交易笔数。也可直接请求指定月份：

```bash
curl -o 2026-12-每日汇总.csv \
  "http://127.0.0.1:8000/spending-calendar.csv?month=2026-12"
```

运行日历 CLI/HTTP 端到端冒烟流程，可用真实 CLI 导入临时账本、启动网页服务，并核对不同月份的响应、每日收入与支出、退款和拆分的日汇总、交易详情地址，以及逐日汇总 CSV 的列名、完整自然日与合计。此入口通过 HTTP 请求验证，不会启动 Chromium 或点击浏览器下载按钮：

```bash
python3 scripts/smoke_cashflow_calendar.py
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

## 聚餐和旅行费用分摊

从首页进入“聚餐和旅行分摊”，或直接打开 `/shared-expenses`，新建一次活动并填写成员姓名即可；参与者无需注册。活动使用单一币种，可录入多笔垫付款，为每笔选择付款人和参与成员，再选择等额分摊或逐人指定金额。等额分摊精确到分，无法整除的余分按参与者顺序分配。活动账单保存在本地 SQLite 中，与个人交易、分类拆分和预算分开，不会改写个人账本。

三人聚餐时，小林先付餐费 486 元，小周先付停车费 36 元，两笔都由小林、小周和小陈等额分摊。每人应承担 174 元，小林净收 312 元，小周应付 138 元，小陈应付 174 元。结算建议为小周转给小林 138 元，小陈转给小林 174 元。

旅行示例中创建“周末旅行”，成员顺序为小林、小周、小陈、小赵，录入以下费用：

| 费用 | 垫付人 | 参与人和分摊 |
| --- | --- | --- |
| 住宿 301.00 元 | 小林 | 四人等额，每人 75.25 元 |
| 聚餐 100.00 元 | 小周 | 小林、小周、小陈等额，依次为 33.34、33.33、33.33 元 |
| 租车油费 85.50 元 | 小陈 | 四人等额，依次为 21.38、21.38、21.37、21.37 元 |

活动页按人显示已付、应付和净额：小林净收 171.03 元，小周应付 29.96 元，小陈应付 44.45 元，小赵应付 96.62 元，净额合计为零。结算建议为小周、小陈和小赵分别转给小林对应金额；转账后可逐笔标记已结清。可复制中文结算文本分享给成员。修改或删除垫付款后，分摊和结算建议会重新计算，已结清标记随旧建议清除。

也可以用精简的真实网页冒烟流程核对四人活动、无法整除的金额、改价重算、逐笔结清和重启后的活动状态：

```bash
python3 scripts/smoke_shared_expenses.py
```

脚本使用临时 SQLite 文件启动实际网页服务，确认活动数据写入独立的共享活动表；关闭并重新打开服务后，结清状态和分享文本仍保持一致，个人账本的交易数量与金额不变。

## 周期账单与未来收支

固定账单是可重复使用的周期模板，适合记录房租、订阅、保险等周期支出，也可安排工资等固定收入。网页和命令行共用同一份本地账本；未确认的安排只是预计收支，不会提前写入交易或影响分类预算。

在首页进入“固定账单”（`/bills`），选择新增并填写名称、每期金额、账户、分类、频率（每周、每月或每年）和下次到期日。保存后可在账单页按月查看到期日、金额、分类及待支付、即将到期、逾期、已支付或已跳过状态；首页也会列出未来三十天的安排。修改账单可编辑这些信息；暂停后不会继续出现在未来安排中，也不能确认生成，恢复后会按原周期继续。若只需取消一期，可跳过该账期，之后需要时再重开。

账单到期后，打开该期预览，核对或调整实际交易日期、金额、账户和分类，再明确确认入账。确认后只生成一笔关联该账期的真实交易：支出以支出交易记录，收入以收入交易记录，均会出现在交易列表和账单记录中；同一期不会重复入账。确认的支出按交易日期和分类计入对应月份的分类预算，尚未确认的预计金额不计入预算。

网页确认流程是：在 `/bills` 选择月份和账期，点击该期的“生成前核对”，修改实际日期、实付金额、账户或分类后点击“确认生成交易”。网页和命令行 `pocket-ledger bill generate` 使用同一套账期生成与防重复逻辑；命令行可用 `--date` 和 `--amount` 覆盖实际日期和金额，网页核对页还可调整账户和分类。确认前只显示预计项目，交易列表不会出现这笔账；确认后才会出现一笔关联账期的真实交易。如果同一账期已经确认或关联过交易，重复提交会被拒绝，并且不会再增加交易或重复占用预算。

命令行也可创建、查看、暂停、恢复和确认账单，例如：

`bill add` 使用 `--start-date` 指定首个账期日，可用 `--end-date` 设定最后一个账期日，并包含该日期对应的账期。省略 `--end-date` 时周期安排不设结束日；原有 `--next-due` 参数仍可作为 `--start-date` 的兼容别名。`bill edit 编号 --end-date 日期` 可调整最后一个账期日。

```bash
bill_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本账单-XXXXXX.sqlite3")"
today="$(date +%F)"
month="$(date +%Y-%m)"
pocket-ledger bill add --kind expense --name "房租" --amount 2500 \
  --category 房租 --cadence monthly --start-date "$today" --db "$bill_db"
pocket-ledger bill add --kind income --name "工资" --amount 12000 \
  --category 工资 --cadence monthly --start-date "$today" --db "$bill_db"
pocket-ledger bill list --db "$bill_db"
pocket-ledger bill month --month "$month" --db "$bill_db"
pocket-ledger transaction list --db "$bill_db"  # 确认前不会有预计账单交易
pocket-ledger bill generate 1 --date "$today" --amount 2550 --db "$bill_db"
pocket-ledger bill generate 2 --date "$today" --amount 11800 --db "$bill_db"
pocket-ledger bill month --month "$month" --db "$bill_db"
pocket-ledger transaction list --db "$bill_db"
pocket-ledger bill pause 1 --db "$bill_db"
pocket-ledger bill resume 1 --db "$bill_db"
pocket-ledger bill delete 1 --db "$bill_db"  # 删除模板，不会删除已生成的真实交易
```

用 `upcoming` 按指定起始日期和天数预览未来安排；日期范围包含起始日，输出逐笔列出预计日期、金额和状态，不会写入真实交易。列表还会保留未处理的当前逾期账期，以及此前最近一次跳过的账期，核对时请留意日期与状态：

```bash
pocket-ledger upcoming --from-date "$today" --days 150 --db "$bill_db"
```

上例中的 `bill 1` 是固定支出、`bill 2` 是固定收入；`bill generate --amount` 填写实际发生金额（单位为元，固定支出和固定收入都填写正数），`--date` 填写实际交易日期，省略时才使用账期日期。确认前的 `bill month` 只会显示待支付预计金额，确认后会转为已支付实际金额；`transaction list` 只会显示已经确认的真实交易。`bill pause`（别名 `bill deactivate`）可停用账单，`bill resume`（别名 `bill activate`）可重新启用。

可用真实 CLI 和临时账本运行周期账单端到端冒烟，检查模板创建、查看与删除，指定实际交易日期生成，预览不写流水及确认后仅生成一笔交易：

```bash
python scripts/smoke_recurring_transactions.py
```

仓库还提供固定收支样例和更完整的周期账单冒烟流程。样例脚本会通过正式 CLI 创建一笔合成房租和一笔合成工资；目标账本必须不存在，只有在确认可以丢弃目标文件时才使用 `--reset` 重建。下面的 `TMPDIR` 只用于选择临时目录；未设置时使用 `/tmp`，不会改变应用默认账本位置：

```bash
recurring_dir="$(mktemp -d "${TMPDIR:-/tmp}/pocket-ledger-recurring-XXXXXX")"
recurring_db="$recurring_dir/ledger.sqlite3"
python3 examples/recurring_transactions/seed.py --db "$recurring_db"
pocket-ledger bill list --db "$recurring_db"
```

如需验证已经安装的 `pocket-ledger` 命令，可显式设置 `POCKET_LEDGER_CLI`；不设置时，样例脚本会使用当前 Python 环境中的 `pocket_ledger` 模块：

```bash
POCKET_LEDGER_CLI="$(command -v pocket-ledger)" \
  python3 examples/recurring_transactions/seed.py --db "$recurring_db" --reset
```

运行新的周期账单冒烟流程：

```bash
python3 scripts/smoke_pocket_ledger_recurring.py
```

该流程会在系统临时目录创建独立账本，依次检查样例准备、未来安排和月份补记预览不改变交易与账期，再检查 `--confirm` 写入两笔真实交易。它会核对预览前后的正式交易列表，并验证确认后再次预览仍只读、再次确认不会重复入账。流程结束时会自动清理临时账本；若要验证指定的已安装 CLI，也可以先设置 `POCKET_LEDGER_CLI` 再运行同一命令。

### 生成指定月份账目

1. 在“固定账单”（`/bills`）的“查看月份”中选择月份，点击“查看账单”，再点击该月份的“预览并补记”按钮。
2. 核对待生成账期的日期、金额、分类，以及待生成合计和收支小计。预览也会标出已支付和已跳过的账期，并显示已支付账期关联的交易编号。
3. 核对后点击“确认补记待补账期”，每个待生成账期会生成一笔真实交易。

每次只生成所选月份，新增交易仅计入该月份的实际收支汇总。需要生成多个月时，请逐月预览并确认。

账期以账单的首个付款日为起点，按模板当前的周期配置推算，包括编辑过下次付款日的账单。暂停的账单恢复后也可生成指定月份账目。交易日期取账期日期，金额、收支类型、分类和账户取自模板当前设置。

命令行使用 `pocket-ledger bill generate-month --month YYYY-MM` 预览指定月份；默认只读，不会写入交易。核对后追加 `--confirm` 才会为该月待生成的账期创建真实交易，并沿用账单模板当前设置的分类、金额、收支类型和账户，交易日期为账期日期。每次只处理一个月份，逐月预览并确认；旧命令 `bill backfill` 仍作为兼容别名可用。以下示例在独立临时账本中设置包含末期日期的周期安排，再预览并确认 2024 年 12 月和 2025 年 1 月。

不带 `--confirm` 的 `generate-month`、`bill month` 和 `upcoming` 都是只读操作：不会创建交易、账期付款关联或推进账单的下次日期。带上 `--confirm` 后，每个尚未处理的账期最多写入一笔关联的真实交易；历史月份补记不会改写账单当前的下次日期。已支付、已跳过或已经关联交易的账期会被跳过。对同一个月份再次确认时应显示生成 0 笔，不会重复占用预算。预览和确认应分开执行，核对输出无误后再执行带 `--confirm` 的命令。

```bash
generation_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本指定月份记账-XXXXXX.sqlite3")"
pocket-ledger bill add --kind expense --name "历史房租" --amount 2500 \
  --category 房租 --cadence monthly --start-date 2024-12-15 \
  --end-date 2025-01-15 --db "$generation_db"

# 预览 2024-12，只读，不会写入交易
pocket-ledger bill generate-month --month 2024-12 --db "$generation_db"
pocket-ledger transaction list --db "$generation_db"

# 明确确认后才生成 2024-12
pocket-ledger bill generate-month --month 2024-12 --confirm --db "$generation_db"

# 跨年生成时仍先预览，再确认 2025-01
pocket-ledger bill generate-month --month 2025-01 --db "$generation_db"
pocket-ledger bill generate-month --month 2025-01 --confirm --db "$generation_db"
pocket-ledger bill month --month 2024-12 --db "$generation_db"
pocket-ledger bill month --month 2025-01 --db "$generation_db"
pocket-ledger transaction list --db "$generation_db"
```

生成后，两个月的账期均显示已支付，交易列表中有两笔房租，日期分别为 2024-12-15 和 2025-01-15。对任一月份再次执行 `--confirm` 会显示生成 0 笔。

可用真实 CLI 和隔离的临时账本验证固定收支规则的创建、查看、暂停与恢复，以及指定月份预览、确认和重复确认不重复记账：

```bash
python scripts/smoke_recurring_entries.py
```

如需验证同一账期的重复保护，可在临时账本中把已确认账单的下次账期临时改回原日期后重试：

```bash
pocket-ledger bill edit 1 --next-due "$today" --db "$bill_db"
pocket-ledger bill generate 1 --date "$today" --amount 2550 --db "$bill_db"
```

第二条命令会以退出码 2 失败，并提示“这期账单已经生成或关联了实际交易”；再次查看 `pocket-ledger transaction list --db "$bill_db"`，该账期仍只有原来的一笔交易。实际使用中无需手动修改日期，网页或命令行在同一账期重复确认时都会执行相同的防重复检查。

`link_payment()` 中的 `BEGIN IMMEDIATE` 是一个有意的单行并发保护：此前该路径在读取账期、交易和既有付款记录后才写入，并发关联可能同时通过检查，再竞争插入 `bill_payments` 或推进 `next_due_date`。现在函数一开始取得 SQLite 写锁，检查、写入关联及推进下次到期日处于同一串行事务；后到请求会在前一事务提交后基于最新状态命中已有账期或交易的防重复校验，避免重复关联和不一致的下次账期。该行只收紧服务层事务边界，不改变 CLI、网页入口或正常单进程行为。

## 月度现金流预测

首页的“本月余额预测”会按所选月份逐日列出实际交易和计划账单，并显示月初余额、计划收入、计划支出及预计月末余额。预测从现有账本余额开始：汇总账户期初余额和所选月份之前的真实交易，再按日期应用本月真实交易及尚未支付、未跳过的周期账单。已支付账单只通过关联的真实交易计入一次；跳过或暂停的账单不作为计划收支。计划账单只是预测项目，不会写入交易记录或改写账本数据。

命令行可按月汇总未来多个月：`pocket-ledger forecast --months N [--month YYYY-MM] [--db PATH]`。`N` 为要预测的月份数；省略 `--month` 时从当前月开始。每月期初余额承接上月预测期末余额，并分别列出已入账的实际流入、流出和预计固定收入、支出。预测只读取账本，不会创建或修改交易。示例：

```bash
pocket-ledger forecast --months 6
```

单月逐日详情仍可用 `pocket-ledger forecast --month YYYY-MM [--db PATH]` 查看，输出月初余额、预计月末余额，以及每天的日初、日末余额、当日变动和实际或计划收支项目。下面以 2027 年 1 月为例，先录入一笔上月交易作为月初余额，再创建月租、工资、周付会员和年付保险账单：

```bash
forecast_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本现金流预测-XXXXXX")"
pocket-ledger transaction add --date 2026-12-31 --description "期初余额" \
  --amount 5000 --category 其他收入 --db "$forecast_db"
pocket-ledger bill add --kind expense --name "每月房租" --amount 3800 \
  --category 房租 --cadence monthly --next-due 2027-01-31 --db "$forecast_db"
pocket-ledger bill add --kind income --name "每月工资" --amount 12000 \
  --category 工资 --cadence monthly --next-due 2027-01-05 --db "$forecast_db"
pocket-ledger bill add --kind expense --name "每周会员" --amount 35 \
  --category 订阅 --cadence weekly --next-due 2027-01-04 --db "$forecast_db"
pocket-ledger bill add --kind expense --name "年度保险" --amount 1200 \
  --category 保险 --cadence yearly --next-due 2027-01-15 --db "$forecast_db"
pocket-ledger forecast --month 2027-01 --db "$forecast_db"
```

预测的月初余额为 5,000 元；1 月 4 日会员费计入后为 4,965 元，1 月 5 日工资计入后为 16,965 元，月底预计余额为 11,860 元。网页启动后选择 2027 年 1 月，也可在首页的逐日表核对每笔项目和每日余额。确认房租付款后再查看预测，计划房租会由关联的实际交易替代；例如按 3,850 元实付时，实际交易只在付款日期出现一次，预计月末余额变为 11,810 元：

```bash
pocket-ledger bill generate 1 --date 2027-01-03 --amount 3850 --db "$forecast_db"
pocket-ledger forecast --month 2027-01 --db "$forecast_db"
pocket-ledger serve --db "$forecast_db"
```

CLI 的 `forecast` 命令和首页共用账本；服务端也提供 `GET /api/cashflow-forecast?month=YYYY-MM` 逐日数据。修改账单金额或周期后重新打开该月预测即可核对变化。


## 银行或支付平台 CSV 导入

从首页的“导入银行账单”入口或直接打开 `/import-transactions`。选择银行或支付平台导出的 CSV 后，向导会识别常见编码（包括 UTF-8、UTF-16 和 GB18030），并尝试根据表头自动匹配字段。原始 CSV 只会被读取，不会被改写。

导入前逐项检查日期、金额和商户或摘要字段，选择本次交易归属的账户；也可映射文件中的账户名称列。分类和备注列均可选，网页字段映射可手动选择备注列或不读取备注；没有分类时会显示为“未分类”，已有关键词分类规则也会在预览中体现。选择与文件一致的日期格式，尤其要核对 `DD/MM/YYYY` 与 `MM/DD/YYYY`，避免把日、月看反。金额以负数表示支出时保留正负；文件以正数表示支出时，选择“支出为正”以转换方向。

逐行预览会显示日期、金额、商户、最终分类、备注、账本中或文件内的重复记录，以及无法导入的行。在预览表中可以直接修改每一行的分类和备注，确认后再批量入账；若返回修改字段映射，需重新生成预览后再确认。重复行会跳过；日期或金额错误的行不会入账，可在结果页下载含错误原因的失败行 CSV，修正后再导入。保存常用映射后，下次导入相同格式的文件即可复用。

预览和修改分类、备注都不会新增交易；发现文件、账户或金额方向选错时，可点击“取消导入”，已有交易、账户余额和统计保持原样。确认导入后，结果页会显示新增、重复、失败的数量与本次批次编号。

必需字段是日期、金额、商户或摘要；分类和备注列可选。日期应能解析为日期，金额支持小数和常见千位分隔符，精确到分；文件必须是带表头的 CSV。命令行也可以先预览，再明确确认写入：

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本导入-XXXXXX.sqlite3")"
pocket-ledger import examples/import_transactions.csv \
  --map-date 账单日期 --map-amount 收支数额 \
  --map-description 收款方或商户 --map-category 自定义分类 \
  --preview-only --db "$demo_db"
pocket-ledger import examples/import_transactions.csv \
  --map-date 账单日期 --map-amount 收支数额 \
  --map-description 收款方或商户 --map-category 自定义分类 \
  --failed-rows "${TMPDIR:-/tmp}/口袋账本导入失败行.csv" --yes --db "$demo_db"
# 再次导入同一文件：账本中已有的交易会自动跳过
pocket-ledger import examples/import_transactions.csv \
  --map-date 账单日期 --map-amount 收支数额 \
  --map-description 收款方或商户 --map-category 自定义分类 \
  --yes --db "$demo_db"
pocket-ledger transaction list --db "$demo_db"
```

第一条命令只预览，不新增交易；第二条命令会导入 4 笔有效交易，并将日期无效的示例行写入失败行 CSV；第三次运行会跳过这 4 笔已导入交易。`transaction list` 可核对写入的日期、商户、金额和分类。`--yes` 用于确认命令行写入；省略时会在交互终端询问确认，回答否即可取消，脚本或管道中则不会写入。`--failed-rows` 指定失败行导出路径，`--map-note 备注列名` 可单独映射备注，`--account 账户编号` 可指定统一归属账户（先用 `pocket-ledger account list --db "$demo_db"` 查看编号）。网页预览页支持逐行修改分类和备注。

若确实需要把预览标记为疑似重复的记录也写入，可在单独账本中先导入一次，再用 `--include-duplicates` 重导；这不会改变上面 `$demo_db` 中用于核对统计的示例数据：

```bash
duplicate_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本重复导入-XXXXXX.sqlite3")"
pocket-ledger import examples/import_transactions.csv \
  --map-date 账单日期 --map-amount 收支数额 \
  --map-description 收款方或商户 --map-category 自定义分类 \
  --yes --db "$duplicate_db"
pocket-ledger import examples/import_transactions.csv \
  --map-date 账单日期 --map-amount 收支数额 \
  --map-description 收款方或商户 --map-category 自定义分类 \
  --include-duplicates --yes --db "$duplicate_db"
```

第二次运行会将疑似重复的 4 笔交易也写入该账本。默认行为仍是跳过疑似重复记录。

启动网页后打开 <http://127.0.0.1:8000/import-transactions>，也可以使用同一个 `$demo_db` 完成上传和字段映射。导入结果会显示新增数、重复数、失败数和批次号；首页月度概览、交易列表与分类统计会立即反映导入数据。选择 2026 年 12 月后，首页应显示收入 8,600 元、支出 162.90 元，分类支出分别为餐饮 28.50 元、交通 6 元和购物 128.40 元。若导入了错误批次，可使用输出的批次号撤销整批新增记录；已经存在并被跳过的重复记录不会被删除：

```bash
pocket-ledger import --undo "批次号" --db "$demo_db"
```

也可以在网页导入完成页点击“撤销本次导入”。请先确认该批次号对应的导入记录；批次撤销会从账本删除该批次新增的交易，并同步更新相关月度和分类统计。

仓库还提供一份模拟银行卡流水格式的中文样例 [`examples/bank_statement_sample.csv`](examples/bank_statement_sample.csv)，包含交易日期、商户、带正负号的金额、账户、交易类型、分类和流水号，可用于检查自动识别与手动映射。样例中退款金额以负数导出，导入时会按“退款”类型归一为退款入账。先在演示账本中创建与样例一致的账户，再用 CLI 导入：

```bash
bank_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本银行流水-XXXXXX.sqlite3")"
pocket-ledger account add --name "演示银行卡" --opening-balance 0 --db "$bank_db"
pocket-ledger import examples/bank_statement_sample.csv \
  --map-date 交易日期 --map-amount '交易金额（元）' \
  --map-description 交易对方 --map-account 账户名称 --map-category 分类名称 \
  --date-format YYYY-MM-DD --failed-rows "${TMPDIR:-/tmp}/银行流水失败行.csv" \
  --yes --db "$bank_db"
pocket-ledger transaction list --db "$bank_db"
pocket-ledger transaction summary --month 2026-12 --db "$bank_db"
```

导入后应有 5 笔交易：收入 8,600 元、支出 162.90 元、退款 18 元、净额 8,455.10 元；分类支出为餐饮 28.50 元、交通 6 元和购物 128.40 元。退款保留为 18 元正数，并标记为退款类型。

在网页验证时，将 `$bank_db` 作为 `pocket-ledger serve --db "$bank_db"` 的账本打开 `/import-transactions`，上传同一文件并确认日期、金额、商户、账户和分类映射；交易类型会按“交易类型”列自动识别。再检查日期与金额预览后确认导入。切回首页选择 2026 年 12 月即可查看新增交易和更新后的月度统计。列名或日期格式不同时，可在预览前修改映射与格式选项；有无效数据时，网页结果页可下载失败行 CSV。

## 银行流水逐笔核对

打开首页的“银行流水核对”入口，或访问 <http://127.0.0.1:8000/statement-reconciliation>。选择账户和核对日期范围，上传银行 CSV，并映射日期、金额及交易说明列。预览会显示收支方向；核对按金额及默认前后 1 天的日期范围列出候选，同额但日期不同的记录可以调整天数后再确认关联。页面分别展示已匹配、流水独有和账本独有记录，也会提示疑似重复。匹配由用户手动确认或解除；疑似重复只作提示，不会自动删除。

流水独有的项目需要逐笔勾选并确认后，才会作为该账户的真实交易写入账本。未确认的项目不会写入；核对进度保存在本地账本中，刷新页面后可继续处理。此流程使用单独的核对会话，不会在上传 CSV 时直接修改交易。

下面的纯示例数据不包含真实账户或个人信息。先在新账本中录入已知交易，再导入相同账户的示例流水。咖啡是同日候选，地铁流水比账本日期晚两天，邻里超市消费尚未记入，文具与现有账本记录完全相同会提示疑似重复；书店交易只在账本中，便于检查“账本独有”列表：

```bash
reconcile_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本流水核对-XXXXXX.sqlite3")"
statement_csv="$(mktemp "${TMPDIR:-/tmp}/口袋账本示例流水-XXXXXX.csv")"
pocket-ledger account add --name "演示银行卡" --opening-balance 0 --db "$reconcile_db"
pocket-ledger transaction add --date 2026-12-02 --description "咖啡消费" \
  --amount -28.50 --category 餐饮 --account 1 --db "$reconcile_db"
pocket-ledger transaction add --date 2026-12-03 --description "地铁月卡" \
  --amount -6.00 --category 交通 --account 1 --db "$reconcile_db"
pocket-ledger transaction add --date 2026-12-04 --description "图书馆文具" \
  --amount -15.00 --category 学习 --account 1 --db "$reconcile_db"
pocket-ledger transaction add --date 2026-12-08 --description "本次账单未列出的书店" \
  --amount -17.00 --category 学习 --account 1 --db "$reconcile_db"
cat > "$statement_csv" <<'CSV'
交易日期,交易金额,交易说明
2026-12-02,-28.50,巷口咖啡
2026-12-05,-6.00,地铁通勤
2026-12-06,-35.60,邻里超市补记
2026-12-04,-15.00,图书馆文具
2026-12-07,-20.00,便利店待核
CSV
pocket-ledger serve --db "$reconcile_db"
```

打开核对页面，选择“演示银行卡”，日期范围设为 2026 年 12 月，映射“交易日期”“交易金额”和“交易说明”。将匹配日期范围调为 2 天，分别查看咖啡和地铁候选并手动确认；地铁候选与流水日期相差两天。邻里超市显示为流水独有，文具显示疑似重复并保留供人工判断，书店显示为账本独有。确认补记邻里超市后刷新页面，核对状态应保留；交易列表应新增该笔交易，未确认的便利店记录不应写入账本。


## 登记退款和待退款

本节示例中的账目名称、日期和金额均为虚构，仅用于演示。

购物付款仍按原始金额记作支出；在网页首页点击“记录一笔收支”，选择“支出”并填写付款金额和分类。命令行用 `transaction add` 记录同一笔消费，支出金额填负数，例如 `--amount -300`。收到退款后，在网页打开原消费详情登记；命令行用 `transaction refund 原消费编号`，退款金额填正数，`--date` 填实际到账日期。尚未到账的退款加 `--pending`。退款会新增关联原消费的退款记录，不会改写原支出；一笔消费可以分多次退款。若原消费已按分类拆分，命令行登记退款时须用可重复的 `--item '分类=金额'` 明确分配每个分类的退款金额；分配金额之和必须等于退款金额，每个分类的累计退款分配额不能超过该分类原拆分金额。原消费未拆分时不要使用 `--item`。非交互运行须加 `--yes` 确认。

原消费详情会列出原金额、每笔到账记录、待退款记录、已退款、实际支出和还可登记金额。命令行的 `transaction detail` 可传入原消费编号查看全部相关退款，也可传入某笔退款编号查看它关联的消费。登记或修改退款后，统计会立即更新。

下面用独立账本记录 2026 年 11 月的 300 元消费，分两次收到 80 元和 40 元退款，再记录 50 元待退款：

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本退款-XXXXXX.sqlite3")"
pocket-ledger transaction add --date 2026-11-28 --description "外套" \
  --amount -300 --category "服饰" --db "$demo_db"
pocket-ledger transaction refund 1 --amount 80 --date 2026-11-30 --db "$demo_db"
pocket-ledger transaction refund 1 --amount 40 --date 2026-12-03 --db "$demo_db"
pocket-ledger transaction refund 1 --amount 50 --date 2026-12-04 --pending --db "$demo_db"
pocket-ledger transaction detail 1 --db "$demo_db"
pocket-ledger transaction summary --month 2026-11 --db "$demo_db"
pocket-ledger transaction summary --month 2026-12 --db "$demo_db"
```

11 月的现金流支出为 300 元、到账退款为 80 元，净现金流为 -220 元；这笔消费归入“服饰”分类，消费统计原额 300 元、已退款 120 元、待退款 50 元，分类实际支出为 180 元。12 月现金流记录实际到账的 40 元退款，净现金流为 40 元；这 40 元仍抵扣 11 月“服饰”分类，不计入 12 月消费支出。待退款尚未到账，不进入任何月份的现金流，也不会提前降低 11 月分类实际支出。若待退款已到账，请用 `pocket-ledger transaction refund-edit 退款编号 --status received --date 实际到账日期 --db "$demo_db"` 更新原记录；不要重复登记一笔退款。

拆分消费退款须逐项指定分类分配，不能省略后让系统按比例猜测。下面在独立账本中记录 2026 年 11 月的 100 元消费，将其拆分为食品 60 元和日用品 40 元；12 月收到 15 元退款，其中 10 元抵扣食品、5 元抵扣日用品：

```bash
split_refund_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本拆分退款-XXXXXX.sqlite3")"
pocket-ledger transaction add --date 2026-11-28 --description "厨房用品" \
  --amount -100 --category "超市购物" --db "$split_refund_db"
pocket-ledger split-set 1 --item '食品=60.00' --item '日用品=40.00' \
  --yes --db "$split_refund_db"
pocket-ledger transaction refund 1 --amount 15 --date 2026-12-03 \
  --item '食品=10.00' --item '日用品=5.00' --yes --db "$split_refund_db"
pocket-ledger transaction detail 1 --db "$split_refund_db"
pocket-ledger transaction summary --month 2026-11 --db "$split_refund_db"
pocket-ledger transaction summary --month 2026-12 --db "$split_refund_db"
```

11 月的现金流仍记录 100 元支出，食品和日用品的分类实际支出分别为 50 元和 35 元。12 月现金流记录 15 元退款流入，但 12 月分类消费不增加；这笔退款按指定的 10 元和 5 元分配，抵扣回 11 月的食品与日用品分类。各 `--item` 必须使用原拆分中的分类，金额总和须与本次退款相同，且任何分类的累计退款不能超过该分类的原拆分金额；不满足时退款不会写入账本。

退款抵扣归原消费发生月份，现金流按退款实际到账月份计算，页面会标明跨月退款所关联的消费月份。普通收入与退款流入分别统计；待退款单独展示，既不算现金流入，也不计入已退款金额。每笔退款修改到账状态、日期或金额后，现金流、原消费月份和分类实际支出会随之重算。

## 整理待报销支出

商家退款是原消费的全部或部分退回，可用 `transaction refund` 关联原消费并抵减其实际支出；报销款则是另一笔收入，不是商家退款。报销 CLI 只跟踪已标记支出的回款，不提供报销申请或审批，也不会自动猜测关联。先录入支出并标记用途，报销到账后将已有普通收入关联到原支出；关联只用于跟踪，不会创建交易或抵减原支出。以下示例使用独立临时账本：

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本报销-XXXXXX.sqlite3")"
pocket-ledger transaction add --date 2026-12-08 --description "客户差旅火车票" \
  --amount -128.50 --category 交通 --db "$demo_db"
pocket-ledger transaction add --date 2026-12-12 --description "客户差旅报销到账" \
  --amount 128.50 --category 其他收入 --db "$demo_db"
pocket-ledger transaction reimbursement mark 1 --purpose "项目甲差旅" --db "$demo_db"
pocket-ledger transaction reimbursement pending --db "$demo_db"
pocket-ledger transaction summary --month 2026-12 --db "$demo_db"
pocket-ledger transaction reimbursement link 1 2 --db "$demo_db"
pocket-ledger transaction reimbursement export "$demo_db-reimbursements.csv" --db "$demo_db"
```

`reimbursement mark` 可重复执行以更新用途；`pending` 列出尚有待收余额的支出，`link` 只接受已有的正数普通收入，且同一收入不能重复关联、累计回款不能超过原支出。`export` 每笔报销支出导出一行，金额保留两位小数。报销款仍作为独立普通收入进入现金流，关联不会修改原支出；分类及会计、税务口径请按个人需要处理，软件不会替用户判断。可运行 `python3 -m unittest tests.test_reimbursement_cli -v` 验证报销命令、关联和 CSV 导出；退款冒烟脚本验证的是商家退款流程。

## 可选：导入退款 CSV 并关联原消费

日常退款直接在原消费详情中登记。若要整理已存在的退款 CSV，可在新建账本中打开退款关联页导入：

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/pocket-ledger-refunds-XXXXXX.sqlite3")"
pocket-ledger serve --db "$demo_db"
```

启动网页后打开 <http://127.0.0.1:8000/refund-links>，导入 [`examples/refund_example.csv`](examples/refund_example.csv)，再把“咖啡机部分退款”和次月到账的“咖啡机第二次退款”都关联到“咖啡机”消费。文件需包含 `date,description,category,kind,amount` 列，日期格式为 `YYYY-MM-DD`，金额用正数填写；`kind` 可填 `income`、`expense`、`refund`，也可填“收入”“支出”“退款”。示例中两笔退款共 500 元，关联后原消费实际支出为 700 元；退款现金流仍按到账月份记录，消费抵扣回到原消费月份。未关联的历史退款不会自动猜测原消费。

也可在命令行中按编号关联或解除关联已导入的退款；替换下面的编号为账本中的退款和原消费编号：

```bash
pocket-ledger transaction refund-link 退款编号 原消费编号 --db "$demo_db"
pocket-ledger transaction refund-unlink 退款编号 --db "$demo_db"
```

### 从退款 CSV 恢复关联

下面在独立临时账本中先记录一笔购物支出，再导入一笔退款并手动关联。CSV 的 `kind` 列标记为 `refund`；即使金额以负数导出，导入后也会按正数退款处理。空账本中原消费编号为 `1`，导入的退款编号为 `2`：

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/口袋账本退款恢复-XXXXXX.sqlite3")"
refund_csv="$(mktemp "${TMPDIR:-/tmp}/口袋账本退款-XXXXXX.csv")"
pocket-ledger transaction add --date 2026-11-28 --description "示例商城购物" \
  --amount -120.00 --category 日用 --db "$demo_db"
cat > "$refund_csv" <<'CSV'
date,description,category,kind,amount
2026-12-03,示例商城部分退款,日用,refund,-30.00
CSV
pocket-ledger import "$refund_csv" --yes --db "$demo_db"
pocket-ledger transaction list --db "$demo_db"
pocket-ledger transaction refund-link 2 1 --db "$demo_db"
pocket-ledger transaction detail 1 --db "$demo_db"
pocket-ledger transaction summary --month 2026-11 --db "$demo_db"
pocket-ledger transaction summary --month 2026-12 --db "$demo_db"
```

详情应显示原消费 120 元、已到账退款 30 元、实际支出 90 元；11 月消费统计抵扣 30 元，12 月现金流记录到账退款 30 元。自己的账本中请先用 `transaction list` 按说明和日期核对交易编号，再替换示例中的 `2` 和 `1`。若退款没有被识别为退款，检查 CSV 的 `kind`/“交易类型”列及其值；若关联到错误消费，可先用 `transaction refund-unlink 退款编号` 解除，再关联正确编号。不要对已导入的退款再次执行 `transaction refund`，以免重复登记；同一消费的已到账和待退款累计也不能超过原支出金额。

可运行退款 CSV 关联恢复冒烟入口及相关单元测试；设置 `POCKET_LEDGER_CLI` 后会使用已安装的真实命令行入口，并在独立目录验证新进程读取同一账本：

```bash
POCKET_LEDGER_CLI="$(command -v pocket-ledger)" \
  python3 scripts/smoke_linked_purchase_refund_recovery.py
python3 -m unittest tests.test_refund_links -v
python3 -m unittest tests.test_import_transactions -v
```

## 把一笔超市消费拆到多个分类

拆分只改变支出的分类归属，不会新增交易。下面在全新演示账本中记录一笔 128.60 元超市消费，再拆成食品 80.00 元和日用品 48.60 元。交易金额始终是原始的 128.60 元，账户余额只减少一次；月度现金流也仍将它作为一笔 128.60 元支出。

```bash
demo_db="$(mktemp "${TMPDIR:-/tmp}/pocket-ledger-splits-XXXXXX.sqlite3")"
demo_date="$(date +%F)"
demo_month="$(date +%Y-%m)"
pocket-ledger account add --name "日常账户" --opening-balance 500 --db "$demo_db"
pocket-ledger transaction add --date "$demo_date" --description "超市购物" \
  --amount -128.60 --category "超市购物" --account 1 --db "$demo_db"
pocket-ledger budget set --month "$demo_month" --category 食品 --amount 100 --db "$demo_db"
pocket-ledger budget set --month "$demo_month" --category 日用品 --amount 50 --db "$demo_db"
pocket-ledger transaction summary --month "$demo_month" --db "$demo_db"
pocket-ledger budget list --month "$demo_month" --db "$demo_db"
pocket-ledger split-set 1 \
  --item '食品=80.00:蔬菜、水果和牛奶' \
  --item '日用品=48.60:清洁用品' --db "$demo_db"
pocket-ledger splits 1 --db "$demo_db"
pocket-ledger transaction summary --month "$demo_month" --db "$demo_db"
pocket-ledger budget list --month "$demo_month" --db "$demo_db"
pocket-ledger transaction list --db "$demo_db"
pocket-ledger account list --db "$demo_db"
```

拆分前，月度摘要仍将 128.60 元计入原分类“超市购物”；食品和日用品预算的已用金额均为 0 元，余额分别为 100 元和 50 元。上面的 `split-set` 会先显示原金额、拆分项、合计和“合计－原支出”的差额，再等待确认；输入“确认”才会保存，其他输入会取消且账本不变。省略 `--yes` 可在人工检查预览后确认；自动化脚本可在确认金额正确后追加 `--yes`。

`splits` 显示两项合计 128.60 元，差额为 0.00 元；拆分后月度摘要按食品和日用品分别统计 80.00 元和 48.60 元，两个分类预算分别已用 80.00 元和 48.60 元（剩余 20.00 元和 1.40 元）。交易列表保留“超市购物”原交易的 128.60 元金额，账户余额为 371.40 元，现金流也只记录一笔 128.60 元支出。拆分至少包含两个分类，各项金额之和必须等于原支出；若总和不符，预览会显示差额并用中文报错，且不会写入账本；`split-set` 可再次提交新的分类和金额以修改拆分，`split-undo 1` 可删除拆分并恢复原分类。报销标记和回款关联仍针对原支出交易编号，不支持单独关联某个拆分项；关联回款也不会修改拆分金额或原支出。也可在网页核对本月分类统计：

```bash
pocket-ledger serve --db "$demo_db"
```

打开 <http://127.0.0.1:8000>，分类支出应分别为食品 80.00 元、日用品 48.60 元；本月支出仍为 128.60 元，账户余额仍为 371.40 元。网页新增交易时，在首页点击“记录一笔收支”，选择“支出”并填写原始总额，再点“按分类拆分”，逐行填写分类与分摊金额；表单会实时显示拆分合计，金额总和必须等于原始支出，保存后分类统计和预算随即更新。交易列表中的总额和账户余额仍按原交易计算一次。编辑已有交易时，在交易列表点击该笔交易的“详情”，即可查看各分类金额与待分配金额，修改分摊行后点“保存拆分”；也可以撤销拆分以恢复原分类。新登记的拆分消费退款按明确指定并保存的分类金额抵扣；没有保存分类分配的历史退款仍按原拆分金额比例分摊。退款现金流按实际到账月份记录，分类抵扣归原消费月份，不会额外创建消费或重复计入总额。

## 检查与验收

运行交易分类拆分端到端冒烟流程。该流程通过真实网页接口在临时 SQLite 账本中录入 120 元交易，拆分并修改各分类金额，核对月度分类统计、原始支出、账户余额和现金流，重启服务确认数据持久化，再撤销拆分验证分类恢复：

```bash
python3 scripts/smoke_transaction_splits.py
```

运行主 CLI 的拆分购物支出验收脚本。它使用已安装的 `pocket-ledger` 在临时账本中录入 128.60 元交易，预览并拆分到两个分类，验证差额不符时账本不变，并通过新 CLI 进程核对明细、预算、余额和月度统计：

```bash
python3 scripts/smoke_split_purchase.py
```

在安装项目并将命令行工具加入 `PATH` 后，运行主 CLI 的拆分交互冒烟流程。它使用临时账本核对未拆分预算、空输入取消、拆分与预算进度、修改拆分及撤销后的分类和预算恢复；也可通过 `POCKET_LEDGER_CLI` 指定已安装的 CLI 路径：

```bash
python3 scripts/smoke_split_expense.py
```

运行精简的拆分金额与账本口径测试：

```bash
python3 -m unittest tests.test_transaction_splits -v
```

在安装项目后的环境中运行账户与转账端到端冒烟流程。该流程使用临时 SQLite 账本，通过安装后的主 CLI 创建账户和转账，再启动真实网页检查账户与转账的创建、查看、修改、删除，核对余额、月度收支和分类预算；还会用含有未归属历史账目、退款关联和分类拆分的旧数据库验证原记录仍可查看：

```bash
python3 scripts/smoke_account_transfers.py
```

独立运行账户与转账 CLI 演示时，脚本会在给定的新路径创建账本并显示账户余额和转账记录：

```bash
bash examples/account_transfer_demo.sh "${TMPDIR:-/tmp}/account-transfer-demo.sqlite3"
```

也可通过 `pocket-ledger serve --db 路径` 在浏览器打开同一个演示账本，进入“账户与转账”页面继续查看和管理。

运行固定账单的真实命令行冒烟流程。流程使用临时账本，创建支出和收入账单，核对未来安排与月度预计金额，调整一期金额后确认生成真实交易，并验证同一期拒绝重复生成、暂停后不可生成：

```bash
python3 scripts/smoke_recurring_bills.py
```

运行固定账单历史月份补记的命令行冒烟流程。流程使用临时账本，先预览再确认跨年两个月，验证预览只读、已确认账期防重复、重启后仍可读取和两月分类汇总：

```bash
python3 scripts/smoke_recurring_month_backfill.py
```

固定收支生成与预算持久化的精简验收使用安装后的真实 CLI；每次命令都在独立子进程中打开同一个临时账本，因此也覆盖重新启动后的读取：

```bash
python3 -m venv "${TMPDIR:-/tmp}/venv"
"${TMPDIR:-/tmp}/venv/bin/python" -m pip install .
POCKET_LEDGER_CLI="${TMPDIR:-/tmp}/venv/bin/pocket-ledger" \
  python3 scripts/smoke_recurring_transactions.py
POCKET_LEDGER_CLI="${TMPDIR:-/tmp}/venv/bin/pocket-ledger" \
  python3 scripts/smoke_transaction_templates.py
```

两条脚本的断言结果分别是：临时账本创建固定支出后，`bill list`、`bill month`、`overview` 和 `upcoming` 展示当期预计收支且交易列表为空；首次 `bill generate` 只生成一笔对应真实交易并更新账单历史和预算；把下次账期改回原日期后再次确认退出码为 2，提示已生成或关联，交易总数及该支出仍各只有一笔。模板脚本则验证取消预览不入账，`--yes` 确认后新 CLI 进程仍能读到模板、交易详情、月度汇总和备注，删除模板不会删除已确认交易；脚本最后输出“重启持久化”通过。

运行本地 HTTP 冒烟流程，实际启动应用、导入示例、关联和解除退款、核对统计，并重启验证保存状态：

```bash
python3 scripts/smoke_refunds.py
```

运行银行 CSV 导入向导端到端冒烟流程。它使用 `examples/bank_statement_sample.csv` 和临时账本，检查字段映射与预览、5 笔交易导入、退款和账户归属、月度及分类统计、中文商户搜索、重复提示、失败行下载和批次撤销；原始样例文件不会被修改：

```bash
python3 scripts/smoke_import_transactions.py
```

运行真实 CLI 的 CSV 导入冒烟流程。脚本在 `$TMPDIR` 创建临时账单和 SQLite 账本，先验证仅预览不写入，再调整分类与备注映射后确认导入，并检查失败行导出、重复跳过及新 CLI 进程读取到的持久化交易：

```bash
python3 scripts/smoke_transaction_csv_import.py
```

运行未分类交易批量归类的独立冒烟验收入口。运行前需安装主 CLI、`browser-smoke` 额外依赖及与 Playwright 版本匹配的 Chromium；安装和复用已有浏览器缓存的方式见本节后文的真实浏览器验收说明：

```bash
python3 scripts/smoke_uncategorized_batch_assignment.py
```

验收应分别记录 CLI、接口及真实浏览器流程的实际输出、退出码和持久化检查结果；浏览器未运行时应明确标注，不能以普通 HTTP 请求或既有截图代替。本节提供复现命令，不代表本次已经执行或通过，实际结果以当次运行日志和产物为准。

运行银行流水核对真实网页冒烟流程。它先录入已知交易，再解析示例流水，检查收支金额、字段映射、同额异日候选、流水独有和账本独有分类、疑似重复提示及手动关联；确认补记单笔后重启服务，验证交易金额、账户和核对进度持久化，并检查未确认流水没有写入账本：

```bash
python3 scripts/smoke_statement_reconciliation.py
```

运行精简的分类月预算 CLI 端到端冒烟。脚本在 `$TMPDIR` 下创建隔离 SQLite 账本，使用正式 CLI 录入两笔真实支出、新增并修改月预算，再核对已用金额、剩余额度和超支提醒；不会改动个人账本：

```bash
python3 scripts/smoke_category_budgets.py
```

该流程会报告餐饮支出合计 115.00 元、预算更新至 100.00 元，剩余 -15.00 元并触发超支提醒。网页预算表单、分类交易明细及浏览器展示由 `scripts/smoke_category_budget.py` 的 API/Playwright 冒烟检查；拆分交易与跨月退款的分类预算口径由下方的月度分类对比冒烟检查。

运行月度分类预算对比冒烟测试。脚本使用临时 SQLite 账本，调用真实 CLI 设置和调整预算、录入支出，并通过网页 API 与月度摘要核对实际消费、剩余额度、超支和未设置预算的分类；已有 Playwright 与 Chromium 时可附加 `--browser` 检查首页展示：

```bash
python3 scripts/smoke_category_budget.py
# 可选：复用已安装的 Playwright Chromium，不会下载浏览器
PLAYWRIGHT_BROWSERS_PATH="${XDG_CACHE_HOME:-$HOME/.cache}/ms-playwright" python3 scripts/smoke_category_budget.py --browser
```

运行月度分类对比网页与命令行冒烟测试，验证分类对比、分类交易明细、拆分交易按分类计入，以及次月到账退款回到原消费月份和分类抵扣；流程同时确认空月份和只读行为：

```bash
python3 scripts/smoke_month_category_compare.py
```

运行精简的月度分类预算实跑冒烟测试。脚本在临时 SQLite 账本中启动真实网页服务，通过 HTTP API 写入预算和交易，再用命令行读取同一账本，核对指定月份的分类支出、剩余额度、超支状态以及跨月交易隔离：

```bash
python3 scripts/smoke_monthly_category_budget.py
```

运行分类月预算的精简单元测试，覆盖预算保存、真实交易计入、退款抵扣、月份复制以及停用/恢复等核心口径：

```bash
python3 -m unittest tests.test_budget_envelopes -v
```

运行主账本退款关联真实网页冒烟流程。它使用临时 SQLite 账本启动网页服务，录入 2026 年 11 月的 300 元消费，分两次登记 80 元和 40 元到账退款及 25 元待退款；重启后检查退款关系和待退款状态，修改退款金额后再核对现金流与实际支出。流程结束时会清理临时账本：

```bash
python3 scripts/smoke_refund_ledger.py
```

运行真实 Chromium 退款关联验收流程时，先在项目根目录创建干净虚拟环境，安装主包及 `browser-smoke` 可选依赖。该 extra 提供 Playwright Python 包，浏览器程序与系统共享库另行准备：

```bash
browser_venv="$(mktemp -d "${TMPDIR:-/tmp}/pocket-ledger-browser-XXXXXX")"
python3 -m venv "$browser_venv"
"$browser_venv/bin/python" -m pip install '.[browser-smoke]'
export PATH="$browser_venv/bin:$PATH"
```

仅在从未安装 Chromium 的冷机器上执行一次浏览器安装。Linux 可使用以下命令同时安装 Chromium 及所需系统库；系统包安装需要相应权限。其他支持的平台可用 `python -m playwright install chromium`，其中 `python` 应替换为同一个虚拟环境的解释器：

```bash
"$browser_venv/bin/python" -m playwright install --with-deps chromium
```

本机已有与该 Playwright 版本匹配的 Chromium 缓存时，不要重复下载安装，直接执行下面的验收入口。默认复用当前用户的浏览器缓存；缓存位于自定义目录时，先将 `PLAYWRIGHT_BROWSERS_PATH` 设为现有缓存目录，并保持运行用户一致：

```bash
"$browser_venv/bin/python" scripts/smoke_refund_browser.py
```

如需复现基础安装缺少 Playwright 的情况，可在另一个隔离环境只安装主包并运行同一入口。该命令预期因未安装 Playwright 而报错。

```bash
base_venv="$(mktemp -d "${TMPDIR:-/tmp}/pocket-ledger-base-XXXXXX")"
python3 -m venv "$base_venv"
"$base_venv/bin/python" -m pip install .
"$base_venv/bin/python" scripts/smoke_refund_browser.py
```

浏览器流程会启动实际网页服务，导入退款 CSV，关联、解除并重新关联退款，验证月度统计、全账本明细 CSV 下载和服务重启后的数据。退款页的 `/api/export.csv` 是全账本明细导出，不是月历的 `/spending-calendar.csv?month=YYYY-MM` 逐日汇总导出；仅运行退款浏览器入口不能代替月历下载验证。截图、页面和导出文件保存在 `artifacts/refunds/`，运行时会重建专用测试账本。这里只提供复现命令，不代表已执行或通过本次验收，既有材料也不能替代本次运行日志。

原有 CI 的完整步骤以 `.github/workflows/ci.yml` 为准；浏览器依赖单独安装，不应为了本地浏览器验收而删减、跳过或改写原工作流。以下保留常用的基础安装、编译、真实 CLI、退款冒烟及单元测试命令：

```bash
python3 -m venv "${TMPDIR:-/tmp}/venv"
"${TMPDIR:-/tmp}/venv/bin/python" -m pip install .
python3 -m compileall -q pocket_ledger scripts
"${TMPDIR:-/tmp}/venv/bin/python" -c 'from pathlib import Path; import pocket_ledger.import_transactions_ui as ui; assert all((Path(ui.__file__).parent / name).is_file() for name in ("index.html", "style.css", "app.js"))'
python3 scripts/smoke_import_transactions.py
PATH="${TMPDIR:-/tmp}/venv/bin:$PATH" \
  bash examples/account_transfer_demo.sh "${TMPDIR:-/tmp}/account-transfer-demo.sqlite3"
PATH="${TMPDIR:-/tmp}/venv/bin:$PATH" \
  "${TMPDIR:-/tmp}/venv/bin/python" scripts/smoke_account_transfers.py
python3 scripts/smoke_refunds.py
python3 scripts/smoke_refund_ledger.py
python3 scripts/smoke_transaction_splits.py
POCKET_LEDGER_CLI="${TMPDIR:-/tmp}/venv/bin/pocket-ledger" \
  python3 scripts/smoke_recurring_bills.py
POCKET_LEDGER_CLI="${TMPDIR:-/tmp}/venv/bin/pocket-ledger" \
  bash scripts/smoke_linked_refund.sh
python3 -m unittest discover -s tests -v
POCKET_LEDGER_CLI="${TMPDIR:-/tmp}/venv/bin/pocket-ledger" \
  python3 -m unittest discover -s tests -p 'test_smoke.py' -k test_cli_help_uses_simplified_chinese -v
```

这些命令在安装后的真实主 CLI 上运行账户转账演示及网页冒烟流程；在本地单独运行账户转账演示时，可传入任意 SQLite 文件路径。
