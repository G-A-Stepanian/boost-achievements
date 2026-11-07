"""Запуск HTTP-проверок авторизации в отдельном Python-процессе."""

import os
import subprocess
import sys
import unittest
from pathlib import Path


class AuthHttpIsolatedTests(unittest.TestCase):
    def test_http_authorization_in_separate_process(self):
        root = Path(__file__).resolve().parents[1]

        # Меняем окружение только дочернего процесса.
        # Файл .env и настройки родительского процесса не изменяются.
        environment = os.environ.copy()
        environment["AUTH_ENABLED"] = "true"

        # Дочерний процесс запускает девять сценариев с настоящими
        # JWT-проверками и подменёнными Registry-клиентами.
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "unittest",
                "discover",
                "-s",
                "tests",
                "-p",
                "auth_http_scenarios.py",
                "-v",
            ],
            cwd=root,
            env=environment,
            capture_output=True,
            text=True,
            timeout=60,
        )

        output = result.stdout + result.stderr

        # Проверяем не только код возврата, но и обнаружение сценариев.
        self.assertEqual(result.returncode, 0, output)
        # Принимаем оба варианта сводки, сохраняя проверку числа тестов.
        self.assertRegex(output, r"(?m)^R(?:an|un)\s+9\s+tests\b")

        # Показываем результат дочерних тестов в терминале.
        sys.stdout.write("\n" + output)


if __name__ == "__main__":
    unittest.main()

