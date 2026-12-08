"""为命令行参数解析器提供简体中文帮助标签。"""

import argparse


class SimplifiedChineseHelpFormatter(argparse.HelpFormatter):
    def _format_usage(self, usage, actions, groups, prefix):
        if prefix is None:
            prefix = "用法："
        return super()._format_usage(usage, actions, groups, prefix)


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
