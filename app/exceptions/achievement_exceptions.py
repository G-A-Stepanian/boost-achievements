"""Доменные исключения сервиса достижений Boost.

Эти классы используются в HTTP-роутерах.
Сервисный слой генерирует базовые исключения с доменным кодом,
а роут преобразует их через карты в service_exceptions.py.
"""

from fastapi import status

from app.exceptions.main_exceptions import ServiceException


class AchievementException(ServiceException):
    """Базовое доменное исключение каталога и выдач ачивок."""

    def __init__(
        self,
        status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR,
        code: str | None = None,
        message: str | None = None,
    ):
        super().__init__(
            status_code=status_code,
            code=code,
            message=message,
        )


class AchievementNotFound(AchievementException):
    """Ачивка не найдена или недоступна в текущем проекте."""

    def __init__(
        self,
        message: str = "Ачивка не найдена",
    ):
        super().__init__(
            status_code=status.HTTP_404_NOT_FOUND,
            code="ACHIEVEMENT_NOT_FOUND",
            message=message,
        )


class AchievementNotActive(AchievementException):
    """Выдавать можно только активные ачивки."""

    def __init__(
        self,
        message: str = "Выдавать можно только активные ачивки",
    ):
        super().__init__(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="ACHIEVEMENT_NOT_ACTIVE",
            message=message,
        )


class AchievementRegistryFormatError(AchievementException):
    """Registry вернул данные, не соответствующие контракту Boost."""

    def __init__(
        self,
        message: str = "Ошибка при взаимодействии с реестром",
    ):
        super().__init__(
            status_code=status.HTTP_424_FAILED_DEPENDENCY,
            code="REGISTRY_ERROR",
            message=message,
        )


class EmployeeNotFound(AchievementException):
    """Сотрудник не найден в указанной организации."""

    def __init__(
        self,
        message: str = "Сотрудник не найден в указанной организации",
    ):
        super().__init__(
            status_code=status.HTTP_404_NOT_FOUND,
            code="EMPLOYEE_NOT_FOUND",
            message=message,
        )


class AwardPermissionError(AchievementException):
    """Операция с выдачами недоступна в текущем контексте."""

    def __init__(
        self,
        message: str = "Операция с выдачами ачивок недоступна",
    ):
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            code="AWARD_PERMISSION_ERROR",
            message=message,
        )
