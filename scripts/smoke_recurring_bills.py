#!/usr/bin/env python3
"""运行固定账单 CLI 与网页入口的真实冒烟测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_recurring_generation import RecurringGenerationSmokeTest  # noqa: E402
from test_recurring_web_smoke import RecurringWebSmokeTest  # noqa: E402


def main() -> int:
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite([
        loader.loadTestsFromTestCase(RecurringGenerationSmokeTest),
        loader.loadTestsFromTestCase(RecurringWebSmokeTest),
    ])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
