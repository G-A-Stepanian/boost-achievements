"""Изолированный запуск проверок старта с включённой авторизацией."""

import os
import subprocess
import sys
import unittest
from pathlib import Path


class AuthStartupIsolatedTests(unittest.TestCase):
    def test_auth_startup_in_separate_process(self):
        root = Path(__file__).resolve().parents[1]

        # Авторизация включается только в новом процессе до импорта app.
        environment = os.environ.copy()
        environment["AUTH_ENABLED"] = "true"

        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "unittest",
                "discover",
                "-s",
                "tests",
                "-p",
                "auth_startup_scenarios.py",
                "-v",
            ],
            cwd=root,
            env=environment,
            capture_output=True,
            text=True,
            timeout=60,
        )

        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)

        # Поддерживаем оба наблюдавшихся варианта формулировки сводки.
        self.assertRegex(
            output,
            r"(?m)^R(?:an|un)\s+6\s+tests\b",
        )
        sys.stdout.write("\n" + output)


if __name__ == "__main__":
    unittest.main()
