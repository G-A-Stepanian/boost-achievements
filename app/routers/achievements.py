"""HTTP API каталога ачивок.

Создание и изменение принимают только application/json.

Изображение загружается вне сервиса BOOST. В запрос создания
или изменения передаётся готовая ссылка в data.image_url.

Этот модуль:
- объявляет обязательный заголовок Project-ID;
- подключает авторизацию и журналирование;
- проверяет тип и содержимое входящего JSON;
- вызывает существующий сервис каталога;
- формирует стандартные ответы API.

Приём файлов, разбор multipart и обращения к Storage
в обработчиках каталога отсутствуют.
"""

from typing import Annotated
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

from app.dependencies.project_id import get_project_id
from app.exceptions.main_exceptions import ServiceException
from app.exceptions.service_exceptions import (
    ACHIEVEMENT_CODE_MAP,
    ACHIEVEMENT_DEFAULT_EXCEPTION,
    ACHIEVEMENT_EXCEPTION_MAP,
)
from app.libs.auth import validate_permissions
from app.libs.exceptions import raise_from_code
from app.libs.nestorlog import nlog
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


# Зависимость сохраняет обязательный UUID в заголовке Project-ID.
# Соответствие проекта пользовательскому контексту проверяется
# существующей авторизацией и прикладным сервисом.
ProjectIdHeader = Annotated[UUID, Depends(get_project_id)]


# URL и группа документации остаются прежними.
# Отдельные файловые маршруты здесь не регистрируются.
router = APIRouter(
    prefix="/achievements",
    tags=["Achievements"],
)


def get_media_type(request: Request) -> str:
    """Получить тип содержимого без дополнительных параметров.

    Например, application/json; charset=utf-8 определяется
    как application/json.

    Отсутствующий Content-Type не подменяется автоматически:
    операции записи требуют явно указанного JSON-формата.
    """

    return (
        request.headers.get("content-type", "")
        .split(";", maxsplit=1)[0]
        .strip()
        .lower()
    )


def raise_payload_validation(exc: ValidationError) -> None:
    """Передать ошибку модели общему обработчику валидации.

    Префикс body сохраняет расположение ошибки входного поля.

    Общий обработчик RequestValidationError возвращает безопасный
    BAD_REQUEST без публикации исходного тела и значений полей.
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
    """Проверить JSON-запрос по соответствующей входной модели.

    Сначала проверяется Content-Type. Multipart, обычные формы
    и произвольный текст не разбираются и не передаются сервису.

    Данные ачивки передаются непосредственно JSON-объектом:
    дополнительная обёртка payload не используется.

    Проверка бизнес-статуса остаётся внутри существующих моделей.
    Отдельная проверка или загрузка изображения здесь не выполняется.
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
    """Подготовить проверенную модель создания ачивки.

    Модель требует data.status и сохраняет существующий
    расширяемый состав остальных бизнес-атрибутов.
    """

    return await parse_json_payload(
        request,
        AchievementCreateRequest,
    )


async def parse_patch_payload(
    request: Request,
) -> AchievementPatch:
    """Подготовить проверенную модель частичного изменения.

    Отсутствующие поля не становятся обязательными.
    В частности, обычный PATCH не требует повторной передачи
    бизнес-статуса или ссылки изображения.
    """

    return await parse_json_payload(
        request,
        AchievementPatch,
    )


# Проверку JSON выполняют зависимости, а не отдельный Body-параметр.
# Поэтому requestBody явно описывается в app/openapi_docs.py.
CreatePayload = Annotated[
    AchievementCreateRequest,
    Depends(parse_create_payload),
]

PatchPayload = Annotated[
    AchievementPatch,
    Depends(parse_patch_payload),
]


def raise_catalog_error(exc: Exception) -> None:
    """Преобразовать ошибку через существующие карты каталога.

    Сохраняются доменные коды и категории HTTP-ответов.
    Отдельное преобразование ошибок файлового хранилища
    больше не требуется.
    """

    raise_from_code(
        exc,
        ACHIEVEMENT_CODE_MAP,
        ACHIEVEMENT_DEFAULT_EXCEPTION,
        ACHIEVEMENT_EXCEPTION_MAP,
    )


# router.get регистрирует существующую операцию каталога.
# nlog сохраняет журналирование вызова.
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
    """Получить каталог с существующей фильтрацией и пагинацией.

    Количество объектов текущего ответа передаётся в info.count,
    общее количество — в info.total.

    Параметры поиска и сортировки передаются сервису без изменений.
    """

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


# Карточка сохраняет прежний URL и массив из одного объекта.
# Проверки доступа и журналирование остаются подключёнными.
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


# POST сохраняет HTTP 201 и существующее имя проверки доступа.
# Зависимость проверяет только JSON; файловый сценарий отсутствует.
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
    """Создать шаблон ачивки из JSON.

    Если изображение уже загружено во внешнее хранилище,
    его готовая ссылка передаётся в data.image_url.

    Отсутствие изображения не запрещает создание.
    Загрузка файла и получение ссылки не выполняются.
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


# PATCH сохраняет HTTP 200 и существующее имя проверки доступа.
# Объединение изменённых и сохранённых данных выполняет сервис.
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
    """Частично изменить шаблон ачивки из JSON.

    Новая готовая ссылка передаётся в data.image_url.
    Если поле не передано, существующая ссылка сохраняется
    прикладным сервисом вместе с другими непереданными атрибутами.

    Старое или новое изображение в Storage не изменяется.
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


# DELETE остаётся логическим удалением шаблона.
# Он не является отменой выдачи и не удаляет файл изображения.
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
    """Выполнить логическое удаление без тела ответа.

    Изменяется технический статус записи Registry.
    Существующие факты выдачи и изображения не удаляются.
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
