"""Преобразование базовых исключений в доменные.

Сохраняется порядок:
1. По прикладному коду.
2. По точному типу.
3. В доменное исключение по умолчанию.

Если доменный класс принимает status_code, сохраняется
HTTP-категория исходного ServiceException.

Непредвиденная программная ошибка получает безопасные
INTERNAL_SERVER_ERROR и HTTP 500.
"""

import inspect
from collections.abc import Mapping

from app.exceptions.main_exceptions import ServiceException


def _extract_service_code(exception: Exception) -> str | None:
    """Извлечь прикладной код объявленного сервисного исключения."""

    if isinstance(exception, ServiceException):
        return exception.code

    return None


def _extract_service_message(exception: Exception) -> str | None:
    """Извлечь сообщение объявленного сервисного исключения."""

    if isinstance(exception, ServiceException):
        detail = exception.detail

        if isinstance(detail, dict):
            return detail.get("message")

    return None


def _source_details(
    exception: Exception,
) -> tuple[int, str | None, str | None]:
    """Получить категорию и данные исходного исключения.

    Произвольные исключения не считаются ошибками Registry.
    Их исходный текст не включается в публичное сообщение.

    Причина сохраняется отдельно через цепочку __cause__.
    """

    if isinstance(exception, ServiceException):
        return (
            exception.status_code,
            _extract_service_code(exception),
            _extract_service_message(exception),
        )

    return (
        500,
        "INTERNAL_SERVER_ERROR",
        "Внутренняя ошибка компонентов сервера",
    )


def _create_exception(
    exception_class: type[ServiceException],
    code: str | None,
    message: str | None,
    status_code: int = 500,
    *,
    preserve_details: bool = True,
) -> ServiceException:
    """Создать доменное исключение с поддерживаемыми аргументами.

    Известные доменные классы сами задают код и сообщение.
    Для них preserve_details=False.

    status_code передаётся только классам, которые его принимают.
    Это позволяет сохранить 503/504 для общего REGISTRY_ERROR,
    не меняя конструкторы фиксированных ошибок вроде NotFound.
    """

    try:
        signature = inspect.signature(exception_class)
    except (TypeError, ValueError):
        return exception_class()

    parameters = signature.parameters
    kwargs = {}

    if "status_code" in parameters:
        kwargs["status_code"] = status_code

    if preserve_details:
        if "code" in parameters:
            kwargs["code"] = code

        if "message" in parameters:
            kwargs["message"] = message

    try:
        signature.bind(**kwargs)
    except TypeError:
        return exception_class()

    # Ошибку внутри конструктора не подавляем:
    # она указывает на проблему реализации преобразования.
    return exception_class(**kwargs)


def raise_from_code(
    exception: Exception,
    code_map: Mapping[str, type[ServiceException]],
    default: type[ServiceException],
    exception_map: Mapping[type[Exception], type[ServiceException]]
    | None = None,
) -> None:
    """Преобразовать исключение по коду, затем по точному типу."""

    status_code, code, message = _source_details(exception)

    if code and code in code_map:
        domain_exception = _create_exception(
            exception_class=code_map[code],
            code=code,
            message=message,
            status_code=status_code,
            preserve_details=False,
        )
        raise domain_exception from exception

    if exception_map and type(exception) in exception_map:
        domain_exception = _create_exception(
            exception_class=exception_map[type(exception)],
            code=code,
            message=message,
            status_code=status_code,
            preserve_details=False,
        )
        raise domain_exception from exception

    domain_exception = _create_exception(
        exception_class=default,
        code=code,
        message=message,
        status_code=status_code,
        preserve_details=True,
    )
    raise domain_exception from exception


def raise_from_exception(
    exception: Exception,
    exception_map: Mapping[type[Exception], type[ServiceException]],
    default: type[ServiceException],
) -> None:
    """Преобразовать исключение по точному типу либо через default."""

    status_code, code, message = _source_details(exception)
    exception_class = exception_map.get(type(exception))

    if exception_class is not None:
        domain_exception = _create_exception(
            exception_class=exception_class,
            code=code,
            message=message,
            status_code=status_code,
            preserve_details=False,
        )
    else:
        domain_exception = _create_exception(
            exception_class=default,
            code=code,
            message=message,
            status_code=status_code,
            preserve_details=True,
        )

    raise domain_exception from exception
