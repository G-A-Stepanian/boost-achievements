"""HTTP API каталога ачивок.

Роутер отвечает за маршрутизацию, авторизацию, журналирование
и преобразование инфраструктурных ошибок в доменные.

Чтение, создание, изменение и привязка изображения возвращают
стандартный конверт с массивом data.

Удаление сохраняет HTTP 204 без тела ответа.
"""

from uuid import UUID

from fastapi import (
    APIRouter,
    File,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)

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


router = APIRouter(
    prefix="/achievements",
    tags=["Achievements"],
)


@router.get(
    "",
    response_model=AchievementsResponse,
    response_model_exclude_none=True,
    summary="Получить каталог ачивок",
    description=(
        "Список ачивок из Registry Планки "
        "с фильтрацией и пагинацией. "
        "Ачивки возвращаются в data, "
        "метаданные результата — в info."
    ),
)
@nlog(level="INFO")
@validate_permissions
async def get_achievements(
    request: Request,
    limit: int | None = Query(default=None, ge=1),
    offset: int | None = Query(default=None, ge=0),
    search: str | None = None,
    ordering: str | None = None,
    object_code: str | None = None,
) -> AchievementsResponse:
    """Получить каталог без изменения аргументов сервисного метода.

    count Registry обозначает общее количество найденных записей.
    Внешний info.count содержит количество элементов текущего ответа.
    Ссылки продолжения сохраняются в дополнительных полях info.
    """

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
        raise_from_code(
            exc,
            ACHIEVEMENT_CODE_MAP,
            ACHIEVEMENT_DEFAULT_EXCEPTION,
            ACHIEVEMENT_EXCEPTION_MAP,
        )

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
    description=(
        "Карточка ачивки по UUID. "
        "Данные возвращаются из Registry Планки. "
        "Одна ачивка помещается в список data."
    ),
)
@nlog(level="INFO")
@validate_permissions
async def get_achievement(
    request: Request,
    achievement_id: UUID,
) -> AchievementResponse:
    """Получить один объект и упаковать его на HTTP-границе."""

    try:
        result = await achievement_service.get(
            request,
            achievement_id,
        )
    except Exception as exc:
        raise_from_code(
            exc,
            ACHIEVEMENT_CODE_MAP,
            ACHIEVEMENT_DEFAULT_EXCEPTION,
            ACHIEVEMENT_EXCEPTION_MAP,
        )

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
    response_model=AchievementResponse,
    response_model_exclude_none=True,
    status_code=status.HTTP_201_CREATED,
    summary="Создать ачивку",
    description=(
        "Создаёт объект в Registry Планки. "
        "Бизнес-поля Boost передаются внутри data запроса. "
        "Созданная ачивка возвращается в списке data ответа."
    ),
)
@nlog(level="INFO")
@validate_permissions
async def create_achievement(
    request: Request,
    payload: AchievementCreateRequest,
) -> AchievementResponse:
    """Создать ачивку, сохранив входной контракт и HTTP 201."""

    try:
        result = await achievement_service.create(
            request,
            payload,
        )
    except Exception as exc:
        raise_from_code(
            exc,
            ACHIEVEMENT_CODE_MAP,
            ACHIEVEMENT_DEFAULT_EXCEPTION,
            ACHIEVEMENT_EXCEPTION_MAP,
        )

    return AchievementResponse(
        detail=ResponseDetail(
            code="OK",
            message="Ачивка успешно создана",
        ),
        data=[result],
        info=ResponseInfo(),
    )


@router.patch(
    "/{achievement_id}",
    response_model=AchievementResponse,
    response_model_exclude_none=True,
    summary="Обновить ачивку",
    description=(
        "Частичное обновление ачивки. "
        "Передавайте только изменяемые поля. "
        "Обновлённая ачивка возвращается в списке data."
    ),
)
@nlog(level="INFO")
@validate_permissions("create_achievement")
async def update_achievement(
    request: Request,
    achievement_id: UUID,
    payload: AchievementPatch,
) -> AchievementResponse:
    """Обновить ачивку, сохранив право управления каталогом."""

    try:
        result = await achievement_service.patch(
            request,
            achievement_id,
            payload,
        )
    except Exception as exc:
        raise_from_code(
            exc,
            ACHIEVEMENT_CODE_MAP,
            ACHIEVEMENT_DEFAULT_EXCEPTION,
            ACHIEVEMENT_EXCEPTION_MAP,
        )

    return AchievementResponse(
        detail=ResponseDetail(
            code="OK",
            message="Ачивка успешно обновлена",
        ),
        data=[result],
        info=ResponseInfo(),
    )


@router.post(
    "/{achievement_id}/image",
    response_model=AchievementResponse,
    response_model_exclude_none=True,
    status_code=status.HTTP_200_OK,
    summary="Прикрепить изображение к ачивке",
    description=(
        "Загружает PNG, JPG или SVG до 2 МиБ в Storage. "
        "Передаёт UUID ачивки в file_object. "
        "Сохраняет download_link в data.image_url "
        "и UUID файла в data.image_file_id. "
        "Обновлённая ачивка возвращается "
        "единственным элементом списка data ответа."
    ),
)
@nlog(level="INFO", exclude=["file"])
@validate_permissions("create_achievement")
async def attach_achievement_image(
    request: Request,
    achievement_id: UUID,
    file: UploadFile = File(...),
) -> AchievementResponse:
    """Прикрепить изображение и вернуть обновлённую ачивку.

    Проверка проекта, загрузка в Storage и изменение Registry
    остаются внутри существующего сервисного метода.

    Файл передаётся сервису без чтения или преобразования в роутере.
    Содержимое файла по-прежнему исключено из журналирования.

    Конверт создаётся только после успешного завершения операции.
    """

    try:
        result = await achievement_service.attach_image(
            request=request,
            achievement_id=achievement_id,
            file=file,
        )
    except Exception as exc:
        raise_from_code(
            exc,
            ACHIEVEMENT_CODE_MAP,
            ACHIEVEMENT_DEFAULT_EXCEPTION,
            ACHIEVEMENT_EXCEPTION_MAP,
        )

    return AchievementResponse(
        detail=ResponseDetail(
            code="OK",
            message="Изображение успешно прикреплено к ачивке",
        ),
        data=[result],
        info=ResponseInfo(),
    )


@router.delete(
    "/{achievement_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Удалить ачивку",
    description=(
        "Логически удаляет ачивку: устанавливает meta.status=inactive. "
        "История выдач и файлы Storage сохраняются."
    ),
)
@nlog(level="INFO")
@validate_permissions("create_achievement")
async def delete_achievement(
    request: Request,
    achievement_id: UUID,
) -> Response:
    """Удалить ачивку и вернуть HTTP 204 без JSON-конверта."""

    try:
        await achievement_service.delete(
            request,
            achievement_id,
        )
    except Exception as exc:
        raise_from_code(
            exc,
            ACHIEVEMENT_CODE_MAP,
            ACHIEVEMENT_DEFAULT_EXCEPTION,
            ACHIEVEMENT_EXCEPTION_MAP,
        )

    return Response(status_code=status.HTTP_204_NO_CONTENT)
