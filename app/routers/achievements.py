"""Единый HTTP API каталога ачивок.

Создание и изменение поддерживают два формата тела:
- application/json: данные без загрузки файла;
- multipart/form-data: JSON-строка payload и изображение file.

Отдельные маршруты /with-image в этом роутере не регистрируются.

Обязанности модуля:
- объявление обязательного заголовка Project-ID;
- подключение авторизации и журналирования;
- проверка формата входящего запроса;
- передача данных обычному сервису или сервису изображений;
- формирование стандартных ответов API.

Проверка содержимого изображения и взаимодействие со Storage
повторно не реализуются: используются существующие функции.
"""

from contextlib import asynccontextmanager
from typing import Annotated, AsyncIterator
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    Query,
    Request,
    Response,
    status,
)
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from starlette.datastructures import UploadFile

from app.dependencies.project_id import get_project_id
from app.exceptions.main_exceptions import (
    BadRequestException,
    ServiceException,
)
from app.exceptions.service_exceptions import (
    ACHIEVEMENT_CODE_MAP,
    ACHIEVEMENT_DEFAULT_EXCEPTION,
    ACHIEVEMENT_EXCEPTION_MAP,
)
from app.libs.auth import validate_permissions
from app.libs.exceptions import raise_from_code
from app.libs.nestorlog import nlog
from app.routers.achievement_images import (
    get_image_service,
    raise_image_error,
    read_image,
)
from app.schemas.achievement import (
    AchievementCreateRequest,
    AchievementPatch,
)
from app.schemas.achievement_response_schemas import (
    AchievementResponse,
    AchievementsResponse,
)
from app.schemas.base.response_schemas import (
    ResponseDetail,
    ResponseInfo,
)
from app.services.achievements.service import achievement_service


# Зависимость объявляет обязательный UUID в заголовке Project-ID.
# Проверенный пользовательский контекст остаётся обязанностью
# существующей авторизации и сервисного слоя.
ProjectIdHeader = Annotated[UUID, Depends(get_project_id)]

# Роутер объединяет чтение, создание, изменение и удаление.
# Формат тела определяется только для операций записи.
router = APIRouter(
    prefix="/achievements",
    tags=["Achievements"],
)


def get_media_type(request: Request) -> str:
    """Получить тип содержимого без дополнительных параметров.

    Например, из multipart/form-data; boundary=... извлекается
    только multipart/form-data. Сам boundary остаётся в запросе
    и используется стандартным парсером Starlette.
    """

    return (
        request.headers.get("content-type", "")
        .split(";", maxsplit=1)[0]
        .strip()
        .lower()
    )


def raise_payload_validation(exc: ValidationError) -> None:
    """Передать ошибки модели стандартному обработчику FastAPI.

    Добавляем body к расположению ошибочного поля, чтобы сохранить
    привычную структуру ошибок проверки HTTP-запроса.

    Исходное тело запроса в исключение отдельно не передаётся.
    """

    errors = []

    for error in exc.errors():
        item = dict(error)
        item["loc"] = ("body", *error.get("loc", ()))
        errors.append(item)

    raise RequestValidationError(errors) from None


