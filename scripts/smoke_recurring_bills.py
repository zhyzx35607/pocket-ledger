#!/usr/bin/env python3
"""运行固定账单确认生成交易的真实 CLI 冒烟测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from test_recurring_generation import RecurringGenerationSmokeTest


def main() -> int:
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RecurringGenerationSmokeTest)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
