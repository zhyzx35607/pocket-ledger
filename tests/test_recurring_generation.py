"""固定账单确认生成真实交易的命令行冒烟测试。"""

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def cli_command(*args):
    entrypoint = os.environ.get("POCKET_LEDGER_CLI")
    return [entrypoint, *args] if entrypoint else [sys.executable, "-m", "pocket_ledger", *args]


class RecurringGenerationSmokeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.root = Path(self.temp.name)
        self.db = str(self.root / "账本.sqlite3")
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"

    def tearDown(self):
        self.temp.cleanup()

    def cli(self, *args, check=True):
        env = self.env.copy()
        if env.get("POCKET_LEDGER_CLI"):
            env.pop("PYTHONPATH", None)
            return subprocess.run(
                cli_command(*args, "--db", self.db),
                cwd=self.root,
                env=env,
                text=True,
                capture_output=True,
                check=check,
            )

        # Keep the full argparse/command path, but avoid starting a Python
        # interpreter for every operation in this CLI smoke test.
        from pocket_ledger.__main__ import main

        command = cli_command(*args, "--db", self.db)
        stdout, stderr = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                returncode = main([*args, "--db", self.db])
        except SystemExit as error:
            returncode = error.code if isinstance(error.code, int) else 1
        result = subprocess.CompletedProcess(
            command, returncode, stdout.getvalue(), stderr.getvalue()
        )
        if check and returncode:
            raise subprocess.CalledProcessError(
                returncode, command, output=result.stdout, stderr=result.stderr
            )
        return result

    def test_preview_adjust_generate_once_and_pause(self):
        self.cli(
            "bill", "add", "--name", "每月房租", "--amount", "2800",
            "--cadence", "monthly", "--next-due", "2027-05-15",
        )

        preview = self.cli("upcoming", "--from-date", "2027-05-01", "--days", "31").stdout
        self.assertIn("2027-05-15｜每月房租｜预计支出 2,800.00 元", preview)
        summary = self.cli("overview", "--month", "2027-05").stdout
        self.assertIn("预计支出 2,800.00 元", summary)

        self.cli("bill", "generate", "1", "--date", "2027-05-15", "--amount", "2900")
        transactions = self.cli("transaction", "list").stdout
        transaction_lines = [line for line in transactions.splitlines() if line.startswith("#")]
        self.assertEqual(len(transaction_lines), 1)
        self.assertIn("2,900.00 元", transaction_lines[0])
        paid_summary = self.cli("overview", "--month", "2027-05").stdout
        self.assertIn("已关联实际收支 2,900.00 元", paid_summary)

        repeated_link = self.cli(
            "bill", "link", "1", "1", "--occurrence-date", "2027-05-15", check=False
        )
        self.assertNotEqual(repeated_link.returncode, 0)
        transaction_lines = [
            line for line in self.cli("transaction", "list").stdout.splitlines()
            if line.startswith("#")
        ]
        self.assertEqual(len(transaction_lines), 1)

        self.cli(
            "bill", "add", "--name", "每月工资", "--amount", "10000",
            "--cadence", "monthly", "--next-due", "2027-05-20", "--kind", "income",
        )
        income_preview = self.cli("upcoming", "--from-date", "2027-05-01", "--days", "31").stdout
        self.assertIn("2027-05-20｜每月工资｜预计收入 10,000.00 元", income_preview)
        self.cli("bill", "generate", "2", "--date", "2027-05-20")
        transactions = self.cli("transaction", "list").stdout
        transaction_lines = [line for line in transactions.splitlines() if line.startswith("#")]
        self.assertEqual(len(transaction_lines), 2)
        income_line = next(line for line in transaction_lines if "每月工资" in line)
        self.assertIn("10,000.00 元", income_line)
        self.assertNotIn("-10,000.00 元", income_line)

        self.cli(
            "bill", "add", "--name", "暂停的订阅", "--amount", "12.99",
            "--cadence", "monthly", "--next-due", "2027-05-15",
        )
        self.cli("bill", "pause", "3")
        self.assertNotIn("暂停的订阅", self.cli("upcoming", "--from-date", "2027-05-01", "--days", "31").stdout)
        paused_generation = self.cli("bill", "generate", "3", "--date", "2027-05-15", check=False)
        self.assertNotEqual(paused_generation.returncode, 0)
        transaction_lines = [
            line for line in self.cli("transaction", "list").stdout.splitlines()
            if line.startswith("#")
        ]
        self.assertEqual(len(transaction_lines), 2)


if __name__ == "__main__":
    unittest.main()
