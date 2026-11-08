"""Доменные исключения каталога и выдач Boost.

Доменные ошибки формируются на HTTP-границе.
Ошибки Registry сохраняют категории 424, 503 и 504,
не меняя прикладной код REGISTRY_ERROR.
"""

from fastapi import status

from app.exceptions.main_exceptions import ServiceException


class AchievementException(ServiceException):
    """Базовое доменное исключение Boost."""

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
    """Шаблон ачивки не найден или недоступен."""

    def __init__(self, message: str = "Ачивка не найдена"):
        super().__init__(
            status_code=status.HTTP_404_NOT_FOUND,
            code="ACHIEVEMENT_NOT_FOUND",
            message=message,
        )


class AchievementAwardNotFound(AchievementException):
    """Не найден конкретный факт выдачи, а не шаблон ачивки."""

    def __init__(
        self,
        message: str = "Факт выдачи ачивки не найден",
    ):
        super().__init__(
            status_code=status.HTTP_404_NOT_FOUND,
            code="ACHIEVEMENT_AWARD_NOT_FOUND",
            message=message,
        )


class AchievementNotActive(AchievementException):
    """Шаблон недоступен для новой выдачи."""

    def __init__(
        self,
        message: str = "Выдавать можно только активные ачивки",
    ):
        super().__init__(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="ACHIEVEMENT_NOT_ACTIVE",
            message=message,
        )


class AchievementRegistryError(AchievementException):
    """Общая ошибка Registry с сохранением HTTP-категории.

    Сообщение выбирается сервером по классифицированному статусу.
    Сырые сообщения Registry этот класс не принимает.
    """

    def __init__(
        self,
        status_code: int = status.HTTP_424_FAILED_DEPENDENCY,
    ):
        messages = {
            status.HTTP_424_FAILED_DEPENDENCY: (
                "Ошибка при взаимодействии с реестром"
            ),
            status.HTTP_503_SERVICE_UNAVAILABLE: (
                "Сервис реестров недоступен"
            ),
            status.HTTP_504_GATEWAY_TIMEOUT: (
                "Истёк таймаут обращения к сервису реестров"
            ),
        }

        if status_code not in messages:
            # Неверная категория является ошибкой реализации
            # преобразования, а не отсутствием предметной записи.
            raise ValueError(
                "Недопустимый HTTP-статус доменной ошибки Registry"
            )

        super().__init__(
            status_code=status_code,
            code="REGISTRY_ERROR",
            message=messages[status_code],
        )


class AchievementRegistryFormatError(AchievementException):
    """Конкретная ошибка формата ответа Registry.

    Класс сохраняется для существующих импортов и преобразования
    по точному типу IncorrectFormatInRegistryException.
    """

    def __init__(
        self,
        message: str = "Ошибка при взаимодействии с реестром",
    ):
        super().__init__(
            status_code=status.HTTP_424_FAILED_DEPENDENCY,
            code="REGISTRY_ERROR",
            message=message,
        )


class AchievementEntityExists(AchievementException):
    """Стандартный конфликт данных операции записи."""

    def __init__(
        self,
        message: str = "Объект уже существует",
    ):
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            code="ENTITY_EXISTS",
            message=message,
        )


class EmployeeNotFound(AchievementException):
    """Получатель не найден в указанной организации."""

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
    """Операция выдачи недоступна в текущем контексте."""

    def __init__(
        self,
        message: str = "Операция с выдачами ачивок недоступна",
    ):
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            code="AWARD_PERMISSION_ERROR",
            message=message,
        )
