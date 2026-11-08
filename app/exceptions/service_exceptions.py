"""Карты преобразования базовых исключений в доменные.

Преобразование по коду выполняется раньше преобразования по типу.

REGISTRY_ERROR соответствует общей доменной ошибке Registry.
Её HTTP-категория передаётся из базового исключения.
"""

from app.exceptions.achievement_exceptions import (
    AchievementAwardNotFound,
    AchievementEntityExists,
    AchievementException,
    AchievementNotActive,
    AchievementNotFound,
    AchievementRegistryError,
    AchievementRegistryFormatError,
    AwardPermissionError,
    EmployeeNotFound,
)
from app.exceptions.main_exceptions import (
    AlreadyExistsException,
    FailedValidationException,
    ForbiddenException,
    NotFoundException,
)
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
    RegistryInteractionException,
    RegistryTimeoutException,
    RegistryUnavailableException,
)


# Общая ошибка Registry не должна автоматически считаться
# исключительно ошибкой формата ответа.
ACHIEVEMENT_CODE_MAP: dict[str, type[AchievementException]] = {
    "ACHIEVEMENT_NOT_FOUND": AchievementNotFound,
    "ENTITY_EXISTS": AchievementEntityExists,
    "REGISTRY_ERROR": AchievementRegistryError,
}

ACHIEVEMENT_EXCEPTION_MAP: dict[
    type[Exception],
    type[AchievementException],
] = {
    NotFoundException: AchievementNotFound,
    AlreadyExistsException: AchievementEntityExists,
    IncorrectFormatInRegistryException: AchievementRegistryFormatError,
    RegistryInteractionException: AchievementRegistryError,
    RegistryUnavailableException: AchievementRegistryError,
    RegistryTimeoutException: AchievementRegistryError,
}

ACHIEVEMENT_DEFAULT_EXCEPTION = AchievementException


# Код отсутствующей выдачи отделён от кода отсутствующего шаблона.
# Сценарий отмены выдачи этим изменением не развивается.
ACHIEVEMENT_AWARD_CODE_MAP: dict[
    str,
    type[AchievementException],
] = {
    "ACHIEVEMENT_NOT_FOUND": AchievementNotFound,
    "ACHIEVEMENT_AWARD_NOT_FOUND": AchievementAwardNotFound,
    "ACHIEVEMENT_NOT_ACTIVE": AchievementNotActive,
    "EMPLOYEE_NOT_FOUND": EmployeeNotFound,
    "ENTITY_EXISTS": AchievementEntityExists,
    "REGISTRY_ERROR": AchievementRegistryError,
    "AWARD_PERMISSION_ERROR": AwardPermissionError,
}

ACHIEVEMENT_AWARD_EXCEPTION_MAP: dict[
    type[Exception],
    type[AchievementException],
] = {
    NotFoundException: AchievementNotFound,
    FailedValidationException: AchievementNotActive,
    ForbiddenException: AwardPermissionError,
    AlreadyExistsException: AchievementEntityExists,
    IncorrectFormatInRegistryException: AchievementRegistryFormatError,
    RegistryInteractionException: AchievementRegistryError,
    RegistryUnavailableException: AchievementRegistryError,
    RegistryTimeoutException: AchievementRegistryError,
}

ACHIEVEMENT_AWARD_DEFAULT_EXCEPTION = AchievementException
