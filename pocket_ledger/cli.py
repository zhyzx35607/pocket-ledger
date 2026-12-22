"""固定账单、交易录入和退款的命令行注册与执行逻辑。"""

import argparse
import calendar
import json
import sys
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from pocket_ledger.account_transfers import Ledger as AccountLedger
from pocket_ledger import database
from pocket_ledger.category_budgets.service import monthly_progress
from pocket_ledger.month_category_comparison.service import (
    category_transactions,
    compare_months,
)
from pocket_ledger.merchant_summary import list_merchants, merchant_detail
from pocket_ledger.recurring_bills import Ledger
from pocket_ledger.store import Ledger as TransactionLedger
from pocket_ledger.transaction_splits import service as split_service

_CADENCE_LABEL = {"weekly": "每周", "monthly": "每月", "yearly": "每年"}


def _cents(value):
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError("金额请输入数字，例如 128.50") from exc
    if not amount.is_finite() or amount * 100 != (amount * 100).to_integral_value():
        raise argparse.ArgumentTypeError("金额最多保留两位小数")
    return int(amount * 100)


def _refund_allocation_argument(value):
    """解析退款分类分配项，金额单位为元。"""
    category, separator, raw_amount = value.partition("=")
    category = category.strip()
    if not separator or not category or not raw_amount.strip():
        raise argparse.ArgumentTypeError("退款分类分配须采用 分类=金额 格式")
    try:
        amount = Decimal(raw_amount.strip())
    except (InvalidOperation, ValueError) as exc:
        raise argparse.ArgumentTypeError("退款分类金额请输入数字，例如 食品=12.50") from exc
    if not amount.is_finite() or amount <= 0:
        raise argparse.ArgumentTypeError("退款分类金额须为大于零的金额")
    if amount * 100 != (amount * 100).to_integral_value():
        raise argparse.ArgumentTypeError("退款分类金额最多保留两位小数")
    return {"category": category, "amount_cents": int(amount * 100)}