@asynccontextmanager
async def parsed_payload(
    request: Request,
    model: type[AchievementCreateRequest] | type[AchievementPatch],
) -> AsyncIterator[AchievementCreateRequest | AchievementPatch]:
    """Проверить тело запроса и обеспечить закрытие multipart-файлов.

    Для JSON проверяется исходное тело по соответствующей модели.

    Для multipart разрешены ровно два поля:
    - payload: строка с JSON;
    - file: один загруженный файл.

    Контекст формы остаётся открытым до завершения обработчика.
    Поэтому временный файл закрывается и при успехе, и при ошибке,
    в том числе при отказе авторизации после разбора зависимостей.
    """

    media_type = get_media_type(request)

    if media_type == "application/json":
        try:
            payload = model.model_validate_json(await request.body())
        except ValidationError as exc:
            raise_payload_validation(exc)

        yield payload
        return

    if media_type != "multipart/form-data":
        raise ServiceException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            code="UNSUPPORTED_MEDIA_TYPE",
            message=(
                "Используйте application/json "
                "или multipart/form-data"
            ),
        )

    # Ограничиваем количество полей и файлов multipart.
    # Общий размер HTTP-тела необходимо дополнительно ограничить
    # на уровне прокси или ASGI-инфраструктуры.
    async with request.form(max_files=1, max_fields=1) as form:
        items = list(form.multi_items())

        # Проверяем и названия, и число элементов:
        # повторяющиеся поля не должны молча перезаписывать друг друга.
        if (
            len(items) != 2
            or len(form.getlist("payload")) != 1
            or len(form.getlist("file")) != 1
        ):
            raise BadRequestException(
                code="ACHIEVEMENT_MULTIPART_INVALID",
                message=(
                    "Передайте ровно одно поле payload "
                    "и один файл file"
                ),
            )

        raw_payload = form.get("payload")
        uploaded_file = form.get("file")

        if not isinstance(raw_payload, str):
            raise BadRequestException(
                code="ACHIEVEMENT_PAYLOAD_INVALID",
                message="Поле payload должно содержать JSON-строку",
            )

        if not isinstance(uploaded_file, UploadFile):
            raise BadRequestException(
                code="ACHIEVEMENT_FILE_REQUIRED",
                message="Поле file должно содержать изображение",
            )

        try:
            payload = model.model_validate_json(raw_payload)
        except ValidationError as exc:
            raise_payload_validation(exc)

        yield payload


async def parse_create_payload(
    request: Request,
) -> AsyncIterator[AchievementCreateRequest]:
    """Подготовить данные создания и управлять ресурсами формы.

    Зависимость с yield сохраняет multipart-файл открытым на время
    выполнения обработчика. Закрытие выполняет parsed_payload.
    """

    async with parsed_payload(request, AchievementCreateRequest) as payload:
        yield payload


async def parse_patch_payload(
    request: Request,
) -> AsyncIterator[AchievementPatch]:
    """Подготовить данные изменения с тем же управлением ресурсами."""

    async with parsed_payload(request, AchievementPatch) as payload:
        yield payload


# Эти зависимости возвращают обычные модели ачивки.
# HTTP-обработчики не получают отдельную транспортную обёртку.
CreatePayload = Annotated[
    AchievementCreateRequest,
    Depends(parse_create_payload),
]
PatchPayload = Annotated[
    AchievementPatch,
    Depends(parse_patch_payload),
]


def raise_catalog_error(exc: Exception) -> None:
    """Преобразовать ошибку через существующие карты каталога."""

    raise_from_code(
        exc,
        ACHIEVEMENT_CODE_MAP,
        ACHIEVEMENT_DEFAULT_EXCEPTION,
        ACHIEVEMENT_EXCEPTION_MAP,
    )


async def write_achievement(
    request: Request,
    payload: AchievementCreateRequest | AchievementPatch,
    achievement_id: UUID | None = None,
):
    """Выбрать обычную запись или запись с загрузкой изображения.

    Отсутствие achievement_id означает создание.
    Наличие achievement_id означает частичное изменение.

    Для JSON сервис изображений даже не создаётся:
    локальный сценарий без авторизации остаётся прежним.

    Для multipart сохраняется требование включённой авторизации.
    Полученный файл читается из уже разобранной и закэшированной
    формы; повторного чтения сетевого тела не происходит.
    """

    if get_media_type(request) == "application/json":
        try:
            if achievement_id is None:
                return await achievement_service.create(request, payload)

            return await achievement_service.patch(
                request,
                achievement_id,
                payload,
            )
        except Exception as exc:
            raise_catalog_error(exc)

    try:
        # Проверка режима авторизации выполняется до загрузки файла
        # во внешнее хранилище.
        service = get_image_service()

        # Зависимость уже проверила наличие файла и его тип.
        form = await request.form()
        uploaded_file = form["file"]

        # Проверка размера, формата и декодирования остаётся
        # в существующей функции read_image.
        content, content_type = await read_image(uploaded_file)

        if achievement_id is None:
            return await service.create(
                request,
                payload,
                content=content,
                content_type=content_type,
            )

        return await service.patch(
            request,
            achievement_id,
            payload,
            content=content,
            content_type=content_type,
        )
    except Exception as exc:
        # Ошибки Storage и неопределённый результат сохранения
        # преобразуются существующим механизмом без повторной
        # загрузки и без раскрытия внешних ответов.
        raise_image_error(exc)


