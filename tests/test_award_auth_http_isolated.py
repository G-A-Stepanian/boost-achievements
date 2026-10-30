"""Запуск HTTP-проверок выдачи в отдельном Python-процессе."""

import os
import subprocess
import sys
import unittest
from pathlib import Path


class AwardAuthHttpIsolatedTests(unittest.TestCase):
    def test_award_http_authorization_in_separate_process(self):
        root = Path(__file__).resolve().parents[1]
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
                "award_auth_http_scenarios.py",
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
        self.assertRegex(
            output,
            r"(?m)^R(?:an|un)\s+10\s+tests\b",
        )

        sys.stdout.write("\n" + output)


if __name__ == "__main__":
    unittest.main()
