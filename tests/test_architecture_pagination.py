"""Run pagination integration tests with auth enabled before any app import."""

import os
import subprocess
import sys
import unittest
from pathlib import Path


class ArchitecturePaginationIsolatedTests(unittest.TestCase):
    def test_architecture_pagination_in_separate_process(self):
        root = Path(__file__).resolve().parents[1]
        environment = os.environ.copy()
        environment["AUTH_ENABLED"] = "true"
        result = subprocess.run(
            [
                sys.executable, "-m", "unittest", "discover",
                "-s", "tests", "-p", "architecture_pagination_scenarios.py", "-v",
            ],
            cwd=root,
            env=environment,
            capture_output=True,
            text=True,
            timeout=120,
        )
        output = result.stdout + result.stderr
        sys.stdout.write("\n" + output)
        self.assertEqual(result.returncode, 0, output)
        self.assertRegex(output, r"(?m)^R(?:an|un)\s+[1-9][0-9]*\s+tests?\s+in\s+")
        self.assertIn("test_blocked_access_does_not_call_registry", output)
        self.assertNotIn("skipped", output.lower())


if __name__ == "__main__":
    unittest.main()
