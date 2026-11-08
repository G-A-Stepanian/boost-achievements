"""Общее взаимодействие с Registry.

Порядок обработки:
1. Подготовить запрос.
2. Выполнить одну сетевую операцию.
3. Классифицировать транспортное исключение или HTTP-статус.
4. Разобрать ожидаемый успешный JSON.
5. Выполнить общую проверку структуры.

Предметную схему проверяют клиенты Achievement и Result.
Нестандартные ошибки по тексту сообщений не распознаются.
"""

from datetime import datetime
from uuid import UUID

import httpx
from fastapi import Request, status
from fastapi.encoders import jsonable_encoder

from app.config import settings
from app.exceptions.main_exceptions import (
    AlreadyExistsException,
    InternalException,
    NotFoundException,
)
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
    RegistryInteractionException,
    RegistryTimeoutException,
    RegistryUnavailableException,
)
from app.exceptions.sub_exceptions.not_found_exceptions import (
    RegistryObjectDeactivatedException,
)
from app.libs.date import get_midnight
from app.libs.nestorlog import nestor
from app.schemas.base.base_schemas import (
    LinkObject,
    RegistryObject,
    RegistryObjectStatus,
)
from app.services.base.utils import Method, Timeout


__version__ = "1.0.1"


def _is_single_object_operation(
    registry_name: str,
    object_id: UUID | None,
) -> bool:
    """Определить обращение к конкретной записи.

    Поддерживаются существующие формы:
    - registry_name="achievement", _id=UUID;
    - registry_name="result/<UUID>", _id=None.

    Отсутствие endpoint списка не считается пустой коллекцией.
    """

    if object_id is not None:
        return True

    last_segment = registry_name.strip("/").rsplit("/", 1)[-1]

    try:
        UUID(last_segment)
    except ValueError:
        return False

    return True


def _request_headers(
    request: Request,
    full_url: str,
) -> dict[str, str]:
    """Подготовить корреляцию и существующий Basic Auth.

    Пользовательский Bearer-токен не копируется в Registry.
    Неполная настройка credentials является внутренней
    ошибкой конфигурации backend.
    """

    headers = {}

    if "X-Session-ID" in request.headers:
        headers["X-Session-ID"] = request.headers["X-Session-ID"]

    username = settings.REGISTRY_BASIC_AUTH_USER
    password = settings.REGISTRY_BASIC_AUTH_PASSWORD

    if bool(username) != bool(password):
        raise InternalException()

    if username:
        auth_request = httpx.Request("GET", full_url)
        authorized_request = next(
            httpx.BasicAuth(username, password).auth_flow(auth_request),
        )
        headers["Authorization"] = authorized_request.headers[
            "Authorization"
        ]

    return headers


def _validate_success_body(
    response: httpx.Response,
    method: Method,
) -> dict | list[dict]:
    """Разобрать ожидаемый успешный ответ.

    null, строки и числа не соответствуют объектному/списочному
    контракту используемых операций Registry.

    DELETE возвращает объект деактивации. Поле message,
    если присутствует, должно быть строкой.
    """

    try:
        response_data = response.json()
    except ValueError as exc:
        raise IncorrectFormatInRegistryException() from exc

    if not isinstance(response_data, (dict, list)):
        raise IncorrectFormatInRegistryException()

    if isinstance(response_data, list) and any(
        not isinstance(item, dict)
        for item in response_data
    ):
        raise IncorrectFormatInRegistryException()

    if method == Method.DELETE:
        if not isinstance(response_data, dict):
            raise IncorrectFormatInRegistryException()

        if (
            "message" in response_data
            and not isinstance(response_data["message"], str)
        ):
            raise IncorrectFormatInRegistryException()

    return response_data


