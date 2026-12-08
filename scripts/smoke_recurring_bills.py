#!/usr/bin/env python3
"""运行固定账单 CLI 与网页的真实流程冒烟测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from test_smoke import RecurringBillsSmokeTest


def main() -> int:
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RecurringBillsSmokeTest)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
