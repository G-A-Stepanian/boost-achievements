"""Базовые исключения сервиса Boost.

Прикладной сервис создаёт базовые исключения.
HTTP-роутер преобразует их в доменные исключения.

HTTP-статус и прикладной код являются независимыми:
REGISTRY_ERROR может сопровождаться статусом 424, 503 или 504.
"""

from fastapi import HTTPException, status
from fastapi.encoders import jsonable_encoder

from app.schemas.base.response_schemas import ResponseDetail


class ServiceException(HTTPException):
    """Базовая ошибка с HTTP-статусом и прикладным кодом."""

    def __init__(
        self,
        status_code: int = 500,
        code: str | None = None,
        message: str | None = None,
    ):
        self.status_code = status_code
        self.code = code
        self._detail = ResponseDetail(
            code=code,
            message=message,
        )

        super().__init__(
            status_code=self.status_code,
            detail=jsonable_encoder(self._detail),
        )


class InternalException(ServiceException):
    """Непредвиденная внутренняя ошибка backend."""

    def __init__(
        self,
        code: str = "INTERNAL_SERVER_ERROR",
        message: str = "Внутренняя ошибка компонентов сервера",
    ):
        super().__init__(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            code=code,
            message=message,
        )


class BadRequestException(ServiceException):
    """Ошибка форматного контроля входных данных."""

    def __init__(
        self,
        code: str = "BAD_REQUEST",
        message: str = "Ошибка форматного контроля",
    ):
        super().__init__(
            status_code=status.HTTP_400_BAD_REQUEST,
            code=code,
            message=message,
        )


class ForbiddenException(ServiceException):
    """Доступ к операции запрещён."""

    def __init__(
        self,
        code: str = "FORBIDDEN",
        message: str = "Доступ запрещен",
    ):
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            code=code,
            message=message,
        )


class NotFoundException(ServiceException):
    """Запрошенный объект не найден."""

    def __init__(
        self,
        code: str = "NOT_FOUND",
        message: str = "Объект не найден",
    ):
        super().__init__(
            status_code=status.HTTP_404_NOT_FOUND,
            code=code,
            message=message,
        )


class FailedValidationException(ServiceException):
    """Ошибка логического контроля данных."""

    def __init__(
        self,
        code: str = "FAILED_VALIDATION",
        message: str = "Ошибка логического контроля",
    ):
        super().__init__(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code=code,
            message=message,
        )


class NotAcceptableException(ServiceException):
    """Нарушена целостность пакета данных."""

    def __init__(
        self,
        code: str = "NOT_ACCEPTABLE",
        message: str = "Ошибка контроля целостности пакета данных",
    ):
        super().__init__(
            status_code=status.HTTP_406_NOT_ACCEPTABLE,
            code=code,
            message=message,
        )


class FailedDependencyException(ServiceException):
    """Ошибка взаимодействия с зависимым компонентом."""

    def __init__(
        self,
        code: str = "FAILED_DEPENDENCY",
        message: str = (
            "Ошибка при взаимодействии с зависимым компонентом"
        ),
    ):
        super().__init__(
            status_code=status.HTTP_424_FAILED_DEPENDENCY,
            code=code,
            message=message,
        )


class ServiceUnavailableException(ServiceException):
    """Внешний компонент недоступен."""

    def __init__(
        self,
        code: str = "SERVICE_ERROR",
        message: str = "Внешний компонент недоступен",
    ):
        super().__init__(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code=code,
            message=message,
        )


class GatewayTimeoutException(ServiceException):
    """Истёк таймаут обращения к внешнему компоненту."""

    def __init__(
        self,
        code: str = "SERVICE_ERROR",
        message: str = "Таймаут при обращении к внешнему компоненту",
    ):
        super().__init__(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            code=code,
            message=message,
        )


class NotImplementedException(ServiceException):
    """Функциональность не реализована или больше не поддерживается."""

    def __init__(
        self,
        code: str = "NOT_IMPLEMENTED",
        message: str = "Функциональность не реализована",
    ):
        super().__init__(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            code=code,
            message=message,
        )


class BadLogicException(ServiceException):
    """Нарушено бизнес-правило."""

    def __init__(
        self,
        code: str = "FAILED_VALIDATION",
        message: str = "Ошибка логического контроля",
    ):
        super().__init__(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code=code,
            message=message,
        )


class AlreadyExistsException(ServiceException):
    """Конфликт данных при выполнении операции."""

    def __init__(
        self,
        code: str = "ALREADY_EXISTS",
        message: str = "Объект уже существует",
    ):
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            code=code,
            message=message,
        )


class DeletedException(ServiceException):
    """Существующее представление успешного удаления.

    Поведение этого класса не меняется в рамках текущего этапа.
    Новые успешные операции не следует реализовывать исключениями.
    """

    def __init__(
        self,
        code: str = "DELETED",
        message: str = "Объект успешно удален",
    ):
        super().__init__(
            status_code=status.HTTP_204_NO_CONTENT,
            code=code,
            message=message,
        )