# Декоратор router регистрирует маршрут.
# nlog сохраняет существующее журналирование.
# validate_permissions сохраняет проверку доступа по имени функции.
@router.get(
    "",
    response_model=AchievementsResponse,
    response_model_exclude_none=True,
    summary="Получить каталог ачивок",
)
@nlog(level="INFO")
@validate_permissions
async def get_achievements(
    request: Request,
    project_id: ProjectIdHeader,
    limit: int | None = Query(default=None, ge=1),
    offset: int | None = Query(default=None, ge=0),
    search: str | None = None,
    ordering: str | None = None,
    object_code: str | None = None,
) -> AchievementsResponse:
    """Получить каталог с фильтрацией и пагинацией."""

    _ = project_id

    try:
        result = await achievement_service.list(
            request,
            limit=limit,
            offset=offset,
            search=search,
            ordering=ordering,
            object_code=object_code,
        )
    except Exception as exc:
        raise_catalog_error(exc)

    return AchievementsResponse(
        detail=ResponseDetail(
            code="OK",
            message="Каталог ачивок получен",
        ),
        data=result.results,
        info=ResponseInfo(
            count=len(result.results),
            total=result.count,
            next=result.next,
            previous=result.previous,
        ),
    )


@router.get(
    "/{achievement_id}",
    response_model=AchievementResponse,
    response_model_exclude_none=True,
    summary="Получить ачивку",
)
@nlog(level="INFO")
@validate_permissions
async def get_achievement(
    request: Request,
    project_id: ProjectIdHeader,
    achievement_id: UUID,
) -> AchievementResponse:
    """Получить одну ачивку по UUID в стандартном конверте."""

    _ = project_id

    try:
        result = await achievement_service.get(request, achievement_id)
    except Exception as exc:
        raise_catalog_error(exc)

    return AchievementResponse(
        detail=ResponseDetail(
            code="OK",
            message="Ачивка получена",
        ),
        data=[result],
        info=ResponseInfo(),
    )


# Создание использует один URL для обоих форматов тела.
# Полное описание requestBody добавляется в openapi_docs.py,
# поскольку тело разбирается нашей зависимостью, а не Body.
@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=AchievementResponse,
    response_model_exclude_none=True,
    summary="Создать ачивку",
)
@nlog(level="INFO")
@validate_permissions
async def create_achievement(
    request: Request,
    project_id: ProjectIdHeader,
    payload: CreatePayload,
) -> AchievementResponse:
    """Создать ачивку из JSON либо multipart с изображением."""

    _ = project_id
    result = await write_achievement(request, payload)

    return AchievementResponse(
        detail=ResponseDetail(
            code="OK",
            message="Ачивка успешно создана",
        ),
        data=[result],
        info=ResponseInfo(count=1),
    )


@router.patch(
    "/{achievement_id}",
    response_model=AchievementResponse,
    response_model_exclude_none=True,
    summary="Обновить ачивку",
)
@nlog(level="INFO")
@validate_permissions
async def update_achievement(
    request: Request,
    project_id: ProjectIdHeader,
    achievement_id: UUID,
    payload: PatchPayload,
) -> AchievementResponse:
    """Изменить ачивку из JSON либо multipart с новым изображением."""

    _ = project_id
    result = await write_achievement(
        request,
        payload,
        achievement_id=achievement_id,
    )

    return AchievementResponse(
        detail=ResponseDetail(
            code="OK",
            message="Ачивка обновлена",
        ),
        data=[result],
        info=ResponseInfo(count=1),
    )


@router.delete(
    "/{achievement_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Удалить ачивку",
)
@nlog(level="INFO")
@validate_permissions
async def delete_achievement(
    request: Request,
    project_id: ProjectIdHeader,
    achievement_id: UUID,
) -> Response:
    """Выполнить логическое удаление без тела ответа."""

    _ = project_id

    try:
        await achievement_service.delete(request, achievement_id)
    except Exception as exc:
        raise_catalog_error(exc)

    return Response(status_code=status.HTTP_204_NO_CONTENT)
