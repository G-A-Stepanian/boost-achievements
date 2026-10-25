"""Проверки преобразования базовых исключений в доменные.

Сервисный слой должно использовать базовые исключения с кодом.
Роутер преобразует их в доменные через карты service_exceptions.
"""

import unittest

from app.exceptions.achievement_exceptions import (
    AchievementException,
    AchievementNotActive,
    AchievementNotFound,
    AchievementRegistryFormatError,
    AwardPermissionError,
    EmployeeNotFound,
)
from app.exceptions.main_exceptions import (
    FailedValidationException,
    ForbiddenException,
    NotFoundException,
)
from app.exceptions.service_exceptions import (
    ACHIEVEMENT_AWARD_CODE_MAP,
    ACHIEVEMENT_AWARD_DEFAULT_EXCEPTION,
    ACHIEVEMENT_AWARD_EXCEPTION_MAP,
)
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
)
from app.libs.exceptions import raise_from_code, raise_from_exception


class RaiseFromCodeTests(unittest.TestCase):
    """Проверки преобразования по прикладному коду."""

    def assert_converts_to(self, source, expected_class, expected_code):
        """Проверяет класс, код и сохранение исходной причины."""

        with self.assertRaises(expected_class) as context:
            raise_from_code(
                source,
                ACHIEVEMENT_AWARD_CODE_MAP,
                ACHIEVEMENT_AWARD_DEFAULT_EXCEPTION,
            )

        self.assertEqual(context.exception.code, expected_code)
        self.assertIsInstance(context.exception, AchievementException)
        self.assertIsInstance(context.exception.__cause__, type(source))

    def test_achievement_not_found_is_converted(self):
        """Отсутствие ачивки получает доменный код."""

        self.assert_converts_to(
            NotFoundException(
                code="ACHIEVEMENT_NOT_FOUND",
                message="Ачивка не найдена в проекте",
            ),
            AchievementNotFound,
            "ACHIEVEMENT_NOT_FOUND",
        )

    def test_employee_not_found_is_converted(self):
        """Отсутствие сотрудника отличается от отсутствия ачивки."""

        self.assert_converts_to(
            NotFoundException(
                code="EMPLOYEE_NOT_FOUND",
                message="Сотрудник не найден в указанной организации",
            ),
            EmployeeNotFound,
            "EMPLOYEE_NOT_FOUND",
        )

    def test_inactive_achievement_is_converted(self):
        """Попытка выдать неактивную ачивку получает доменный код."""

        self.assert_converts_to(
            FailedValidationException(
                code="ACHIEVEMENT_NOT_ACTIVE",
                message="Выдавать можно только активные ачивки",
            ),
            AchievementNotActive,
            "ACHIEVEMENT_NOT_ACTIVE",
        )

    def test_permission_error_is_converted(self):
        """Ошибка настройки доступа получает доменный код."""

        self.assert_converts_to(
            ForbiddenException(
                code="AWARD_PERMISSION_ERROR",
                message="Выдача ачивок не настроена",
            ),
            AwardPermissionError,
            "AWARD_PERMISSION_ERROR",
        )

    def test_registry_format_error_is_converted_by_type(self):
        """Некорректный ответ Registry преобразуется по типу исключения."""

        source = IncorrectFormatInRegistryException()

        with self.assertRaises(AchievementRegistryFormatError) as context:
            raise_from_exception(
                source,
                ACHIEVEMENT_AWARD_EXCEPTION_MAP,
                ACHIEVEMENT_AWARD_DEFAULT_EXCEPTION,
            )

        self.assertEqual(context.exception.code, "REGISTRY_ERROR")
        self.assertIsInstance(context.exception, AchievementException)
        self.assertIsInstance(
            context.exception.__cause__,
            IncorrectFormatInRegistryException,
        )

    def test_unknown_code_uses_default_and_preserves_code(self):
        """Неизвестный код не должен теряться при преобразовании."""

        source = NotFoundException(
            code="UNKNOWN_CODE",
            message="Неизвестная ситуация",
        )

        with self.assertRaises(AchievementException) as context:
            raise_from_code(
                source,
                ACHIEVEMENT_AWARD_CODE_MAP,
                ACHIEVEMENT_AWARD_DEFAULT_EXCEPTION,
            )

        self.assertEqual(context.exception.code, "UNKNOWN_CODE")
        self.assertIsInstance(context.exception.__cause__, NotFoundException)


class RaiseFromExceptionTests(unittest.TestCase):
    """Проверки преобразования по типу исключения."""

    def test_not_found_is_converted_by_type(self):
        """Обычный NotFoundException преобразуется в AchievementNotFound."""

        source = NotFoundException(message="Объект не найден")

        with self.assertRaises(AchievementNotFound) as context:
            raise_from_exception(
                source,
                ACHIEVEMENT_AWARD_EXCEPTION_MAP,
                AchievementException,
            )

        self.assertEqual(
            context.exception.code,
            "ACHIEVEMENT_NOT_FOUND",
        )

    def test_unknown_exception_uses_default(self):
        """Неизвестный тип преобразуется в базовое доменное исключение."""

        source = RuntimeError("Непредвиденная ошибка")

        with self.assertRaises(AchievementException) as context:
            raise_from_exception(
                source,
                ACHIEVEMENT_AWARD_EXCEPTION_MAP,
                AchievementException,
            )

        self.assertIsInstance(context.exception.__cause__, RuntimeError)


if __name__ == "__main__":
    unittest.main()
