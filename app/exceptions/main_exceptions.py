"""Базовые исключения сервиса Boost.

Доменные исключения не создаются в сервисном слое.
Сервис указывает только доменный код в базовом исключении,
а HTTP-роут преобразует его в доменный класс через карту.
"""

from fastapi import HTTPException, status
from fastapi.encoders import jsonable_encoder

from app.schemas.base.response_schemas import ResponseDetail


class ServiceException(HTTPException):
    """Базовое исключение всех ошибок сервиса.

    Хранит прикладной код отдельно, чтобы роут мог преобразовать
    базовое исключение в доменное по карте кодов.
    """

    def __init__(
        self,
        status_code: int = 500,
        code: str | None = None,
        message: str | None = None,
    ):
        # Важно: status_code нужно сохранить до вызова HTTPException,
        # потому что далее он передаётся через self.status_code.
        self.status_code = status_code

        # Сохраняем код как атрибут: он нужен утилитам преобразования
        # исключений в роутерах.
        self.code = code

        self._detail = ResponseDetail(code=code, message=message)

        super().__init__(
            status_code=self.status_code,
            detail=jsonable_encoder(self._detail),
        )


class InternalException(ServiceException):
    """Внутренняя ошибка компонентов сервера."""

    def __init__(
        self,
        code: str = "INTERNAL_SERVER_ERROR",
        message: str = "Внутренняя ошибка компонентов сервера",
    ):
        super().__init__(code=code, message=message)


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
    """Зависимый компонент вернул ошибку или недоступен."""

    def __init__(
        self,
        code: str = "FAILED_DEPENDENCY",
        message: str = "Ошибка при взаимодействии с зависимым компонентом",
    ):
        super().__init__(
            status_code=status.HTTP_424_FAILED_DEPENDENCY,
            code=code,
            message=message,
        )


class NotImplementedException(ServiceException):
    """Функциональность не реализована."""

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
    """Нарушено бизнес-правило или недопустимый переход состояния."""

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
    """Объект с такими идентифицирующими данными уже существует."""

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
    """Объект успешно удалён."""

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
