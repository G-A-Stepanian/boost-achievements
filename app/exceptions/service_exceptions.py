"""Карты преобразования базовых исключений в доменные.

Сервисный слой генерирует базовые исключения и указывает доменный код.
HTTP-роутер использует эти карты, чтобы вернуть клиенту
осмысленное доменное исключение.
"""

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
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
)


# Карта для потока каталога достижений.
ACHIEVEMENT_CODE_MAP: dict[str, type[AchievementException]] = {
    "ACHIEVEMENT_NOT_FOUND": AchievementNotFound,
    "REGISTRY_ERROR": AchievementRegistryFormatError,
}


ACHIEVEMENT_EXCEPTION_MAP: dict[
    type[Exception],
    type[AchievementException],
] = {
    NotFoundException: AchievementNotFound,
    IncorrectFormatInRegistryException: AchievementRegistryFormatError,
}


ACHIEVEMENT_DEFAULT_EXCEPTION = AchievementException


# Карта для потока выдачи ачивок и истории выдач.
ACHIEVEMENT_AWARD_CODE_MAP: dict[str, type[AchievementException]] = {
    "ACHIEVEMENT_NOT_FOUND": AchievementNotFound,
    "ACHIEVEMENT_NOT_ACTIVE": AchievementNotActive,
    "EMPLOYEE_NOT_FOUND": EmployeeNotFound,
    "REGISTRY_ERROR": AchievementRegistryFormatError,
    "AWARD_PERMISSION_ERROR": AwardPermissionError,
}


ACHIEVEMENT_AWARD_EXCEPTION_MAP: dict[
    type[Exception],
    type[AchievementException],
] = {
    NotFoundException: AchievementNotFound,
    FailedValidationException: AchievementNotActive,
    ForbiddenException: AwardPermissionError,
    IncorrectFormatInRegistryException: AchievementRegistryFormatError,
}


ACHIEVEMENT_AWARD_DEFAULT_EXCEPTION = AchievementException
