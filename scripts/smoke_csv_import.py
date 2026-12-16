#!/usr/bin/env python3
"""兼容入口，复用 CSV 导入 CLI 冒烟流程。"""

from smoke_transaction_csv_import import main


if __name__ == "__main__":
    raise SystemExit(main())