async def interact_with_registry(
    request: Request,
    method: Method,
    registry_url: str,
    registry_name: str,
    _id: UUID = None,
    params: dict = None,
    data: RegistryObject | LinkObject | list | dict = None,
    active_records: bool = True,
    raise_not_found: bool = True,
    timeout: float | Timeout = Timeout.DEFAULT,
) -> dict | list[dict] | None:
    """Выполнить один запрос без маскировки ошибок зависимости.

    None разрешён только для HTTP 404 одиночного GET,
    если явно указано raise_not_found=False.

    Остальные ошибки вызывают исключение, а не None или [].
    Автоматических повторов операций записи нет.
    """

    if _id is None:
        full_url = (
            f"{registry_url.rstrip('/')}/{registry_name.strip('/')}/"
        )
    else:
        full_url = (
            f"{registry_url.rstrip('/')}/"
            f"{registry_name.strip('/')}/{_id}/"
        )

    # Успешные статусы определяются контрактом операции.
    # Произвольный статус 2xx не принимается автоматически.
    method_settings = {
        Method.GET: ("get", status.HTTP_200_OK),
        Method.POST: ("post", status.HTTP_201_CREATED),
        Method.PUT: ("put", status.HTTP_200_OK),
        Method.PATCH: ("patch", status.HTTP_200_OK),
        Method.DELETE: ("delete", status.HTTP_200_OK),
    }

    operation_name, expected_status = method_settings[method]
    headers = _request_headers(request, full_url)
    client = request.app.requests_client
    operation = getattr(client, operation_name)

    request_kwargs = {
        "headers": headers,
        "timeout": float(timeout),
    }

    if method == Method.GET:
        request_kwargs["params"] = params
    elif method in (Method.POST, Method.PUT, Method.PATCH):
        request_kwargs["json"] = (
            jsonable_encoder(data)
            if data is not None
            else None
        )

    # Не журналируем тело, credentials, URL и параметры.
    # Корреляция сохраняется существующим контекстом журналирования.
    nestor.debug(
        f"Registry request: method={operation_name.upper()}",
    )

    try:
        response = await operation(
            full_url,
            **request_kwargs,
        )
    except httpx.TimeoutException as exc:
        nestor.error("Registry request failed: timeout")
        raise RegistryTimeoutException() from exc
    except httpx.NetworkError as exc:
        nestor.error("Registry request failed: network unavailable")
        raise RegistryUnavailableException() from exc
    except httpx.RequestError as exc:
        nestor.error("Registry request failed: transport error")
        raise RegistryInteractionException() from exc

    # Программные исключения намеренно не перехватываются
    # сетевыми ветками: они должны получить внутренний HTTP 500.
    response_status = response.status_code

    if response_status == status.HTTP_404_NOT_FOUND:
        single_object = _is_single_object_operation(
            registry_name,
            _id,
        )

        if single_object and method != Method.POST:
            if method == Method.GET and not raise_not_found:
                return None

            raise NotFoundException()

        # 404 endpoint списка или создания не означает
        # отсутствие конкретной записи или пустую историю.
        raise RegistryInteractionException(
            upstream_status=response_status,
        )

    if (
        response_status == status.HTTP_409_CONFLICT
        and method in (Method.POST, Method.PUT, Method.PATCH)
    ):
        raise AlreadyExistsException(
            code="ENTITY_EXISTS",
            message="Объект уже существует",
        )

    if response_status == status.HTTP_503_SERVICE_UNAVAILABLE:
        raise RegistryUnavailableException(
            upstream_status=response_status,
        )

    if response_status == status.HTTP_504_GATEWAY_TIMEOUT:
        raise RegistryTimeoutException(
            upstream_status=response_status,
        )

    if response_status != expected_status:
        # Включает 401/403/500 Registry.
        # Для классификации не требуется разбирать тело ошибки.
        nestor.error(
            f"Registry response rejected: status={response_status}",
        )
        raise RegistryInteractionException(
            upstream_status=response_status,
        )

    response_data = _validate_success_body(response, method)

    if (
        active_records
        and isinstance(response_data, dict)
        and "meta" in response_data
    ):
        meta = response_data.get("meta", {})

        if (
            isinstance(meta, dict)
            and meta.get("status") == RegistryObjectStatus.HIDDEN
        ):
            raise RegistryObjectDeactivatedException()

    return response_data


def make_meta(
    existing_meta: dict = None,
    status: str = None,
    flags: int = None,
    internal_id: int = None,
    key_version: str = None,
) -> dict:
    """Сохранить существующее объединение технических метаданных."""

    meta = existing_meta.copy() if existing_meta else {}

    if status is not None:
        meta["status"] = status

    if flags is not None:
        meta["flags"] = flags

    if internal_id is not None:
        meta["internal_id"] = internal_id

    if key_version is not None:
        meta["key_version"] = key_version

    return meta


def registry_check_search_params(
    modified_after: datetime = None,
    modified_before: datetime = None,
    sort_by: str = None,
    order_by: str = None,
) -> bool:
    """Проверить наличие существующих параметров поиска."""

    return bool(
        modified_after
        or modified_before
        or sort_by
        or order_by
    )


def registry_make_datetime_range(
    params: dict,
    field_name: str,
    after: datetime = None,
    before: datetime = None,
) -> dict:
    """Сохранить существующее формирование диапазона дат."""

    if after:
        params[f"{field_name}__gt"] = get_midnight(after, -1)

    if before:
        params[f"{field_name}__lt"] = get_midnight(before, 1)

    return params


def registry_make_search_params(
    params: dict,
    modified_after: datetime = None,
    modified_before: datetime = None,
    created_after: datetime = None,
    created_before: datetime = None,
    sort_by: str = None,
    order_by: str = None,
    **custom_ranges,
) -> dict:
    """Сохранить существующие диапазоны и сортировку Registry."""

    if modified_after or modified_before:
        params = registry_make_datetime_range(
            params,
            "modified_date",
            after=modified_after,
            before=modified_before,
        )

    if created_after or created_before:
        params = registry_make_datetime_range(
            params,
            "created_date",
            after=created_after,
            before=created_before,
        )

    for key, value in custom_ranges.items():
        if key.endswith("_after"):
            params = registry_make_datetime_range(
                params,
                key[:-6],
                after=value,
            )
        elif key.endswith("_before"):
            params = registry_make_datetime_range(
                params,
                key[:-7],
                before=value,
            )

    if sort_by:
        order = "-" if order_by == "desc" else ""
        params["ordering"] = f"{order}{sort_by}"

    return params
