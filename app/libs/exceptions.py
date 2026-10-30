"""Утилиты преобразования базовых исключений в доменные.

Правило архитектуры:

1. Сервисный слой генерирует или пробрасывает базовое исключение.
2. HTTP-роут преобразует его в доменное исключение.
3. Клиент получает доменный прикладной код и понятное сообщение.
"""

import inspect
from collections.abc import Mapping

from app.exceptions.main_exceptions import ServiceException


def _extract_service_code(exception: Exception) -> str | None:
    """Извлекает прикладной код из ServiceException."""

    if isinstance(exception, ServiceException):
        return exception.code

    return None


def _extract_service_message(exception: Exception) -> str | None:
    """Извлекает сообщение из ServiceException."""

    if isinstance(exception, ServiceException):
        return exception.detail.get("message")

    return None


def _create_exception(
    exception_class: type[ServiceException],
    code: str | None,
    message: str | None,
) -> ServiceException:
    """Создаёт доменное исключение с сохранением кода, если возможно.

    Доменные классы могут иметь фиксированный код и принимать
    только message. Поэтому сначала пытаемся передать и код,
    и сообщение. Если сигнатура класса это не поддерживает,
    создаём исключение без аргументов.
    """

    try:
        signature = inspect.signature(exception_class)
        signature.bind(code=code, message=message)
    except (TypeError, ValueError):
        return exception_class()

    return exception_class(code=code, message=message)


def raise_from_code(
    exception: Exception,
    code_map: Mapping[str, type[ServiceException]],
    default: type[ServiceException],
    exception_map: Mapping[type[Exception], type[ServiceException]]
    | None = None,
) -> None:
    """Преобразует исключение в доменное по коду, а затем по типу.

    Порядок преобразования:

    1. Если у базового исключения есть код из code_map,
       используется соответствующий доменный класс.
    2. Если кода нет или он неизвестен, проверяется exception_map
       по точному типу исходного исключения.
    3. Если тип тоже не найден, используется доменное исключение
       по умолчанию с сохранением исходного кода.
    """

    code = _extract_service_code(exception)
    message = _extract_service_message(exception)

    if code and code in code_map:
        raise code_map[code]() from exception

    if exception_map and type(exception) in exception_map:
        raise exception_map[type(exception)]() from exception

    domain_exception = _create_exception(
        exception_class=default,
        code=code,
        message=message,
    )

    raise domain_exception from exception


def raise_from_exception(
    exception: Exception,
    exception_map: Mapping[type[Exception], type[ServiceException]],
    default: type[ServiceException],
) -> None:
    """Преобразует исключение в доменное по типу.

    Сначала ищется точное совпадение типа. Если его нет,
    используется доменное исключение по умолчанию.
    """

    exception_class = exception_map.get(type(exception), default)

    raise exception_class from exception