def _money(amount_cents):
    """以整数分格式化金额，避免浮点除法造成精度误差。"""
    cents = int(amount_cents)
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}{cents // 100:,}.{cents % 100:02d} 元"


def _currency_money(amount_cents, currency):
    return f"{currency} {_money(amount_cents).removesuffix(' 元')}"


def _comparison_money(amount_cents, currency):
    if currency == "CNY":
        return _money(amount_cents)
    amount = _money(amount_cents).removesuffix(" 元")
    return f"{currency} {amount}" if currency else amount


def _comparison_delta(amount_cents, currency):
    amount_cents = int(amount_cents)
    if amount_cents > 0:
        return f"增加 {_comparison_money(amount_cents, currency)}"
    if amount_cents < 0:
        return f"减少 {_comparison_money(-amount_cents, currency)}"
    return "无变化"


def _comparison_change(previous_cents, current_cents):
    previous_cents = int(previous_cents)
    current_cents = int(current_cents)
    if previous_cents == 0:
        return "新增支出" if current_cents else "无变化"
    percentage = Decimal(current_cents - previous_cents) * 100 / previous_cents
    if percentage > 0:
        return f"上升 {percentage:.1f}%"
    if percentage < 0:
        return f"下降 {abs(percentage):.1f}%"
    return "无变化"


def _comparison_currency_groups(comparison):
    if "currencies" not in comparison:
        if (
            comparison.get("currency") is None
            and not comparison.get("base_total_cents")
            and not comparison.get("total_cents")
            and not comparison.get("categories")
        ):
            return []
        return [{
            "currency": comparison.get("currency"),
            "base_total_cents": comparison.get("base_total_cents", 0),
            "total_cents": comparison.get("total_cents", 0),
            "categories": comparison.get("categories", []),
        }]

    raw_groups = comparison["currencies"]
    if isinstance(raw_groups, dict):
        groups = []
        for currency, values in raw_groups.items():
            if isinstance(values, dict):
                group = dict(values)
                group.setdefault("currency", currency)
                groups.append(group)
    else:
        groups = [dict(group) for group in raw_groups if isinstance(group, dict)]

    return sorted(groups, key=lambda group: str(group.get("currency") or ""))


def _month_argument(value):
    if len(value) != 7 or value[4] != "-" or not value[:4].isdigit() or not value[5:].isdigit():
        raise argparse.ArgumentTypeError("月份须采用 YYYY-MM 格式")
    try:
        date(int(value[:4]), int(value[5:]), 1)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("月份须采用有效的 YYYY-MM 日期") from exc
    return value


def _positive_integer_argument(value):
    if not value.isascii() or not value.isdigit():
        raise argparse.ArgumentTypeError("月份数量须为正整数")
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("月份数量须为正整数") from exc
    if number <= 0:
        raise argparse.ArgumentTypeError("月份数量须为正整数")
    return number


def _months_ending_at(month: str, count: int) -> list[str]:
    year, month_number = map(int, month.split("-"))
    end_index = year * 12 + month_number - 1
    start_index = end_index - count + 1
    if start_index < 1000 * 12:
        raise ValueError("月份范围超出有效日期范围")
    months = []
    for month_index in range(start_index, end_index + 1):
        month_year, zero_based_month = divmod(month_index, 12)
        months.append(f"{month_year:04d}-{zero_based_month + 1:02d}")
    return months


def _year_argument(value):
    if len(value) != 4 or not value.isascii() or not value.isdigit():
        raise argparse.ArgumentTypeError("年份须采用 YYYY 格式")
    try:
        year = int(value)
        date(year, 1, 1)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError("年份须为有效的 YYYY 日期") from exc
    return year


def _date_argument(value):
    if len(value) != 10:
        raise argparse.ArgumentTypeError("日期须采用 YYYY-MM-DD 格式")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("日期须采用有效的 YYYY-MM-DD 日期") from exc
    if parsed.isoformat() != value:
        raise argparse.ArgumentTypeError("日期须采用 YYYY-MM-DD 格式")
    return value


def add_annual_summary_command(commands) -> None:
    """注册年度收支汇总及 CSV 导出命令。"""
    command = commands.add_parser("annual-summary", help="按年度查看收入、支出与分类明细")
    command.add_argument("--year", type=_year_argument, default=date.today().year, help="年份 YYYY，默认当前年")
    command.add_argument("--category", help="仅查看指定分类")
    command.add_argument("--kind", choices=("income", "expense"), help="仅查看收入或支出")
    command.add_argument("--export", type=Path, metavar="路径", help="将筛选结果导出为 CSV")
    _db_option(command)


def run_annual_summary_command(args, db_path: str | Path) -> int:
    """显示指定年度的真实交易汇总，并可导出同一筛选结果。"""
    from pocket_ledger.annual_tax_summary import build_annual_summary, export_annual_csv

    category = args.category.strip() if args.category is not None else None
    if category == "":
        raise ValueError("分类不能为空")
    summary = build_annual_summary(
        TransactionLedger(db_path), args.year, category=category, kind=args.kind
    )
    print(f"{summary['year']} 年收支汇总")
    if category:
        print(f"分类筛选：{category}")
    if args.kind:
        print(f"收支筛选：{'收入' if args.kind == 'income' else '支出'}")
    print(f"收入合计 {_money(summary['income_cents'])}｜支出合计 {_money(summary['expense_cents'])}")
    if "net_cents" in summary:
        print(
            f"到账退款 {_money(summary.get('refunds_cents', 0))}｜"
            f"净现金流 {_money(summary['net_cents'])}"
        )
    if "net_expense_cents" in summary:
        print(
            f"消费（归原消费年度）｜已退款 {_money(summary.get('linked_refund_cents', 0))}｜"
            f"待退款 {_money(summary.get('pending_refunds_cents', 0))}｜"
            f"实际消费 {_money(summary['net_expense_cents'])}"
        )
    print("分类汇总（退款归原消费年度）：")
    if summary["categories"]:
        for item in summary["categories"]:
            print(
                f"{item['category']}｜收入 {_money(item['income_cents'])}｜"
                f"支出 {_money(item['expense_cents'])}｜"
                f"已退款 {_money(item.get('refund_cents', 0))}｜"
                f"待退款 {_money(item.get('pending_refund_cents', 0))}｜"
                f"实际消费 {_money(item.get('net_expense_cents', item['expense_cents']))}"
            )
    else:
        print("暂无分类交易")
    print("交易明细：")
    kind_labels = {"income": "收入", "expense": "支出", "refund": "退款", "refund_pending": "待退款"}
    if summary["transactions"]:
        for item in summary["transactions"]:
            kind = item.get("kind")
            amount = abs(int(item["amount_cents"]))
            print(
                f"#{item['id']} {item['date']}｜{kind_labels.get(kind, kind or '交易')}｜"
                f"{item['description']}｜{_money(amount)}｜{item['category']}"
            )
    else:
        print("暂无交易")
    if args.export:
        export_annual_csv(summary, args.export)
        print(f"CSV 已导出：{args.export}")
    return 0


def _db_option(parser):
    parser.add_argument("--db", type=Path, help="账本 SQLite 文件；默认使用口袋账本数据库")


def add_import_command(commands, db_option):
    """注册带预览和字段映射的 CSV 交易导入命令。"""
    command = commands.add_parser(
        "import", help="预览并导入银行或支付平台 CSV 交易",
        description="先检查字段映射、金额、分类和重复行，确认后批量写入账本。",
        epilog="先预览：pocket-ledger import 账单.csv --preview-only；确认写入时改用 --yes。网页导入页可逐行修改分类和备注。",
    )
    command.add_argument("path", type=Path, nargs="?", help="CSV 文件路径（只读，不会修改原文件）")
    command.add_argument("--undo", metavar="批次编号", help="撤销指定 CSV 导入批次")
    db_option(command)
    command.add_argument("--map-date", help="日期列名；默认按常见表头自动识别")
    command.add_argument("--map-amount", help="金额列名；默认按常见表头自动识别")
    command.add_argument("--map-description", help="商户或摘要列名；默认按常见表头自动识别")
    command.add_argument("--map-category", help="分类列名；默认按常见表头自动识别")
    command.add_argument("--map-note", help="备注列名；可选，与商户或摘要分别保存")
    command.add_argument("--map-account", help="账户列名；单一账户可改用 --account 指定")
    command.add_argument("--mapping", metavar="名称", help="使用已保存的字段映射名称")
    command.add_argument("--save-mapping", metavar="名称", help="导入确认后保存本次字段映射")
    command.add_argument(
        "--amount-direction", choices=("signed", "expense_positive"),
        help="金额方向：signed 保留正负号；expense_positive 将正数支出转为负数",
    )
    command.add_argument("--encoding", metavar="编码", help="指定 CSV 编码；默认自动识别 UTF-8、UTF-16 或 GB18030")
    command.add_argument("--date-format", metavar="日期格式", default="auto", help="日期格式；默认自动识别，也可填写 YYYY-MM-DD、DD/MM/YYYY 等格式")
    command.add_argument(
        "--decimal-separator", metavar="小数符号", choices=(".", ","), default=".",
        help="小数分隔符：句点 . 或逗号 ,；默认句点",
    )
    command.add_argument(
        "--thousands-separator", metavar="千位符号", choices=(",", ".", "none"), default=",",
        help="千位分隔符：逗号 ,、句点 . 或 none（无）；默认逗号",
    )
    command.add_argument("--account", type=int, help="将 CSV 未提供账户的交易归入此账户编号；可先用 account list 查看")
    command.add_argument("--yes", action="store_true", help="按预览及重复项选项确认写入有效交易；脚本或管道运行时必须指定")
    command.add_argument("--preview-only", action="store_true", help="仅显示预览，不新增交易；此选项优先于 --yes")
    command.add_argument(
        "--include-duplicates", action="store_true",
        help="将预览标记为疑似重复的记录也写入；默认跳过疑似重复记录",
    )
    command.add_argument("--failed-rows", metavar="文件路径", type=Path, help="将失败行及错误说明写入指定 CSV 文件")


def add_recurring_commands(commands):
    """向现有口袋账本 CLI 注册真实交易与固定账单命令。"""
    transaction = commands.add_parser("transaction", aliases=["tx"], help="管理真实交易")
    actions = transaction.add_subparsers(dest="transaction_action", required=True)
    add_tx = actions.add_parser("add", help="记录一笔真实交易")
    add_tx.add_argument("--date", required=True, help="交易日期，例如 2026-12-08")
    add_tx.add_argument("--description", required=True, help="交易说明")
    add_tx.add_argument("--amount", required=True, type=_cents, help="金额；支出用负数、收入用正数，例如 -128.50")
    add_tx.add_argument("--category", default="未分类", help="交易分类，默认未分类")
    add_tx.add_argument("--currency", default="CNY", help="币种代码，默认 CNY")
    add_tx.add_argument("--note", default="", help="交易备注")
    add_tx.add_argument("--account", type=int, help="归属账户编号；省略时保留为未归属账目")
    _db_option(add_tx)
    categorize_batch_tx = actions.add_parser(
        "categorize-batch", help="预览并批量归类符合关键词的未分类交易",
        description="按交易说明字面匹配关键词，不自动建立规则；先生成只读预览，再使用预览令牌显式确认批量归类。",
    )
    categorize_batch_tx.add_argument("--keyword", required=True, help="按交易说明字面包含匹配的关键词（不区分大小写）")
    categorize_batch_tx.add_argument("--category", help="确认时应用的目标分类；预览时可省略")
    categorize_batch_tx.add_argument(
        "--from-date", type=_date_argument, metavar="YYYY-MM-DD", help="筛选开始日期（含当天）",
    )
    categorize_batch_tx.add_argument(
        "--to-date", type=_date_argument, metavar="YYYY-MM-DD", help="筛选结束日期（含当天）",
    )
    categorize_batch_tx.add_argument("--confirm", action="store_true", help="确认将预览中的交易批量归类")
    categorize_batch_tx.add_argument("--preview-token", help="确认时必须填写上次预览输出的令牌")
    _db_option(categorize_batch_tx)
    list_tx = actions.add_parser("list", help="查看真实交易")
    _db_option(list_tx)
    detail_tx = actions.add_parser("detail", help="查看原消费、到账退款与待退款明细")
    detail_tx.add_argument("id", type=int, metavar="交易编号", help="可填原消费或退款记录编号")
    _db_option(detail_tx)
    merchant_tx = actions.add_parser("merchant", help="按商家查看支出排行和退款详情")
    merchant_actions = merchant_tx.add_subparsers(dest="merchant_action", required=True)
    merchant_list = merchant_actions.add_parser("list", help="按净支出查看商家排行")
    merchant_list.add_argument("--from-date", help="原消费开始日期 YYYY-MM-DD，含当天")
    merchant_list.add_argument("--to-date", help="原消费结束日期 YYYY-MM-DD，含当天")
    _db_option(merchant_list)
    merchant_detail_parser = merchant_actions.add_parser("detail", help="查看商家月度趋势、消费及到账退款明细")
    merchant_detail_parser.add_argument("merchant", metavar="商家名称", help="交易摘要中的商家名称")
    merchant_detail_parser.add_argument("--from-date", help="原消费开始日期 YYYY-MM-DD，含当天")
    merchant_detail_parser.add_argument("--to-date", help="原消费结束日期 YYYY-MM-DD，含当天")
    _db_option(merchant_detail_parser)
    recurring_charges_tx = actions.add_parser(
        "recurring-charges", help="识别至少连续三个月的同商家同金额扣款候选",
        description=(
            "从历史真实支出中识别同商家、同币种、同金额且至少连续三个月发生的扣款候选，"
            "展示原交易和指定月份按币种汇总的实际支出。只读分析，候选需人工核对。"
        ),
    )
    recurring_charges_tx.add_argument(
        "--month", type=_month_argument, metavar="YYYY-MM",
        help="实际支出汇总月份，默认当前月。候选识别使用全部历史交易",
    )
    recurring_charges_tx.add_argument("--json", action="store_true", help="以 JSON 输出完整候选、原交易和月度汇总")
    _db_option(recurring_charges_tx)
    duplicate_review_tx = actions.add_parser(
        "duplicate-review", help="只读查看疑似重复交易候选",
        description="按账本交易查找疑似重复候选并列出原交易编号和来源；候选不是已确认重复，且不会修改账本。",
    )
    _db_option(duplicate_review_tx)
    refund_tx = actions.add_parser("refund", help="从一笔消费登记全部或部分退款")
    refund_tx.add_argument("expense_id", type=int, metavar="原消费编号", help="原消费交易编号")
    refund_tx.add_argument("--amount", required=True, type=_cents, help="退款金额（元），填写正数，例如 80.00")
    refund_tx.add_argument("--date", required=True, help="到账日期；待退款填写登记日期，例如 2026-12-08")
    refund_tx.add_argument("--description", default="", help="退款说明；省略时按原消费生成")
    refund_tx.add_argument("--pending", action="store_true", help="登记尚未到账的待退款，不计入现金流或抵扣实际支出")
    refund_tx.add_argument(
        "--item", action="append", type=_refund_allocation_argument, metavar="分类=金额",
        help="为拆分消费指定退款分类金额，可重复填写；金额单位为元",
    )
    refund_tx.add_argument(
        "--yes", action="store_true", help="显示预览并确认登记；非交互模式须指定"
    )
    _db_option(refund_tx)
    link_refund_tx = actions.add_parser("refund-link", help="将已导入的退款关联到原消费")
    link_refund_tx.add_argument("refund_id", type=int, metavar="退款编号", help="已导入的退款交易编号")
    link_refund_tx.add_argument("expense_id", type=int, metavar="原消费编号", help="原支出交易编号")
    _db_option(link_refund_tx)
    unlink_refund_tx = actions.add_parser("refund-unlink", help="解除已导入退款与原消费的关联")
    unlink_refund_tx.add_argument("refund_id", type=int, metavar="退款编号", help="退款交易编号")
    _db_option(unlink_refund_tx)
    reimbursement_tx = actions.add_parser("reimbursement", help="跟踪垫付支出的报销回款")
    reimbursement_actions = reimbursement_tx.add_subparsers(
        dest="reimbursement_action", required=True
    )
    mark_reimbursement = reimbursement_actions.add_parser("mark", help="标记一笔支出为可报销")
    mark_reimbursement.add_argument("expense_id", type=int, metavar="支出编号", help="原支出交易编号")
    mark_reimbursement.add_argument("--purpose", required=True, help="报销用途")
    _db_option(mark_reimbursement)
    reimbursement_pending = reimbursement_actions.add_parser("pending", help="查看尚未全部回款的报销支出")
    _db_option(reimbursement_pending)
    export_reimbursements = reimbursement_actions.add_parser("export", help="导出报销跟踪 CSV")
    export_reimbursements.add_argument("path", type=Path, metavar="CSV_PATH", help="CSV 导出路径")
    _db_option(export_reimbursements)
    link_reimbursement = reimbursement_actions.add_parser("link", help="关联已有普通收入作为报销回款")
    link_reimbursement.add_argument("expense_id", type=int, metavar="支出编号", help="已标记报销的支出交易编号")
    link_reimbursement.add_argument("income_id", type=int, metavar="收入编号", help="已有普通收入交易编号")
    _db_option(link_reimbursement)
    edit_refund = actions.add_parser("refund-edit", help="修改退款金额、日期、说明或到账状态")
    edit_refund.add_argument("id", type=int, metavar="退款编号", help="退款记录编号")
    edit_refund.add_argument("--amount", type=_cents, help="修改后的退款金额（元），填写正数")
    edit_refund.add_argument("--date", help="修改后的日期；确认到账时填写实际到账日期")
    edit_refund.add_argument("--description", help="修改后的退款说明")
    edit_refund.add_argument("--status", choices=("received", "pending"), help="received 已到账；pending 待退款")
    _db_option(edit_refund)
    summary_tx = actions.add_parser("summary", help="按月查看收支现金流、分类金额与实际消费")
    summary_tx.add_argument(
        "--month", type=_month_argument,
        help="月份 YYYY-MM，默认当前月；显示分类收支，现金流按发生日期，退款抵扣归原消费月份",
    )
    _db_option(summary_tx)
    cashflow_tx = actions.add_parser("cashflow", help="汇总连续月份的交易现金流")
    cashflow_tx.add_argument(
        "--month", type=_month_argument,
        help="结束月份 YYYY-MM，默认当前月",
    )
    cashflow_tx.add_argument(
        "--months", type=_positive_integer_argument, default=1,
        help="连续汇总月数，须为正整数；默认 1 个月，范围截至 --month",
    )
    _db_option(cashflow_tx)
    export_tx = actions.add_parser("export", help="按月份、日期范围或类别导出逐笔交易 CSV")
    export_tx.add_argument("path", type=Path, metavar="CSV_PATH", help="CSV 导出路径")
    month_filter = export_tx.add_mutually_exclusive_group()
    month_filter.add_argument("--month", type=_month_argument, metavar="YYYY-MM", help="要导出的交易月份")
    month_filter.add_argument("--from-date", type=_date_argument, metavar="YYYY-MM-DD", help="日期范围起始日（含当天，须与 --to-date 一起使用）")
    export_tx.add_argument("--to-date", type=_date_argument, metavar="YYYY-MM-DD", help="日期范围结束日（含当天，须与 --from-date 一起使用）")
    export_tx.add_argument("--category", help="仅导出指定类别；可与日期范围或月份组合")
    _db_option(export_tx)
    compare_months_tx = actions.add_parser(
        "compare-months",
        help="比较两个月的分类净支出差额，增加项优先",
        description=(
            "按原消费月份比较两个月各币种的分类净支出，差额为对比月减基准月，"
            "币种分别统计，分类按净支出差额降序排列（增加优先）。"
        ),
        epilog=(
            "已到账退款只按原消费月份抵扣一次，待退款不抵扣；明细显示实际到账日期。"
            "拆分交易按拆分分类计入，收入和账户转账排除。"
            "金额保留两位小数，各币种分开比较。"
            "按所选自然月全部已记账记录统计，当前月显示数据读取截至日期。"
            "基准月为零时显示新增支出或无变化。"
        ),
    )
    compare_months_tx.add_argument(
        "--months", nargs=2, type=_month_argument, metavar=("基准月", "对比月"),
        help="依次指定基准月和对比月 YYYY-MM；变化率以基准月为分母，默认上个自然月与当前月",
    )
    compare_months_tx.add_argument(
        "--category", metavar="分类", help="展开该分类两个月的账目，显示日期、金额及关联退款",
    )
    compare_months_tx.add_argument(
        "--currency", metavar="币种", help="仅筛选该币种的分类明细；须与 --category 一起使用",
    )
    _db_option(compare_months_tx)

    templates = actions.add_parser("template", help="管理真实交易模板")
    template_actions = templates.add_subparsers(dest="template_action", required=True)
    save_template = template_actions.add_parser("save", help="保存交易模板")
    save_template.add_argument("name", help="模板名称")
    save_template.add_argument("--description", required=True, help="交易说明")
    save_template.add_argument("--amount", required=True, type=_cents, help="金额；支出用负数、收入用正数")
    save_template.add_argument("--category", default="未分类", help="交易分类，默认未分类")
    save_template.add_argument("--note", default="", help="交易备注")
    save_template.add_argument("--account", type=int, help="归属账户编号")
    _db_option(save_template)
    list_templates = template_actions.add_parser("list", help="查看交易模板")
    _db_option(list_templates)
    use_template = template_actions.add_parser("use", help="预览并使用交易模板")
    use_template.add_argument("id", type=int, metavar="模板编号", help="要使用的模板编号")
    use_template.add_argument("--date", default=date.today().isoformat(), help="交易日期，默认今天")
    use_template.add_argument("--amount", type=_cents, help="本次交易金额；默认使用模板金额")
    use_template.add_argument("--yes", action="store_true", help="确认新增真实交易；非交互运行时必须指定")
    _db_option(use_template)
    delete_template = template_actions.add_parser("delete", help="删除交易模板，不影响真实交易")
    delete_template.add_argument("id", type=int, metavar="模板编号", help="要删除的模板编号")
    _db_option(delete_template)

    bill = commands.add_parser("bill", help="管理固定账单")
    bill_actions = bill.add_subparsers(dest="bill_action", required=True)
    add = bill_actions.add_parser(
        "add",
        help="新建固定账单或周期收支计划",
        description="固定账单按首次账期日和周期安排，可选设置最后一个账期日。",
        epilog=(
            "例如，pocket-ledger bill add --name 云盘订阅 --amount 25.00 "
            "--cadence monthly --start-date 2026-12-15 --end-date 2027-12-15。"
            "原有 --next-due 写法仍可用作 --start-date 的兼容别名。"
        ),
    )
    add.add_argument("--name", help="账单名称；从交易创建时可省略")
    add.add_argument("--amount", type=_cents, help="每期预计金额；从交易创建时可省略")
    add.add_argument("--cadence", choices=("weekly", "monthly", "yearly"), required=True,
                     help="周期：weekly 每周、monthly 每月、yearly 每年")
    add.add_argument(
        "--start-date", "--next-due", dest="next_due", required=True, type=_date_argument,
        metavar="首次账期日",
        help="首次账期日 YYYY-MM-DD；--next-due 为兼容别名",
    )
    add.add_argument(
        "--end-date", type=_date_argument, metavar="最后账期日",
        help="最后一个账期日 YYYY-MM-DD，包含该日期对应的账期；省略表示不设结束日",
    )
    add.add_argument("--kind", choices=("expense", "income"), help="收支类型，默认 expense")
    add.add_argument("--category", help="分类，默认按收支类型使用固定支出或固定收入")
    add.add_argument("--from-transaction", type=int, help="从已有交易复制名称和金额")
    _db_option(add)
    edit = bill_actions.add_parser("edit", help="修改固定账单或周期收支计划")
    edit.add_argument("id", type=int, metavar="账单编号", help="要修改的账单编号")
    edit.add_argument("--name", help="修改账单名称")
    edit.add_argument("--amount", type=_cents, help="修改每期预计金额（元）")
    edit.add_argument("--kind", choices=("expense", "income"), help="修改收支类型")
    edit.add_argument("--category", help="修改分类")
    edit.add_argument("--cadence", choices=("weekly", "monthly", "yearly"), help="修改周期")
    edit.add_argument(
        "--next-due", type=_date_argument, metavar="下次账期日",
        help="修改下次付款日 YYYY-MM-DD",
    )
    edit.add_argument(
        "--end-date", type=_date_argument, metavar="最后账期日",
        help="修改最后一个账期日 YYYY-MM-DD",
    )
    _db_option(edit)
    for action, aliases, help_text in (
        ("pause", ["deactivate"], "停用账单"),
        ("resume", ["activate"], "启用账单"),
        ("delete", [], "删除账单"),
    ):
        item = bill_actions.add_parser(action, aliases=aliases, help=help_text)
        item.add_argument("id", type=int)
        _db_option(item)
    skip = bill_actions.add_parser("skip", help="跳过固定账单的一期，不生成真实交易")
    skip.add_argument("id", type=int, help="账单编号")
    skip.add_argument("--occurrence-date", help="账期日期；默认使用账单下次付款日")
    _db_option(skip)
    reopen = bill_actions.add_parser("reopen", help="重开已跳过的一期账单")
    reopen.add_argument("id", type=int, help="账单编号")
    reopen.add_argument("--occurrence-date", required=True, help="要重开的账期日期")
    _db_option(reopen)
    for action, help_text in (("list", "查看固定账单"), ("history", "查看已关联的真实付款记录")):
        item = bill_actions.add_parser(action, help=help_text)
        _db_option(item)
    month = bill_actions.add_parser("month", help="查看指定月份账单及支付状态")
    month.add_argument("--month", type=_month_argument, help="月份 YYYY-MM，默认当前月")
    _db_option(month)
    generate_month = bill_actions.add_parser(
        "generate-month",
        aliases=["backfill"],
        help="预览或生成指定月份的固定收支账目",
        description=(
            "默认只预览指定月份的固定收支账期，不修改账本；加 --confirm 后才会为待生成账期创建真实交易。"
            "旧命令 backfill 仍可作为兼容别名使用。"
        ),
        epilog=(
            "预览：pocket-ledger bill generate-month --month 2025-01；"
            "确认生成：pocket-ledger bill generate-month --month 2025-01 --confirm。"
        ),
    )
    generate_month.add_argument(
        "--month", required=True, type=_month_argument, help="要预览或生成账目的月份 YYYY-MM"
    )
    generate_month.add_argument(
        "--confirm", action="store_true", help="按预览为待生成账期创建真实交易；默认仅预览"
    )
    _db_option(generate_month)
    link = bill_actions.add_parser("link", help="将真实交易关联为已支付")
    link.add_argument("id", type=int, help="账单编号")
    link.add_argument("transaction_id", type=int, help="真实交易编号")
    link.add_argument("--occurrence-date", help="对应账期；默认使用账单下次付款日")
    _db_option(link)
    generate = bill_actions.add_parser("generate", aliases=["pay"], help="确认支付并记入真实交易")
    generate.add_argument("id", type=int, help="账单编号")
    generate.add_argument("--date", help="交易日期；默认使用账期日期")
    generate.add_argument("--amount", type=_cents, help="实际金额（元）；默认使用预计金额")
    _db_option(generate)
    unlink = bill_actions.add_parser("unlink", help="解除账单与交易的关联")
    unlink.add_argument("id", type=int)
    unlink.add_argument("transaction_id", type=int, help="真实交易编号")
    _db_option(unlink)

    upcoming = commands.add_parser("upcoming", help="查看即将付款的固定账单")
    upcoming.add_argument("--days", type=int, default=30, help="未来天数，默认 30")
    upcoming.add_argument("--from-date", help="起始日期；默认今天，可用于查看指定日期起的安排")
    _db_option(upcoming)
    overview = commands.add_parser("overview", help="查看月度固定支出与分类预算概览")
    overview.add_argument("--month", type=_month_argument, help="月份 YYYY-MM，默认当前月")
    _db_option(overview)
    forecast = commands.add_parser(
        "forecast",
        help="查看单月逐日预测或多月现金流摘要",
        description=(
            "默认查看当前月逐日现金流预测；指定 --months N 时，按月输出从起始月开始的 N 个月摘要。"
        ),
    )
    forecast.add_argument("--month", type=_month_argument, help="月份 YYYY-MM，默认当前月")
    forecast.add_argument(
        "--months", type=_positive_integer_argument,
        help="按月输出摘要的连续月份数，须为正整数；配合 --month 指定起始月",
    )
    _db_option(forecast)


def add_budget_commands(commands):
    """向统一 CLI 注册分类月预算管理和进度查询。"""
    budget = commands.add_parser(
        "budget",
        help="管理分类月预算并查看进度",
        description=(
            "按真实交易查看分类月预算进度。已关联退款按原消费月份抵扣预算，"
            "现金流按退款实际到账月份统计；未确认的交易模板不占预算。"
        ),
        epilog=(
            "示例：pocket-ledger budget set --month 2025-05 --category 餐饮 --amount 2000；"
            "复制上月预算到 2025-05：pocket-ledger budget copy --month 2025-05。"
        ),
    )
    actions = budget.add_subparsers(dest="budget_action")
    for action, aliases, help_text, needs_amount in (
        ("set", ["create"], "新建或保存分类月预算", True),
        ("edit", [], "修改已有分类月预算", True),
        ("delete", ["remove"], "删除分类月预算", False),
        ("list", [], "查看指定月份的分类月预算", False),
        ("copy", [], "从上月复制分类月预算", False),
        ("deactivate", [], "停用分类月预算", False),
        ("activate", [], "启用分类月预算", False),
    ):
        command = actions.add_parser(action, aliases=aliases, help=help_text)
        command.add_argument(
            "--month", type=_month_argument, default=argparse.SUPPRESS,
            required=action in ("copy", "deactivate", "activate"),
            help=(
                "月份 YYYY-MM"
                if action in ("deactivate", "activate")
                else "目标月份 YYYY-MM；复制其上一个月的预算"
                if action == "copy"
                else "月份 YYYY-MM，默认当前月"
            ),
        )
        if action not in ("list", "copy"):
            command.add_argument("--category", required=True, help="预算分类")
        if needs_amount:
            command.add_argument("--amount", required=True, type=_cents, help="月预算金额")
        command.add_argument(
            "--db", type=Path, default=argparse.SUPPRESS,
            help="账本 SQLite 文件；默认使用口袋账本数据库",
        )
    # 保留原有的 `budget --month YYYY-MM` 查看方式。
    budget.add_argument("--month", type=_month_argument, help=argparse.SUPPRESS)
    _db_option(budget)


def run_import_command(args, db_path: str | Path) -> int:
    """显示字段映射与逐行预览，确认后将有效记录写入交易表。"""
    from pocket_ledger.csv_import.service import (
        auto_mapping,
        commit_import,
        failed_rows_csv,
        list_mappings,
        preview_import,
        read_csv,
        save_mapping,
        undo_import,
    )

    if args.undo:
        result = undo_import(db_path, args.undo)
        print(f"已撤销导入批次 {result['batch_id']}，删除 {result['removed']} 笔交易")
        return 0
    if args.path is None:
        raise ValueError("请提供 CSV 文件路径，或使用 --undo 批次编号撤销导入")

    parsed = read_csv(args.path, args.encoding)
    mapping = auto_mapping(parsed["headers"])
    amount_direction = args.amount_direction or "signed"
    if args.mapping:
        saved = next((item for item in list_mappings(db_path) if item["name"] == args.mapping), None)
        if saved is None:
            raise ValueError(f"找不到已保存的字段映射：{args.mapping}")
        mapping.update(saved["mapping"])
        if args.amount_direction is None:
            amount_direction = saved["amount_direction"]
    for field, value in (
        ("date", args.map_date),
        ("amount", args.map_amount),
        ("description", args.map_description),
        ("category", args.map_category),
        ("note", args.map_note),
        ("account", args.map_account),
    ):
        if value is not None:
            mapping[field] = value

    preview = preview_import(
        db_path, parsed["headers"], parsed["rows"], mapping, amount_direction,
        date_format=args.date_format,
        decimal_separator=args.decimal_separator,
        thousands_separator="" if args.thousands_separator == "none" else args.thousands_separator,
        default_account_id=args.account,
    )
    preview.update(encoding=parsed["encoding"], source_name=parsed["source_name"])
    summary = preview["summary"]
    print(f"CSV 编码：{preview['encoding']}；共 {summary['total']} 行")
    print("字段映射：" + "｜".join(
        f"{label}={preview['mapping'].get(field) or '未映射'}"
        for field, label in (("date", "日期"), ("amount", "金额"),
                             ("description", "商户/摘要"), ("category", "分类"), ("note", "备注"),
                             ("account", "账户"))
    ))
    for row in preview["rows"][:10]:
        line = row["line_number"]
        if row.get("status") == "error":
            print(f"第 {line} 行｜失败：{row['error']}")
        else:
            duplicate = "｜疑似重复" if row.get("status") == "duplicate" else ""
            note = f"｜备注：{row['note']}" if row.get("note") else ""
            print(
                f"第 {line} 行｜{row['date']}｜{row['description']}｜"
                f"{_money(row['amount_cents'])}｜{row['category']}{note}{duplicate}"
            )
    if len(preview["rows"]) > 10:
        print(f"……其余 {len(preview['rows']) - 10} 行已省略")
    print(
        f"预览：可导入 {summary['ready']} 笔，疑似重复 {summary['duplicates']} 笔，"
        f"失败 {summary['errors']} 行"
    )
    duplicate_action = "一并写入" if args.include_duplicates else "跳过"
    print(f"疑似重复记录将{duplicate_action}。")

    confirmed = args.yes
    if not args.preview_only and not confirmed:
        import sys

        if sys.stdin.isatty():
            confirmed = input("确认将有效记录写入账本？[y/N] ").strip().casefold() in ("y", "yes", "是")
        else:
            print("未写入账本。脚本运行时请添加 --yes 确认导入。")
    if args.preview_only or not confirmed:
        print("预览结束，未新增交易。" if args.preview_only else "已取消导入，未新增交易。")
        if args.failed_rows:
            args.failed_rows.write_text(failed_rows_csv(preview), encoding="utf-8-sig")
            print(f"失败行已保存：{args.failed_rows}")
        return 0

    if args.save_mapping:
        save_mapping(db_path, args.save_mapping, preview["mapping"], amount_direction)
        print(f"已保存字段映射：{args.save_mapping}")
    report = commit_import(
        db_path,
        preview,
        parsed["source_name"],
        skip_duplicates=not args.include_duplicates,
    )
    print(f"导入完成：新增 {report['imported']} 笔，跳过重复记录 {report['duplicates']} 笔")
    if report.get("batch_id"):
        print(f"撤销批次编号：{report['batch_id']}（可用 `pocket-ledger import --undo {report['batch_id']}` 撤销）")
    for error in report["errors"]:
        print(f"导入失败：{error}")
    if args.failed_rows:
        args.failed_rows.write_text(failed_rows_csv(preview), encoding="utf-8-sig")
        print(f"失败行已保存：{args.failed_rows}")
    return 1 if report["errors"] and not report["imported"] else 0


def run_budget_command(args, db_path: str | Path) -> int:
    """读取账本中的真实交易并显示指定月份预算使用情况。"""
    month = args.month or date.today().strftime("%Y-%m")
    action = getattr(args, "budget_action", None)
    if action == "copy":
        from pocket_ledger.category_budgets.service import copy_previous_month

        result = copy_previous_month(db_path, month)
        print(
            f"已复制上月预算至 {month}：复制 {result['copied']} 项，"
            f"跳过 {result['skipped']} 项（目标月份已存在）"
        )
        return 0
    if action in ("set", "create"):
        from pocket_ledger.category_budgets.service import save_budget

        item = save_budget(db_path, month, args.category, Decimal(args.amount) / 100)
        print(f"已保存 {month} {item['category']} 月预算 {_money(item['amount_cents'])}")
        _print_budget_progress([item], month, db_path)
        return 0
    if action == "edit":
        from pocket_ledger.category_budgets.service import save_budget

        budgets = TransactionLedger(db_path).budgets(month)
        if not any(item["category"] == args.category for item in budgets):
            raise ValueError(f"{month} 尚未设置 {args.category} 分类预算")
        item = save_budget(db_path, month, args.category, Decimal(args.amount) / 100)
        print(f"已修改 {month} {item['category']} 月预算 {_money(item['amount_cents'])}")
        _print_budget_progress([item], month, db_path)
        return 0
    if action in ("delete", "remove"):
        from pocket_ledger.category_budgets.service import delete_budget

        if not delete_budget(db_path, month, args.category):
            raise ValueError(f"{month} 尚未设置 {args.category} 分类预算")
        print(f"已删除 {month} {args.category} 月预算")
        return 0
    if action in ("deactivate", "activate"):
        from pocket_ledger.category_budgets.service import set_budget_active

        active = action == "activate"
        if not set_budget_active(db_path, month, args.category, active):
            raise ValueError(f"{month} 尚未设置 {args.category} 分类预算")
        print(f"已{'启用' if active else '停用'} {month} {args.category} 月预算")
        return 0

    progress = monthly_progress(db_path, month)
    _print_budget_progress(progress, month, db_path)
    return 0


def _print_budget_progress(
    progress: list[dict[str, object]], month: str, db_path: str | Path
) -> None:
    """输出一个月份内的分类预算进度和超支提示。"""
    all_budgets = monthly_progress(db_path, month, include_inactive=True)
    configured_categories = {str(item["category"]) for item in all_budgets}
    inactive_categories = {
        str(item["category"]) for item in all_budgets if not item["active"]
    }
    actual_categories = TransactionLedger(db_path).summary(month)["categories"]

    print(f"{month} 分类预算进度：")
    if not progress:
        print("暂无分类预算")
        print(
            f"提示：可运行 pocket-ledger budget set --month {month} "
            "--category <分类> --amount <金额>"
        )
    for item in progress:
        ratio = Decimal(str(item["progress"])) * 100
        if ratio >= 100:
            state = "超支提醒" if ratio > 100 else "已用完"
        elif ratio >= 80:
            state = "接近预算"
        else:
            state = "进行中"
        if ratio > 100:
            state = f"超支提醒｜超支金额 {_money(abs(int(item['remaining_cents'])))}"
        print(
            f"{item['category']}｜预算 {_money(item['amount_cents'])}｜"
            f"已用 {_money(item['spent_cents'])}｜剩余 {_money(item['remaining_cents'])}｜"
            f"进度 {ratio:.1f}%｜{state}"
        )

    displayed_categories = {str(item["category"]) for item in progress}
    for item in actual_categories:
        category = str(item["category"])
        spent_cents = int(item["net_expense_cents"])
        if spent_cents <= 0 or category in displayed_categories:
            continue
        if category in inactive_categories:
            status = "预算已停用"
        elif category not in configured_categories:
            status = "未设置预算"
        else:
            continue
        print(f"{category}｜实际消费 {_money(spent_cents)}｜{status}")


def print_refund_detail(detail: dict) -> None:
    """以交易为入口查看原消费、到账退款和待退款记录。"""
    transaction = detail["transaction"]
    expense = detail.get("linked_expense")
    if expense is None and transaction.get("kind") == "expense":
        expense = transaction
    if expense is None:
        print(
            f"交易 #{transaction['id']}｜{transaction['date']}｜{transaction['description']}｜"
            f"{_money(transaction['amount_cents'])}"
        )
        return

    print(
        f"原消费 #{expense['id']}｜{expense['date']}｜{expense['description']}｜"
        f"{_money(abs(expense['amount_cents']))}｜{expense['category']}"
    )
    for refund in detail.get("linked_refunds", []):
        print(
            f"已到账退款 #{refund['id']}｜{refund['date']}｜{refund['description']}｜"
            f"{_money(refund['amount_cents'])}"
        )
    for refund in detail.get("pending_refunds", []):
        print(
            f"待退款 #{refund['id']}｜{refund['date']}｜{refund['description']}｜"
            f"{_money(refund['amount_cents'])}"
        )
    print(
        f"原金额 {_money(detail['original_expense_cents'])}｜"
        f"已到账 {_money(detail['linked_refund_cents'])}｜"
        f"待退款 {_money(detail['pending_refund_cents'])}｜"
        f"实际支出 {_money(detail['remaining_net_expense_cents'])}｜"
        f"还可登记 {_money(detail['refundable_cents'])}"
    )


def _merchant_range_label(start_date: str | None, end_date: str | None) -> str:
    start = start_date or "不限"
    end = end_date or "不限"
    return f"{start} 至 {end}（按原消费日期，含首尾日期）"


def _print_merchant_list(merchants: list[dict[str, object]], start_date: str | None,
                         end_date: str | None) -> None:
    print("商家消费排行（按净支出降序）")
    print(f"统计范围：{_merchant_range_label(start_date, end_date)}")
    if not merchants:
        print("暂无商家消费记录")
        return

    total_transactions = 0
    gross_total_cents = 0
    refund_total_cents = 0
    net_total_cents = 0
    for rank, item in enumerate(merchants, start=1):
        transaction_count = int(item["transaction_count"])
        gross_cents = int(item["gross_cents"])
        refund_cents = int(item["refund_cents"])
        net_cents = int(item["net_cents"])
        total_transactions += transaction_count
        gross_total_cents += gross_cents
        refund_total_cents += refund_cents
        net_total_cents += net_cents
        print(
            f"{rank}. {item['merchant']}｜消费 {transaction_count} 笔｜"
            f"原始支出 {_money(gross_cents)}｜已到账退款 {_money(refund_cents)}｜"
            f"净支出 {_money(net_cents)}｜最近消费 {item['latest_date']}"
        )
    print(
        f"合计｜商家 {len(merchants)} 家｜消费 {total_transactions} 笔｜"
        f"原始支出 {_money(gross_total_cents)}｜已到账退款 {_money(refund_total_cents)}｜"
        f"净支出 {_money(net_total_cents)}"
    )


def _print_merchant_detail(detail: dict[str, object]) -> None:
    merchant = detail["merchant"]
    print(f"商家详情：{merchant}")
    print(f"统计范围：{_merchant_range_label(detail['start_date'], detail['end_date'])}")
    latest_date = detail["latest_date"] or "暂无"
    print(
        f"消费 {detail['transaction_count']} 笔｜原始支出 {_money(detail['gross_cents'])}｜"
        f"已到账退款 {_money(detail['refund_cents'])}｜净支出 {_money(detail['net_cents'])}｜"
        f"最近消费 {latest_date}"
    )

    print("月度趋势（按原消费月份，退款抵扣原消费）：")
    trend = detail["trend"]
    if trend:
        for item in trend:
            print(
                f"{item['month']}｜消费 {item['transaction_count']} 笔｜"
                f"原始支出 {_money(item['gross_cents'])}｜"
                f"已到账退款 {_money(item['refund_cents'])}｜净支出 {_money(item['net_cents'])}"
            )
    else:
        print("暂无月度消费")

    print("消费明细：")
    transactions = detail["transactions"]
    if transactions:
        for item in transactions:
            print(
                f"消费 #{item['id']}｜{item['date']}｜{item['description']}｜{item['category']}｜"
                f"原始支出 {_money(abs(int(item['amount_cents'])))}｜"
                f"已到账退款 {_money(item['refund_cents'])}｜净支出 {_money(item['net_spend_cents'])}"
            )
    else:
        print("暂无消费明细")

    print("关联到账退款明细（日期按实际到账日显示）：")
    refunds = detail["refunds"]
    if refunds:
        for item in refunds:
            print(
                f"退款 #{item['id']}｜{item['date']}｜{item['description']}｜"
                f"{_money(item['amount_cents'])}｜关联消费 #{item['expense_id']} {item['expense_date']}"
            )
    else:
        print("暂无关联到账退款")


def _print_recurring_charges(report: dict[str, object]) -> None:
    print(f"月度重复扣款候选｜汇总月份 {report['month']}")
    print(f"统计口径｜{report['scope']}")
    print("仅进行只读分析，候选需人工核对是否为订阅或固定扣款。")
    candidates = report["candidates"]
    if not candidates:
        print("暂无符合条件的月度重复扣款候选")
    for candidate in candidates:
        currency = candidate["currency"]
        print(
            f"{candidate['merchant']}｜每笔 {_currency_money(candidate['amount_cents'], currency)}｜"
            f"连续 {candidate['month_count']} 个月｜{candidate['first_month']} 至 {candidate['last_month']}｜"
            f"最近扣款 {candidate['transactions'][-1]['date']}"
        )
        print(f"  发生月份 {'、'.join(candidate['months'])}")
        for transaction in candidate["transactions"]:
            print(
                f"  原交易 #{transaction['id']}｜{transaction['date']}｜{transaction['description']}｜"
                f"{_currency_money(transaction['amount_cents'], currency)}｜{transaction['category']}"
            )
    print(f"{report['month']} 候选实际支出合计（按原交易发生月份）")
    totals = report["monthly_totals_by_currency_cents"]
    if not totals:
        print("该月暂无候选实际支出")
    for currency, amount_cents in sorted(totals.items()):
        print(f"{currency}｜{_currency_money(amount_cents, currency)}")


def _show_refund_preview(expense: dict, amount_cents: int, tx_date: date,
                         description: str, pending: bool, allocations: list[dict] | None) -> None:
    """显示退款写入前的交易、账户和分类影响。"""
    state = "待退款" if pending else "已到账"
    account = expense.get("account_name") or "未归属账户"
    account_impact = "无即时变动" if pending else f"增加 {_money(amount_cents)}"
    print("退款登记预览：")
    print(
        f"  原消费：#{expense['id']}｜{expense['date']}｜{expense['description']}｜"
        f"{expense['category']}｜{_money(abs(int(expense['amount_cents'])))}"
    )
    print(f"  退款：{_money(amount_cents)}｜{tx_date.isoformat()}｜{state}｜{description}")
    print(f"  账户影响：{account}｜{account_impact}")
    if pending:
        print(f"  分类预算影响：待退款不改变原消费月份（{expense['date'][:7]}）的净支出")
    else:
        print(f"  分类预算影响：按下列分配抵扣原消费月份（{expense['date'][:7]}）的净支出")
    print("  分类分配：")
    if allocations:
        for item in allocations:
            print(f"    {item['category']}  {_money(item['amount_cents'])}")
    else:
        print(f"    {expense['category']}  {_money(amount_cents)}")


def _confirm_refund() -> bool:
    try:
        answer = input("确认登记这笔退款？请输入“确认”登记，其他输入取消：").strip()
    except (EOFError, KeyboardInterrupt):
        print("\n已取消登记，账本未修改")
        return False
    return answer == "确认"


def _refund_splits(db_path: str | Path, expense_id: int) -> list[dict]:
    conn = database.connect(db_path)
    try:
        return split_service.get_splits(conn, expense_id)
    finally:
        conn.close()


def _print_reimbursement_record(record: dict) -> None:
    print(
        f"原支出 #{record['expense_id']}｜{record['expense_date']}｜"
        f"{record['expense_description']}｜用途：{record['purpose']}"
    )
    incomes = record["income_transactions"]
    if incomes:
        income_ids = "、".join(f"#{income['income_id']}" for income in incomes)
        print(f"回款交易：{income_ids}")
    print(
        f"垫付 {_money(record['expense_amount_cents'])}｜"
        f"已回款 {_money(record['linked_amount_cents'])}｜"
        f"剩余 {_money(record['remaining_amount_cents'])}"
    )


def run_recurring_command(args, db_path: str | Path) -> int:
    """执行已注册的固定账单或交易命令。"""
    if args.command == "forecast":
        from pocket_ledger.cashflow_forecast import forecast_months, month_forecast

        ledger = Ledger(db_path)
        month = args.month or date.today().strftime("%Y-%m")
        months = getattr(args, "months", None)
        if months is not None:
            for item in forecast_months(ledger, month, months):
                print(
                    f"{item['month']} 月｜期初余额 {_money(item['opening_balance_cents'])}｜"
                    f"已入账流入 {_money(item['actual_inflows_cents'])}｜"
                    f"已入账流出 {_money(item['actual_outflows_cents'])}｜"
                    f"预计流入 {_money(item['planned_inflows_cents'])}｜"
                    f"预计流出 {_money(item['planned_outflows_cents'])}｜"
                    f"期末预测余额 {_money(item['closing_balance_cents'])}"
                )
            return 0

        forecast = month_forecast(ledger, month)
        print(
            f"{month} 月度现金流预测｜月初余额 {_money(forecast['opening_balance_cents'])}｜"
            f"预计月末余额 {_money(forecast['closing_balance_cents'])}"
        )
        kinds = {"income": "收入", "expense": "支出", "refund": "退款"}
        for day in forecast["days"]:
            print(
                f"{day['date']}｜日初 {_money(day['opening_balance_cents'])}｜"
                f"日末 {_money(day['closing_balance_cents'])}｜"
                f"当日变动 {_money(day['net_change_cents'])}"
            )
            for event in day["events"]:
                state = "实际" if event["source"] == "actual" else "计划"
                kind = kinds.get(event.get("kind"), "收支")
                label = event.get("label") or event.get("name") or event.get("description") or "收支"
                print(f"  {state}{kind}｜{label}｜{_money(event['amount_cents'])}")
        return 0

    if args.command in ("transaction", "tx"):
        if args.transaction_action == "add":
            tx_date = date.fromisoformat(args.date)
            transaction = AccountLedger(db_path).add_transaction(
                tx_date, args.description, args.amount, args.category, args.account,
                note=args.note, currency=args.currency,
            )
            currency = transaction["currency"]
            amount = _money(args.amount) if currency == "CNY" else _currency_money(args.amount, currency)
            print(f"已记录真实交易 #{transaction['id']}：{args.description}，{amount}")
        elif args.transaction_action == "categorize-batch":
            keyword = args.keyword.strip()
            category = args.category.strip() if args.category is not None else None
            if not keyword:
                raise ValueError("关键词不能为空")
            if args.from_date and args.to_date and args.from_date > args.to_date:
                raise ValueError("开始日期不能晚于结束日期")
            if args.confirm:
                if not category:
                    raise ValueError("确认批量归类时必须指定 --category")
                if not args.preview_token:
                    raise ValueError("确认批量归类时必须指定 --preview-token")
                if not args.preview_token.strip():
                    raise ValueError("预览令牌不能为空")
                try:
                    count = TransactionLedger(db_path).confirm_uncategorized_category(
                        keyword, category, args.preview_token.strip(),
                        from_date=args.from_date, to_date=args.to_date,
                    )
                except ValueError as exc:
                    message = str(exc).casefold()
                    if any(term in message for term in ("stale", "expired", "过期", "失效", "令牌无效")):
                        raise ValueError(
                            "批量归类预览已失效，账本未修改；请重新预览、检查交易后再确认"
                        ) from exc
                    raise
                print(f"已将 {count} 笔未分类交易归入“{category}”")
                return 0
            if args.preview_token is not None:
                raise ValueError("--preview-token 仅可与 --confirm 一起使用")
            preview = TransactionLedger(db_path).preview_uncategorized_category(
                keyword, from_date=args.from_date, to_date=args.to_date,
            )
            print(f"未分类交易批量归类预览｜关键词：{keyword}")
            if args.from_date or args.to_date:
                print(f"日期范围：{args.from_date or '不限'} 至 {args.to_date or '不限'}")
            transactions = preview["transactions"]
            if transactions:
                for item in transactions:
                    currency = item.get("currency") or "CNY"
                    print(
                        f"#{item['id']}｜{item['date']}｜{item['description']}｜"
                        f"{_currency_money(item['amount_cents'], currency)}｜当前分类：{item['category']}"
                    )
            else:
                print("暂无符合条件的未分类交易")
            print(f"匹配交易：{preview['count']} 笔")
            for currency, amount_cents in sorted(preview["totals_by_currency_cents"].items()):
                print(f"合计（{currency}）：{_currency_money(amount_cents, currency)}")
            if not preview["totals_by_currency_cents"]:
                print("合计：无交易金额")
            print(f"预览令牌：{preview['token']}")
            print("此预览为只读；确认时请指定 --category、--confirm 和此预览令牌。")
            return 0
        elif args.transaction_action == "merchant":
            merchant_ledger = TransactionLedger(db_path)
            if args.merchant_action == "list":
                _print_merchant_list(
                    list_merchants(merchant_ledger, args.from_date, args.to_date),
                    args.from_date,
                    args.to_date,
                )
            else:
                _print_merchant_detail(
                    merchant_detail(merchant_ledger, args.merchant, args.from_date, args.to_date)
                )
        elif args.transaction_action == "recurring-charges":
            from pocket_ledger.recurring_charges import recurring_charges_report

            report = recurring_charges_report(TransactionLedger(db_path), args.month)
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                _print_recurring_charges(report)
        elif args.transaction_action == "duplicate-review":
            from pocket_ledger.duplicate_review import find_duplicate_candidates

            candidates = find_duplicate_candidates(TransactionLedger(db_path))
            for index, candidate in enumerate(candidates, start=1):
                print(
                    f"候选组 {index}｜{candidate['date']}｜{candidate['description']}｜"
                    f"{_currency_money(candidate['amount_cents'], candidate['currency'])}"
                )
                for transaction in candidate["transactions"]:
                    source = transaction.get("source_name")
                    source_label = f"｜来源：{source}" if source else ""
                    print(
                        f"  交易 #{transaction['id']}｜{transaction['date']}｜"
                        f"{transaction['description']}{source_label}"
                    )
            if not candidates:
                print("暂无疑似重复交易候选")
            print("以上仅为疑似重复候选，并非已确认重复；本命令只读，未修改账本数据。")
        elif args.transaction_action == "list":
            for item in AccountLedger(db_path).transactions():
                account = item["account_name"] or "未归属"
                print(f"#{item['id']} {item['date']}｜{item['description']}｜{_money(item['amount_cents'])}｜{item['category']}｜{account}")
        elif args.transaction_action == "reimbursement":
            reimbursement_ledger = TransactionLedger(db_path)
            if args.reimbursement_action == "mark":
                record = reimbursement_ledger.mark_reimbursable(args.expense_id, args.purpose)
                print(f"已标记支出 #{args.expense_id} 为可报销")
                _print_reimbursement_record(record)
            elif args.reimbursement_action == "pending":
                records = reimbursement_ledger.list_reimbursements(pending_only=True)
                if not records:
                    print("暂无待回款报销支出")
                for record in records:
                    _print_reimbursement_record(record)
            elif args.reimbursement_action == "export":
                count = reimbursement_ledger.export_reimbursements_csv(args.path)
                print(f"已导出 {count} 条报销记录至 {args.path}")
            elif args.reimbursement_action == "link":
                record = reimbursement_ledger.list_reimbursements(args.expense_id)
                if not record:
                    raise ValueError(f"找不到已标记报销的支出：{args.expense_id}")
                linked_income_ids = {
                    int(income["income_id"]) for income in record[0]["income_transactions"]
                }
                if args.income_id in linked_income_ids:
                    raise ValueError(f"收入交易已关联此报销：{args.income_id}")
                linked = reimbursement_ledger.link_reimbursement(args.expense_id, args.income_id)
                print(f"已关联报销支出 #{args.expense_id} 与收入交易 #{args.income_id}")
                _print_reimbursement_record(linked)
        elif args.transaction_action == "refund":
            ledger = TransactionLedger(db_path)
            if args.amount <= 0:
                raise ValueError("退款金额须为大于零的金额")
            tx_date = date.fromisoformat(args.date)
            detail = ledger.refund_detail(args.expense_id)
            expense = detail.get("linked_expense")
            if expense is None or expense.get("kind") != "expense":
                raise ValueError("退款只能关联到支出记录")
            if args.amount > int(detail["refundable_cents"]):
                raise ValueError("累计退款不能超过原支出金额")

            allocations = args.item
            source_splits = _refund_splits(db_path, args.expense_id)
            if source_splits and not allocations:
                raise ValueError("拆分消费退款须使用 --item 指定各分类金额")
            if not source_splits and allocations:
                raise ValueError("原消费未拆分，不能指定退款分类分配")
            if allocations and sum(int(item["amount_cents"]) for item in allocations) != args.amount:
                raise ValueError("退款分类分配金额之和须与退款金额相等")

            description = args.description.strip() or f"{expense['description']}退款"
            _show_refund_preview(
                expense, args.amount, tx_date, description, args.pending, allocations
            )
            confirmed = args.yes
            if not confirmed:
                if sys.stdin.isatty():
                    confirmed = _confirm_refund()
                else:
                    print("当前为非交互模式，未登记退款；请加 --yes 确认登记")
            if not confirmed:
                print("已取消登记，账本未修改")
                return 0

            refund = ledger.register_refund(
                args.expense_id, args.amount, tx_date=tx_date,
                pending=args.pending,
                description=description,
                allocations=allocations,
            )
            state = "待退款" if refund.get("status") == "pending" else "已到账"
            print(f"已登记{state} #{refund['id']}：{_money(refund['amount_cents'])}，原消费 #{args.expense_id}")
            print_refund_detail(ledger.refund_detail(refund["id"]))
        elif args.transaction_action == "refund-link":
            ledger = TransactionLedger(db_path)
            ledger.link_refund(args.refund_id, args.expense_id)
            print(f"已关联退款 #{args.refund_id} 与原消费 #{args.expense_id}")
            print_refund_detail(ledger.refund_detail(args.refund_id))
        elif args.transaction_action == "refund-unlink":
            ledger = TransactionLedger(db_path)
            detail = ledger.refund_detail(args.refund_id)
            refund = detail["transaction"]
            if refund["kind"] not in ("refund", "refund_pending"):
                raise ValueError("只能解除退款记录的关联")
            expense = detail.get("linked_expense")
            if ledger.unlink_refund(args.refund_id):
                if expense is not None:
                    print(f"已解除退款 #{args.refund_id} 与原消费 #{expense['id']} 的关联")
                else:
                    print(f"已解除退款 #{args.refund_id} 的原消费关联")
                print_refund_detail(ledger.refund_detail(args.refund_id))
            else:
                print(f"退款 #{args.refund_id} 当前未关联原消费")
        elif args.transaction_action == "refund-edit":
            changes = {
                "amount_cents": args.amount,
                "tx_date": args.date,
                "description": args.description,
            }
            changes = {key: value for key, value in changes.items() if value is not None}
            if args.status is not None:
                changes["pending"] = args.status == "pending"
            if not changes:
                raise ValueError("请至少指定一个要修改的退款字段")
            ledger = TransactionLedger(db_path)
            refund = ledger.update_refund(args.id, **changes)
            state = "待退款" if refund.get("status") == "pending" else "已到账"
            print(f"已更新退款 #{args.id}：{_money(refund['amount_cents'])}，{state}，日期 {refund['date']}")
            print_refund_detail(ledger.refund_detail(refund["id"]))
        elif args.transaction_action == "detail":
            print_refund_detail(TransactionLedger(db_path).refund_detail(args.id))
        elif args.transaction_action == "summary":
            month = args.month or date.today().strftime("%Y-%m")
            transaction_ledger = TransactionLedger(db_path)
            summary = transaction_ledger.summary(month)
            cashflow = summary["cashflow"]
            consumption = summary["consumption"]
            month_transactions = transaction_ledger.transactions(month=month)
            print(f"{month} 月度交易摘要")
            print(f"筛选条件：交易日期 {month}；退款现金流按实际到账日期计入。")
            print(
                "统计口径：实际消费按原消费月份统计；已到账退款抵扣原消费分类，"
                "待退款不抵扣实际支出；拆分支出按拆分分类计入。"
            )
            print(
                f"现金流总计｜普通收入 {_money(cashflow['income_cents'])}｜"
                f"到账退款 {_money(cashflow['refund_cents'])}｜"
                f"总支出 {_money(abs(cashflow['expense_cents']))}｜净现金流 {_money(cashflow['net_cents'])}"
            )
            print(
                f"消费总计（归原消费月份）｜原始支出 {_money(consumption['gross_expense_cents'])}｜"
                f"已退款 {_money(consumption['refund_cents'])}｜"
                f"待退款 {_money(consumption['pending_refund_cents'])}｜"
                f"实际支出 {_money(consumption['net_expense_cents'])}"
            )
            print("分类汇总：")
            if not month_transactions:
                print("本月暂无交易")
            else:
                categories = summary["categories"]
                for item in categories:
                    income_cents = int(Decimal(str(item["income"])) * 100)
                    gross_expense_cents = int(Decimal(str(item["expenses"])) * 100)
                    print(
                        f"{item['category']}｜收入 {_money(income_cents)}｜"
                        f"支出 {_money(gross_expense_cents)}｜已退款 {_money(item['refund_cents'])}｜"
                        f"待退款 {_money(item['pending_refund_cents'])}｜"
                        f"实际支出 {_money(item['net_expense_cents'])}"
                    )
                if categories:
                    print(
                        f"分类合计｜收入 {_money(cashflow['income_cents'])}｜"
                        f"支出 {_money(consumption['gross_expense_cents'])}｜"
                        f"已退款 {_money(consumption['refund_cents'])}｜"
                        f"待退款 {_money(consumption['pending_refund_cents'])}｜"
                        f"实际支出 {_money(consumption['net_expense_cents'])}"
                    )
                else:
                    pending_cents = sum(
                        abs(int(item["amount_cents"]))
                        for item in month_transactions
                        if item["kind"] == "refund_pending"
                    )
                    if pending_cents:
                        print(
                            f"本月待退款记录 {_money(pending_cents)}；"
                            "待退款按原消费月份归类统计。"
                        )
                    else:
                        print("本月无分类收入或原消费支出。")
            _print_budget_progress(monthly_progress(db_path, month), month, db_path)
        elif args.transaction_action == "cashflow":
            ending_month = args.month or date.today().strftime("%Y-%m")
            months = _months_ending_at(ending_month, args.months)
            transaction_ledger = TransactionLedger(db_path)
            totals = {
                "income_cents": 0,
                "refund_cents": 0,
                "expense_cents": 0,
                "net_cents": 0,
            }
            print(f"月度现金流汇总｜{months[0]} 至 {ending_month}")
            for month in months:
                cashflow = transaction_ledger.summary(month)["cashflow"]
                month_totals = {
                    "income_cents": int(cashflow["income_cents"]),
                    "refund_cents": int(cashflow["refund_cents"]),
                    "expense_cents": abs(int(cashflow["expense_cents"])),
                    "net_cents": int(cashflow["net_cents"]),
                }
                for key, amount in month_totals.items():
                    totals[key] += amount
                line = (
                    f"{month}｜普通收入 {_money(month_totals['income_cents'])}｜"
                    f"到账退款 {_money(month_totals['refund_cents'])}｜"
                    f"总支出 {_money(month_totals['expense_cents'])}｜"
                    f"净现金流 {_money(month_totals['net_cents'])}"
                )
                if not transaction_ledger.transactions(month=month):
                    line += "｜暂无交易记录"
                print(line)
            print(
                f"合计（{len(months)} 个月）｜普通收入 {_money(totals['income_cents'])}｜"
                f"到账退款 {_money(totals['refund_cents'])}｜"
                f"总支出 {_money(totals['expense_cents'])}｜净现金流 {_money(totals['net_cents'])}"
            )
            print("口径：普通收入与支出按交易发生日期统计；退款按实际到账日期计入。")
        elif args.transaction_action == "export":
            if bool(args.from_date) != bool(args.to_date):
                raise ValueError("开始日期和结束日期须同时提供")
            category = args.category.strip() if args.category is not None else None
            if category == "":
                raise ValueError("类别不能为空")
            if not args.month and not args.from_date and not category:
                raise ValueError("请至少指定月份、完整日期范围或类别筛选")
            if args.from_date and args.from_date > args.to_date:
                raise ValueError("开始日期不能晚于结束日期")
            count = TransactionLedger(db_path).export_csv(
                args.path,
                args.month,
                from_date=args.from_date,
                to_date=args.to_date,
                category=category,
            )
            if args.month:
                print(f"已导出 {args.month} 月 {count} 条交易明细至 {args.path}")
            else:
                filters = []
                if args.from_date:
                    filters.append(f"日期：{args.from_date} 至 {args.to_date}")
                if category:
                    filters.append(f"类别：{category}")
                print(f"已导出 {count} 条交易明细（{'；'.join(filters)}）至 {args.path}")
        elif args.transaction_action == "compare-months":
            today = date.today()
            current_month = today.strftime("%Y-%m")
            if args.months:
                previous_month, comparison_month = args.months
            else:
                previous_month = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
                comparison_month = current_month

            if args.category is not None and not args.category.strip():
                raise ValueError("分类不能为空")
            if args.currency and args.category is None:
                raise ValueError("--currency 需与 --category 一起使用")
            selected_currency = args.currency.strip() if args.currency else None
            if args.currency is not None and not selected_currency:
                raise ValueError("币种不能为空")

            transaction_ledger = TransactionLedger(db_path)
            comparison = compare_months(
                transaction_ledger, comparison_month, base_month=previous_month
            )
            currency_groups = _comparison_currency_groups(comparison)
            print(f"月度分类净支出对比（按原消费月份）：{previous_month} → {comparison_month}")
            print("各币种分别统计；分类按净支出差额降序排列，增加优先；差额为对比月减基准月。")
            if previous_month == comparison_month:
                print("基准月与对比月相同，显示同一自然月的金额，差额为零。")

            headers = (
                "分类", f"{previous_month}（基准）", f"{comparison_month}（对比）",
                "净支出差额（对比-基准）", "变化率（相对基准月）",
            )
            if not currency_groups:
                if transaction_ledger.transactions():
                    print("所选月份均无净分类支出。")
                else:
                    print("账本暂无交易记录，所选月份没有分类支出可对比。")
                    currency_groups = [{
                        "currency": None,
                        "base_total_cents": comparison.get("base_total_cents", 0),
                        "total_cents": comparison.get("total_cents", 0),
                        "categories": comparison.get("categories", []),
                    }]

            for group in currency_groups:
                currency = group.get("currency")
                previous_total = int(group.get("base_total_cents", 0))
                comparison_total = int(
                    group.get("total_cents", group.get("current_total_cents", 0))
                )
                if currency:
                    print(f"金额币种｜{currency}")
                print(" | ".join(headers))
                print(" | ".join("-" * len(header) for header in headers))
                print(
                    " | ".join((
                        "总计", _comparison_money(previous_total, currency),
                        _comparison_money(comparison_total, currency),
                        _comparison_delta(comparison_total - previous_total, currency),
                        _comparison_change(previous_total, comparison_total),
                    ))
                )

                ranked_categories = sorted(
                    group.get("categories", []),
                    key=lambda item: (
                        -int(item.get("delta_cents", int(item.get("current_cents", 0)) - int(item.get("base_cents", 0)))),
                        item["category"],
                    ),
                )
                for item in ranked_categories:
                    category = item["category"]
                    previous_amount = int(item.get("base_cents", 0))
                    comparison_amount = int(item.get("current_cents", 0))
                    if previous_amount == 0 and comparison_amount == 0:
                        continue
                    print(
                        " | ".join((
                            category, _comparison_money(previous_amount, currency),
                            _comparison_money(comparison_amount, currency),
                            _comparison_delta(comparison_amount - previous_amount, currency),
                            _comparison_change(previous_amount, comparison_amount),
                        ))
                    )

                increases = [
                    item for item in ranked_categories
                    if int(item.get("delta_cents", int(item.get("current_cents", 0)) - int(item.get("base_cents", 0)))) > 0
                ][:3]
                if increases:
                    print(
                        "主要增支类别（最多三项）｜" + "；".join(
                            f"{item['category']} {_comparison_delta(int(item.get('delta_cents', int(item.get('current_cents', 0)) - int(item.get('base_cents', 0)))), currency)}"
                            for item in increases
                        )
                    )
                else:
                    print("所选月份没有增支类别。")

            if args.category:
                print(f"分类明细：{args.category}")
                detail_groups = [
                    group for group in currency_groups
                    if selected_currency is None or group.get("currency") == selected_currency
                ]
                if selected_currency and not detail_groups:
                    detail_groups = [{"currency": selected_currency}]
                for group in detail_groups:
                    currency = group.get("currency")
                    if currency:
                        print(f"明细币种｜{currency}")
                    for selected_month, month_label in (
                        (previous_month, "基准月"),
                        (comparison_month, "对比月"),
                    ):
                        details = category_transactions(
                            transaction_ledger, selected_month, args.category,
                            currency=currency,
                        )
                        month_total = sum(int(item["amount_cents"]) for item in details)
                        print(
                            f"{selected_month}（{month_label}）｜分类净支出 "
                            f"{_comparison_money(month_total, currency)}"
                        )
                        if not details:
                            print("  无分类交易")
                        for item in details:
                            print(
                                f"  交易 #{item['id']}｜{item['date']}｜{item['description']}｜"
                                f"原支出 {_comparison_money(item['gross_expense_cents'], currency)}｜"
                                f"退款抵扣 {_comparison_money(item['refund_cents'], currency)}｜"
                                f"分类净贡献 {_comparison_money(item['amount_cents'], currency)}"
                            )
                            for refund in item["refunds"]:
                                print(
                                    f"    关联到账退款抵扣 #{refund['id']}｜{refund['date']}｜"
                                    f"{refund['description']}｜"
                                    f"{_comparison_money(refund['amount_cents'], currency)}"
                                )

            month_statuses = []
            for selected_month, as_of_date in (
                (previous_month, comparison["base_as_of_date"]),
                (comparison_month, comparison["as_of_date"]),
            ):
                if as_of_date:
                    status = f"数据读取截至 {as_of_date}（自然月尚未结束），数据可能不完整"
                elif selected_month < current_month:
                    status = "已结束"
                else:
                    status = "尚未开始"
                month_statuses.append(f"{selected_month} {status}")
            print(f"月份状态：{'；'.join(month_statuses)}。")
            print(
                "口径：按所选自然月全部已记账记录统计。"
                "已到账退款按原消费月份抵扣一次，待退款不抵扣实际支出；"
                "拆分交易按拆分分类计入，收入和账户转账排除。"
                "金额按币种分别保留两位小数。此命令只读，不修改账本。"
            )
        elif args.transaction_action == "template":
            template_ledger = TransactionLedger(db_path)
            if args.template_action == "save":
                template = template_ledger.save_transaction_template(
                    args.name,
                    args.description,
                    args.amount,
                    category=args.category,
                    note=args.note,
                    account_id=args.account,
                )
                print(f"已保存交易模板 #{template['id']}：{template['name']}")
            elif args.template_action == "list":
                templates = template_ledger.list_transaction_templates()
                if not templates:
                    print("暂无交易模板")
                for template in templates:
                    account = template.get("account_id")
                    account_label = f"账户 #{account}" if account is not None else "未归属"
                    note = template.get("note") or "无备注"
                    print(
                        f"#{template['id']} {template['name']}｜{template['description']}｜"
                        f"{_money(template['amount_cents'])}｜{template['category']}｜"
                        f"{account_label}｜备注：{note}"
                    )
            elif args.template_action == "use":
                template = template_ledger.get_transaction_template(args.id)
                tx_date = date.fromisoformat(args.date)
                amount_cents = args.amount if args.amount is not None else template["amount_cents"]
                account = template.get("account_id")
                note = template.get("note") or ""
                print(
                    f"交易模板预览 #{template['id']} {template['name']}\n"
                    f"日期：{tx_date.isoformat()}｜说明：{template['description']}\n"
                    f"金额：{_money(amount_cents)}｜分类：{template['category']}\n"
                    f"账户：{f'#{account}' if account is not None else '未归属'}｜备注：{note or '无'}"
                )
                confirmed = args.yes
                if not confirmed and sys.stdin.isatty():
                    try:
                        confirmed = input("确认新增这笔真实交易？[y/是/N] ").strip().casefold() in ("y", "是")
                    except EOFError:
                        confirmed = False
                if not confirmed:
                    if sys.stdin.isatty():
                        print("已取消，未新增真实交易")
                    else:
                        print("当前为非交互模式，未新增真实交易；请加 --yes 确认入账")
                    return 0
                transaction = AccountLedger(db_path).add_transaction(
                    tx_date,
                    template["description"],
                    amount_cents,
                    template["category"],
                    account,
                    note=note,
                )
                print(f"已记录真实交易 #{transaction['id']}：{template['description']}，{_money(amount_cents)}")
            else:
                template_ledger.delete_transaction_template(args.id)
                print(f"已删除交易模板 #{args.id}；真实交易未受影响")
        return 0

    ledger = Ledger(db_path)
    if args.command == "bill":
        if args.bill_action == "add":
            source_id = args.from_transaction
            if source_id is not None:
                source = ledger.get_transaction(source_id)
                if source is None:
                    raise SystemExit(f"找不到真实交易 #{source_id}")
                kind = args.kind or source.get("kind") or ("income" if source["amount_cents"] > 0 else "expense")
                if source["amount_cents"] == 0 or (source["amount_cents"] < 0) != (kind == "expense"):
                    raise SystemExit("来源交易的收支类型与固定账单不一致")
                name = args.name or source["description"]
                amount = args.amount if args.amount is not None else abs(source["amount_cents"])
            else:
                if args.name is None or args.amount is None:
                    raise SystemExit("手动创建账单需要同时填写 --name 和 --amount")
                name, amount = args.name, args.amount
                kind = args.kind or "expense"
            if amount <= 0:
                raise SystemExit("固定账单金额必须大于 0")
            bill_options = {"kind": kind, "category": args.category}
            if args.end_date is not None:
                bill_options["end_date"] = date.fromisoformat(args.end_date)
            bill = ledger.create_bill(
                name, amount, args.cadence, date.fromisoformat(args.next_due), source_id,
                **bill_options,
            )
            kind_label = "收入" if kind == "income" else "支出"
            print(f"已创建固定{kind_label} #{bill['id']}：{name}，下次账期 {args.next_due}")
        elif args.bill_action == "edit":
            changes = {key: value for key, value in {
                "name": args.name, "amount_cents": args.amount, "cadence": args.cadence,
                "kind": args.kind, "category": args.category,
                "next_due": date.fromisoformat(args.next_due) if args.next_due else None,
                "end_date": date.fromisoformat(args.end_date) if args.end_date else None,
            }.items() if value is not None}
            ledger.edit_bill(args.id, **changes)
            print(f"已更新固定账单 #{args.id}")
        elif args.bill_action in ("generate", "pay"):
            payment = ledger.generate_payment(
                args.id,
                transaction_date=date.fromisoformat(args.date) if args.date else None,
                amount_cents=args.amount,
            )
            amount = payment["transaction_amount_cents"]
            print(
                f"已生成账单 #{args.id} 的真实交易 #{payment['transaction_id']}："
                f"{payment['transaction_date']}｜{payment['transaction_description']}｜{_money(amount)}"
            )
        elif args.bill_action in ("pause", "deactivate", "resume", "activate"):
            paused = args.bill_action in ("pause", "deactivate")
            ledger.set_paused(args.id, paused)
            print(f"已{'停用' if paused else '启用'}固定账单 #{args.id}")
        elif args.bill_action == "skip":
            result = ledger.skip_occurrence(
                args.id,
                date.fromisoformat(args.occurrence_date) if args.occurrence_date else None,
            )
            print(
                f"已跳过固定账单 #{args.id} 的 {result['occurrence_date']} 账期，"
                f"下次账期为 {result['next_due_date']}；未生成真实交易"
            )
        elif args.bill_action == "reopen":
            result = ledger.reopen_skipped_occurrence(args.id, date.fromisoformat(args.occurrence_date))
            print(f"已重开固定账单 #{args.id} 的 {result['occurrence_date']} 账期，状态为待处理")
        elif args.bill_action == "delete":
            ledger.delete_bill(args.id)
            print(f"已删除固定账单 #{args.id}")
        elif args.bill_action == "list":
            for item in ledger.list_bills():
                state = "已暂停" if item["paused"] else "进行中"
                cadence = _CADENCE_LABEL[item["cadence"]]
                kind = "收入" if item.get("kind") == "income" else "支出"
                start_date = item.get("first_due_date") or item["next_due_date"]
                end_date = item.get("end_date")
                schedule_range = (
                    f"周期范围 {start_date} 至 {end_date}"
                    if end_date
                    else f"周期范围 {start_date} 起，不限期"
                )
                print(
                    f"#{item['id']} {item['name']}｜{kind} {_money(item['amount_cents'])}｜"
                    f"{cadence}｜下次 {item['next_due_date']}｜{state}｜{schedule_range}"
                )
        elif args.bill_action == "month":
            selected_month = args.month or date.today().strftime("%Y-%m")
            year, month_number = map(int, selected_month.split("-"))
            first_day = date(year, month_number, 1)
            last_day = date(year, month_number, calendar.monthrange(year, month_number)[1])
            summary = ledger.monthly_summary(year, month_number)
            print(
                f"{selected_month} 周期账单｜待支付预计支出 {_money(summary['projected_expense_cents'])}｜"
                f"已支付实际支出 {_money(summary['actual_expense_cents'])}"
            )
            for item in ledger.occurrences(first_day, last_day):
                status = item["status"]
                if status == "pending":
                    days_until_due = (date.fromisoformat(item["due_date"]) - date.today()).days
                    state = "即将到期" if 0 <= days_until_due <= 7 else "待支付"
                else:
                    state = {"paid": "已支付", "overdue": "已逾期", "skipped": "已跳过"}[status]
                cadence = _CADENCE_LABEL[item["cadence"]]
                kind = "收入" if item.get("kind") == "income" else "支出"
                amount = item.get("transaction_amount_cents", item["amount_cents"])
                print(
                    f"{item['due_date']}｜{item['name']}｜{item['category']}｜{cadence}｜"
                    f"{kind} {_money(abs(amount))}｜{state}"
                )
        elif args.bill_action in ("generate-month", "backfill"):
            generating_month = args.bill_action == "generate-month"
            result = (
                ledger.backfill_month(args.month)
                if args.confirm
                else ledger.preview_backfill(args.month)
            )
            action_label = "按月生成" if generating_month else "补记"
            pending_label = "待生成" if generating_month else "待补记"
            print(f"{result['month']} 固定账单{action_label}{'确认结果' if args.confirm else '预览'}")
            status_labels = {
                "missing": pending_label,
                "paid": "已支付",
                "skipped": "已跳过",
            }
            for item in result["occurrences"]:
                status = item["status"]
                state = status_labels[status]
                kind = item["kind"]
                amount = item["amount_cents"]
                category = item["category"]
                if status == "paid":
                    amount = item["transaction_amount_cents"]
                    category = item["transaction_category"]
                    kind = "income" if amount > 0 else "expense"
                    if generating_month and args.confirm:
                        state = "重复跳过"
                    state += (
                        f"｜已有交易 #{item['transaction_id']}"
                        f"｜交易日期 {item['transaction_date']}"
                    )
                kind_label = "收入" if kind == "income" else "支出"
                print(
                    f"{item['due_date']}｜{item['name']}｜{category or '未分类'}｜"
                    f"{kind_label} {_money(abs(amount))}｜{state}"
                )
            print(
                f"{pending_label}合计 {_money(result['total_pending_cents'])}｜"
                f"{pending_label}支出 {_money(result['total_expense_cents'])}｜"
                f"{pending_label}收入 {_money(result['total_income_cents'])}"
            )
            if args.confirm:
                created = result["created"]
                print(f"已{'按月生成' if generating_month else '补记'} {len(created)} 笔真实交易")
                for item in created:
                    print(
                        f"已{'生成' if generating_month else '补记'}真实交易 "
                        f"#{item['transaction_id']}｜{item['transaction_date']}｜{item['name']}"
                    )
            else:
                print(f"添加 --confirm 将{pending_label}账期记入真实交易")
        elif args.bill_action == "history":
            for payment in ledger.list_payments():
                print(f"{payment['transaction_date']}｜{payment['bill_name']}｜已支付 "
                      f"{_money(abs(payment['transaction_amount_cents']))}｜真实交易 #{payment['transaction_id']}")
        elif args.bill_action == "link":
            ledger.link_payment(args.id, args.transaction_id, args.occurrence_date)
            print(f"已将真实交易 #{args.transaction_id} 关联到账单 #{args.id}，状态为已支付")
        else:
            ledger.unlink_payment(args.id, args.transaction_id)
            print(f"已解除账单 #{args.id} 与真实交易 #{args.transaction_id} 的关联")
        return 0

    if args.command == "upcoming":
        start = date.fromisoformat(args.from_date) if args.from_date else None
        for item in ledger.upcoming(args.days, start):
            state = {
                "paid": "已支付",
                "skipped": "已跳过",
                "overdue": "已逾期",
                "pending": "待支付",
            }[item["status"]]
            kind = "收入" if item.get("kind") == "income" else "支出"
            print(f"{item['due_date']}｜{item['name']}｜预计{kind} {_money(item['amount_cents'])}｜{state}")
        return 0

    selected_month = args.month or date.today().strftime("%Y-%m")
    year, month = map(int, selected_month.split("-"))
    summary = ledger.monthly_summary(year, month)
    print(
        f"{year:04d}-{month:02d} 固定账单：预计支出 {_money(summary['projected_expense_cents'])}，"
        f"预计收入 {_money(summary['projected_income_cents'])}，"
        f"预计净收支 {_money(summary['projected_net_cents'])}；"
        f"已关联实际收支 {_money(summary['actual_cents'])}"
    )
    _print_budget_progress(monthly_progress(db_path, selected_month), selected_month, db_path)
    return 0
