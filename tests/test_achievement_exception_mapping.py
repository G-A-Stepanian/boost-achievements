"""Проверки преобразования исключений каталога достижений."""

import unittest

from app.exceptions.achievement_exceptions import (
    AchievementException,
    AchievementNotFound,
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
)
from app.libs.exceptions import raise_from_code, raise_from_exception


class AchievementCatalogMappingTests(unittest.TestCase):
    """Проверки доменных ошибок каталога ачивок."""

    def test_hidden_or_missing_achievement_is_converted(self):
        """Отсутствие или скрытие ачивки получает доменный код."""

        source = NotFoundException(
            code="ACHIEVEMENT_NOT_FOUND",
            message="Ачивка не найдена",
        )

        with self.assertRaises(AchievementNotFound) as context:
            raise_from_code(
                source,
                ACHIEVEMENT_CODE_MAP,
                ACHIEVEMENT_DEFAULT_EXCEPTION,
            )

        self.assertEqual(context.exception.code, "ACHIEVEMENT_NOT_FOUND")
        self.assertIsInstance(context.exception, AchievementException)
        self.assertIsInstance(context.exception.__cause__, NotFoundException)

    def test_registry_format_error_is_converted_by_code(self):
        """Ошибка Registry с доменным кодом получает REGISTRY_ERROR."""

        source = FailedDependencyException(
            code="REGISTRY_ERROR",
            message="Ошибка при взаимодействии с реестром",
        )

        with self.assertRaises(AchievementRegistryFormatError) as context:
            raise_from_code(
                source,
                ACHIEVEMENT_CODE_MAP,
                ACHIEVEMENT_DEFAULT_EXCEPTION,
            )

        self.assertEqual(context.exception.code, "REGISTRY_ERROR")
        self.assertIsInstance(
            context.exception,
            AchievementRegistryFormatError,
        )
        self.assertIsInstance(
            context.exception.__cause__,
            FailedDependencyException,
        )

    def test_registry_format_error_is_converted_by_type(self):
        """Базовая ошибка Registry преобразуется по типу."""

        source = IncorrectFormatInRegistryException()

        with self.assertRaises(AchievementRegistryFormatError) as context:
            raise_from_exception(
                source,
                ACHIEVEMENT_EXCEPTION_MAP,
                ACHIEVEMENT_DEFAULT_EXCEPTION,
            )

        self.assertEqual(context.exception.code, "REGISTRY_ERROR")

    def test_unknown_code_is_preserved(self):
        """Неизвестный код не должен превращаться в REGISTRY_ERROR."""

        source = NotFoundException(
            code="UNKNOWN_ACHIEVEMENT_CODE",
            message="Неизвестная ситуация",
        )

        with self.assertRaises(AchievementException) as context:
            raise_from_code(
                source,
                ACHIEVEMENT_CODE_MAP,
                ACHIEVEMENT_DEFAULT_EXCEPTION,
            )

        self.assertEqual(
            context.exception.code,
            "UNKNOWN_ACHIEVEMENT_CODE",
        )
        self.assertIsInstance(context.exception.__cause__, NotFoundException)


if __name__ == "__main__":
    unittest.main()
