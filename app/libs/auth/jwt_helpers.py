"""Безопасный разбор JWT и прав сервиса без запросов к Церберу."""

import time

import jwt
from jwt.exceptions import InvalidTokenError

from app.config import settings
from app.exceptions.main_exceptions import ForbiddenException


def normalize_public_key(key: str | bytes | None = None) -> bytes:
    """Приводим ключ из настроек или аргумента к единому PEM-представлению."""
    value = settings.ACCESS_TOKEN_PUBLIC_KEY if key is None else key

    if isinstance(value, bytes):
        value = value.decode("utf-8")

    if not isinstance(value, str):
        raise ValueError("Public key must be a string or bytes")

    return (
        value
        .replace("\\r\\n", "\n")
        .replace("\\r", "\n")
        .replace("\\n", "\n")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .strip()
        .encode("utf-8")
    )


def get_token_from_request(request) -> str:
    """Принимаем только схему Bearer; заголовок никогда не журналируем."""
    header = request.headers.get("Authorization")

    if not isinstance(header, str):
        raise ForbiddenException()

    parts = header.split()

    if (
        len(parts) != 2
        or parts[0].lower() != "bearer"
        or not parts[1]
    ):
        raise ForbiddenException()

    return parts[1]


def decode_verified_payload(
    token: str,
    public_key: str | bytes | None = None,
    jwt_algorithm: str | None = None,
) -> dict:
    """Проверяем подпись, обязательный срок действия и объектный sub."""
    if not isinstance(token, str) or not token.strip():
        raise ForbiddenException()

    algorithm = (
        settings.JWT_ALGORITHM
        if jwt_algorithm is None
        else jwt_algorithm
    )

    # Алгоритм берём из доверенной настройки, а не из заголовка JWT.
    if not isinstance(algorithm, str) or algorithm.lower() == "none":
        raise ForbiddenException()

    key = normalize_public_key(public_key)

    try:
        payload = jwt.decode(
            token,
            key=key,
            algorithms=[algorithm],
            options={
                "require": ["exp", "sub"],
                "verify_signature": True,
                "verify_exp": True,
            },
        )
    except InvalidTokenError:
        # Клиент получает безопасный отказ без токена и деталей проверки.
        raise ForbiddenException() from None

    # Контракт Центра пользователей использует объект, а не строку в sub.
    if not isinstance(payload.get("sub"), dict):
        raise ForbiddenException()

    # Контракт срока действия фиксируем как целое число секунд Unix.
    # Отдельно исключаем bool, который в Python является подклассом int.
    expiration = payload.get("exp")
    if isinstance(expiration, bool) or not isinstance(expiration, int):
        raise ForbiddenException()

    if expiration <= time.time():
        raise ForbiddenException()

    return payload


def get_all_info(
    token: str,
    public_key: str | bytes | None = None,
    jwt_algorithm: str | None = None,
) -> dict:
    """Возвращаем sub только после полной проверки JWT."""
    payload = decode_verified_payload(token, public_key, jwt_algorithm)
    return payload["sub"]


def validate_token(
    token: str,
    public_key: str | bytes | None = None,
    jwt_algorithm: str | None = None,
) -> int:
    """Сохраняем прежний интерфейс: возвращаем остаток срока действия."""
    payload = decode_verified_payload(token, public_key, jwt_algorithm)
    return int(payload["exp"] - time.time())


def get_service_values(all_data) -> set[str]:
    """Извлекаем массив строк только для текущего SERVICE_NAME."""
    # Отсутствие permissions или groups означает отсутствие назначений.
    if all_data is None:
        return set()

    if not isinstance(all_data, dict):
        raise ForbiddenException()

    service_name = settings.SERVICE_NAME
    if not isinstance(service_name, str) or not service_name.strip():
        raise ForbiddenException()

    if service_name not in all_data:
        return set()

    values = all_data[service_name]

    # Словари не превращаем в разрешения: значения false не должны
    # случайно интерпретироваться как наличие права.
    if not isinstance(values, list):
        raise ForbiddenException()

    if any(
        not isinstance(value, str) or not value.strip()
        for value in values
    ):
        raise ForbiddenException()

    # Регистр не меняем: сохраняем точное представление прав из токена.
    return set(values)
