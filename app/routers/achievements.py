"""HTTP API каталога ачивок.

Список использует публичные page/per_page.
Внутренние limit/offset передаются только прикладному сервису.

Операции записи принимают application/json.
Изображения передаются готовыми ссылками в data.image_url.

Правила авторизации, журналирование, логическое удаление
и структура предметных объектов сохраняются.
"""

import asyncio
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.dependencies.project_id import get_project_id
from app.exceptions.main_exceptions import (
    FailedDependencyException,
    ForbiddenException,
    GatewayTimeoutException,
    ServiceException,
    ServiceUnavailableException,
)
from app.exceptions.service_exceptions import (
    ACHIEVEMENT_CODE_MAP,
    ACHIEVEMENT_DEFAULT_EXCEPTION,
    ACHIEVEMENT_EXCEPTION_MAP,
)
from app.libs.auth import validate_permissions
from app.libs.exceptions import raise_from_code
from app.libs.nestorlog import nestor, nlog
from app.schemas.achievement import (
    AchievementCreateRequest,
    AchievementPatch,
    AchievementStatus,
)
from app.schemas.achievement_response_schemas import (
    AchievementCatalogItem,
    AchievementResponse,
    AchievementsResponse,
)
from app.schemas.base.pagination_schemas import PaginationQuery
from app.schemas.base.response_schemas import (
    PaginationResponseInfo,
    ResponseDetail,
    ResponseInfo,
)
from app.services.achievements.award_service import get_catalog_award_counts
from app.services.achievements.service import achievement_service


# Заголовок остаётся обязательным UUID.
# Проверки пользовательского контекста выполняются отдельно.
ProjectIdHeader = Annotated[UUID, Depends(get_project_id)]

router = APIRouter(
    prefix="/achievements",
    tags=["Achievements"],
)


def get_media_type(request: Request) -> str:
    """Получить Content-Type без параметров и учёта регистра."""

    return (
        request.headers.get("content-type", "")
        .split(";", maxsplit=1)[0]
        .strip()
        .lower()
    )


def raise_payload_validation(exc: ValidationError) -> None:
    """Передать ошибку JSON-модели общему обработчику валидации.

    Префикс body сохраняет расположение входного поля.
    Общий обработчик возвращает безопасный BAD_REQUEST.
    """

    errors = []

    for error in exc.errors():
        item = dict(error)
        item["loc"] = ("body", *error.get("loc", ()))
        errors.append(item)

    raise RequestValidationError(errors) from None


async def parse_json_payload(
    request: Request,
    model: type[AchievementCreateRequest] | type[AchievementPatch],
) -> AchievementCreateRequest | AchievementPatch:
    """Проверить JSON по существующей входной модели.

    Multipart, формы и произвольный текст не передаются сервису.
    Проверки бизнес-статуса выполняются самой моделью.
    """

    if get_media_type(request) != "application/json":
        raise ServiceException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            code="UNSUPPORTED_MEDIA_TYPE",
            message="Используйте application/json",
        )

    try:
        return model.model_validate_json(await request.body())
    except ValidationError as exc:
        raise_payload_validation(exc)


async def parse_create_payload(
    request: Request,
) -> AchievementCreateRequest:
    """Подготовить создание с обязательными name, data и data.status."""

    return await parse_json_payload(
        request,
        AchievementCreateRequest,
    )


async def parse_patch_payload(
    request: Request,
) -> AchievementPatch:
    """Подготовить частичное изменение без новых обязательных полей."""

    return await parse_json_payload(
        request,
        AchievementPatch,
    )


# Тела записи проверяются зависимостями.
# Их описание requestBody сохраняется в app/openapi_docs.py.
CreatePayload = Annotated[
    AchievementCreateRequest,
    Depends(parse_create_payload),
]

PatchPayload = Annotated[
    AchievementPatch,
    Depends(parse_patch_payload),
]


def raise_catalog_error(exc: Exception) -> None:
    """Сохранить существующее преобразование ошибок каталога."""

    raise_from_code(
        exc,
        ACHIEVEMENT_CODE_MAP,
        ACHIEVEMENT_DEFAULT_EXCEPTION,
        ACHIEVEMENT_EXCEPTION_MAP,
    )


# Декораторы сохраняют имя разрешения и журналирование операции.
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
    pagination: PaginationQuery,
    search: str | None = None,
    ordering: str | None = None,
    object_code: str | None = None,
    include_awarded_count: bool = False,
    status: AchievementStatus | None = None,
) -> AchievementsResponse:
    """Получить страницу каталога с существующими фильтрами.

    По умолчанию используется первая страница по 50 объектов.
    Фильтры и сортировка передаются Registry до выбора страницы.

    Публичные limit/offset отклоняются общей зависимостью.
    """

    _ = project_id

    try:
        result = await achievement_service.list(
            request,
            limit=pagination.limit,
            offset=pagination.offset,
            search=search,
            ordering=ordering,
            object_code=object_code,
            status=status,
        )
    except Exception as exc:
        raise_catalog_error(exc)

    items = [
        AchievementCatalogItem.model_validate(item) for item in result.results
    ]
    if include_awarded_count and items:
        try:
            # BUG-006: при ошибке счётчиков каталог остаётся доступным.
            async with asyncio.timeout(10):
                counts = await get_catalog_award_counts(
                    request, [item.id for item in items],
                )
        except ForbiddenException:
            counts = {}
        except (
            FailedDependencyException,
            ServiceUnavailableException,
            GatewayTimeoutException,
            TimeoutError,
        ):
            nestor.error("Не удалось загрузить счётчики выдач")
            counts = {}
        items = [
            item.model_copy(update={"awarded_count": counts.get(item.id)})
            for item in items
        ]

    return AchievementsResponse(
        detail=ResponseDetail(
            code="OK",
            message="Каталог ачивок получен",
        ),
        data=items,
        info=PaginationResponseInfo(
            count=len(result.results),
            total=result.count,
            page=pagination.page,
            page_size=pagination.per_page,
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
    """Получить неудалённую ачивку текущего проекта по UUID."""

    _ = project_id

    try:
        result = await achievement_service.get(
            request,
            achievement_id,
        )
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
    """Создать шаблон из JSON с явно указанным бизнес-статусом.

    Ссылка изображения передаётся в data.image_url.
    Загрузка и скачивание изображения не выполняются.
    """

    _ = project_id

    try:
        result = await achievement_service.create(
            request,
            payload,
        )
    except Exception as exc:
        raise_catalog_error(exc)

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
    """Частично изменить шаблон без потери непереданных атрибутов.

    Объединение данных выполняет существующий сервис.
    Файлы и ссылки во внешнем Storage не изменяются.
    """

    _ = project_id

    try:
        result = await achievement_service.patch(
            request,
            achievement_id,
            payload,
        )
    except Exception as exc:
        raise_catalog_error(exc)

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
    """Логически удалить шаблон без тела ответа.

    Существующие факты выдачи и изображения не удаляются.
    Контракт DELETE этим этапом не меняется.
    """

    _ = project_id

    try:
        await achievement_service.delete(
            request,
            achievement_id,
        )
    except Exception as exc:
        raise_catalog_error(exc)

    return Response(
        status_code=status.HTTP_204_NO_CONTENT,
    )
