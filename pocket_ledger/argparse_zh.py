"""为命令行参数解析器提供简体中文帮助标签。"""

import argparse


_DEFAULT_METAVARS = {
    "account": "账户编号",
    "amount": "金额",
    "cadence": "周期",
    "category": "分类",
    "date": "日期",
    "days": "天数",
    "db": "账本文件",
    "description": "交易说明",
    "from_account": "转出账户编号",
    "from_date": "起始日期",
    "from_transaction": "交易编号",
    "host": "监听地址",
    "id": "编号",
    "map_account": "列名",
    "map_amount": "列名",
    "map_category": "列名",
    "map_date": "列名",
    "map_description": "列名",
    "map_note": "列名",
    "month": "月份",
    "name": "名称",
    "next_due": "下次付款日",
    "note": "备注",
    "occurrence_date": "对应账期",
    "opening_balance": "期初余额",
    "path": "文件路径",
    "port": "监听端口",
    "account": "账户编号",
    "date_format": "日期格式",
    "decimal_separator": "分隔符",
    "thousands_separator": "分隔符",
    "to_account": "转入账户编号",
    "transaction_id": "交易编号",
}


class SimplifiedChineseHelpFormatter(argparse.HelpFormatter):
    def _format_usage(self, usage, actions, groups, prefix):
        if prefix is None:
            prefix = "用法："
        return super()._format_usage(usage, actions, groups, prefix)

    def _metavar_formatter(self, action, default_metavar):
        if action.metavar is None and action.choices is None:
            default_metavar = _DEFAULT_METAVARS.get(action.dest, "参数值")
        return super()._metavar_formatter(action, default_metavar)


class SimplifiedChineseArgumentParser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("formatter_class", SimplifiedChineseHelpFormatter)
        super().__init__(*args, **kwargs)
        self._positionals.title = "位置参数"
        self._optionals.title = "选项"
        for action in self._actions:
            if "-h" in action.option_strings and "--help" in action.option_strings:
                action.help = "显示帮助信息并退出"
                break
