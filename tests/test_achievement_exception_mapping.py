"""Проверки доменного преобразования ошибок каталога.

Общий REGISTRY_ERROR не означает только ошибку формата.
HTTP-категории 424, 503 и 504 должны сохраняться.
"""

import unittest

from app.exceptions.achievement_exceptions import (
    AchievementException,
    AchievementNotFound,
    AchievementRegistryError,
    AchievementRegistryFormatError,
)
from app.exceptions.main_exceptions import (
    FailedDependencyException,
    NotFoundException,
)
from app.exceptions.service_exceptions import (
    ACHIEVEMENT_CODE_MAP,
    ACHIEVEMENT_DEFAULT_EXCEPTION,
    ACHIEVEMENT_EXCEPTION_MAP,
)
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
    RegistryTimeoutException,
    RegistryUnavailableException,
)
from app.libs.exceptions import raise_from_code, raise_from_exception


class AchievementCatalogMappingTests(unittest.TestCase):
    """Проверить коды, HTTP-категории и исходные причины."""

    def test_hidden_or_missing_achievement_is_converted(self):
        """Отсутствие шаблона сохраняет доменный HTTP 404."""

        source = NotFoundException(
            code="ACHIEVEMENT_NOT_FOUND",
            message="Ачивка не найдена",
        )

        with self.assertRaises(AchievementNotFound) as caught:
            raise_from_code(
                source,
                ACHIEVEMENT_CODE_MAP,
                ACHIEVEMENT_DEFAULT_EXCEPTION,
            )

        self.assertEqual(
            caught.exception.code,
            "ACHIEVEMENT_NOT_FOUND",
        )
        self.assertEqual(caught.exception.status_code, 404)
        self.assertIsInstance(caught.exception, AchievementException)
        self.assertIs(caught.exception.__cause__, source)

    def test_registry_error_is_converted_by_code(self):
        """Общая ошибка зависимости получает REGISTRY_ERROR и 424."""

        source = FailedDependencyException(
            code="REGISTRY_ERROR",
            message="Ошибка при взаимодействии с реестром",
        )

        with self.assertRaises(AchievementRegistryError) as caught:
            raise_from_code(
                source,
                ACHIEVEMENT_CODE_MAP,
                ACHIEVEMENT_DEFAULT_EXCEPTION,
            )

        self.assertEqual(caught.exception.code, "REGISTRY_ERROR")
        self.assertEqual(caught.exception.status_code, 424)
        self.assertIs(caught.exception.__cause__, source)

    def test_registry_format_error_is_converted_by_type(self):
        """Точное преобразование формата сохраняет отдельный класс."""

        source = IncorrectFormatInRegistryException()

        with self.assertRaises(
            AchievementRegistryFormatError,
        ) as caught:
            raise_from_exception(
                source,
                ACHIEVEMENT_EXCEPTION_MAP,
                ACHIEVEMENT_DEFAULT_EXCEPTION,
            )

        self.assertEqual(caught.exception.code, "REGISTRY_ERROR")
        self.assertEqual(caught.exception.status_code, 424)
        self.assertIs(caught.exception.__cause__, source)

    def test_registry_availability_categories_are_preserved(self):
        """REGISTRY_ERROR не должен сводить 503/504 к 424."""

        for source, expected_status in (
            (RegistryUnavailableException(), 503),
            (RegistryTimeoutException(), 504),
        ):
            with self.subTest(status=expected_status):
                with self.assertRaises(
                    AchievementRegistryError,
                ) as caught:
                    raise_from_code(
                        source,
                        ACHIEVEMENT_CODE_MAP,
                        ACHIEVEMENT_DEFAULT_EXCEPTION,
                    )

                self.assertEqual(
                    caught.exception.status_code,
                    expected_status,
                )
                self.assertEqual(
                    caught.exception.code,
                    "REGISTRY_ERROR",
                )
                self.assertIs(caught.exception.__cause__, source)

    def test_unknown_code_is_preserved(self):
        """Объявленная сервисная ошибка сохраняет код и статус."""

        source = NotFoundException(
            code="UNKNOWN_ACHIEVEMENT_CODE",
            message="Неизвестная ситуация",
        )

        with self.assertRaises(AchievementException) as caught:
            raise_from_code(
                source,
                ACHIEVEMENT_CODE_MAP,
                ACHIEVEMENT_DEFAULT_EXCEPTION,
            )

        self.assertEqual(
            caught.exception.code,
            "UNKNOWN_ACHIEVEMENT_CODE",
        )
        self.assertEqual(caught.exception.status_code, 404)
        self.assertIs(caught.exception.__cause__, source)

    def test_programming_error_is_safe_internal_error(self):
        """Программная ошибка не становится ошибкой Registry."""

        source = RuntimeError("private-error-marker")

        with self.assertRaises(AchievementException) as caught:
            raise_from_code(
                source,
                ACHIEVEMENT_CODE_MAP,
                ACHIEVEMENT_DEFAULT_EXCEPTION,
            )

        self.assertEqual(caught.exception.status_code, 500)
        self.assertEqual(
            caught.exception.code,
            "INTERNAL_SERVER_ERROR",
        )
        self.assertNotIn(
            "private-error-marker",
            str(caught.exception.detail),
        )
        self.assertIs(caught.exception.__cause__, source)


if __name__ == "__main__":
    unittest.main()
