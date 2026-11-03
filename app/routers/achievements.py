"""HTTP API каталога ачивок.

Модуль отвечает за:
- маршрутизацию запросов каталога;
- объявление обязательного заголовка Project-ID;
- подключение существующей авторизации и журналирования;
- передачу запросов в сервисный слой;
- преобразование ошибок в принятые исключения сервиса;
- формирование стандартных ответов API.

Чтение, создание и изменение возвращают конверт с массивом data.
Логическое удаление возвращает HTTP 204 без тела ответа.

Загрузка файлов и отдельное прикрепление изображения не входят
в обязанности этого роутера. Клиент предварительно загружает файл
в файловое хранилище и передаёт полученную ссылку в data.image_url
обычного запроса создания или изменения ачивки.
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

from app.dependencies.project_id import get_project_id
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


# Depends(get_project_id) объявляет зависимость FastAPI:
# заголовок Project-ID обязателен и имеет тип UUID.
# Annotated позволяет повторно использовать это описание
# в сигнатурах обработчиков и автоматически отражать его в OpenAPI.
#
# Роутер не подменяет контекст авторизации значением заголовка.
# Существующие проверки доступа остаются в auth и сервисном слое.
ProjectIdHeader = Annotated[UUID, Depends(get_project_id)]


# Общий префикс и тег объединяют операции каталога в приложении
# и в Swagger. Загрузка файлов в этом роутере не регистрируется.
router = APIRouter(
    prefix="/achievements",
    tags=["Achievements"],
)


# Декоратор router.get регистрирует маршрут и описывает ответ OpenAPI.
# nlog подключает существующее журналирование вызова.
# validate_permissions подключает существующую проверку доступа.
# Порядок декораторов сохранён без изменения.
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
    project_id: ProjectIdHeader,
    limit: int | None = Query(default=None, ge=1),
    offset: int | None = Query(default=None, ge=0),
    search: str | None = None,
    ordering: str | None = None,
    object_code: str | None = None,
) -> AchievementsResponse:
    """Получить каталог ачивок с фильтрацией и пагинацией.

    Аргументы:
        request:
            HTTP-запрос с контекстом авторизации и служебными данными.
        project_id:
            Обязательный UUID проекта из заголовка Project-ID.
            Зависимость делает требование явным в HTTP-контракте.
        limit:
            Максимальное число записей, не менее единицы.
        offset:
            Смещение относительно начала результата, не менее нуля.
        search:
            Поисковое выражение, передаваемое сервисному слою.
        ordering:
            Порядок сортировки, передаваемый сервисному слою.
        object_code:
            Код объекта для фильтрации каталога.

    Возвращает:
        Конверт со списком ачивок и метаданными пагинации.

    Ошибки:
        Исключения сервисного слоя преобразуются через общую карту
        ошибок каталога. Реализация авторизации не изменяется.
    """
    # Получение аргумента инициирует зависимость FastAPI.
    # Сам сервис использует существующий контекст запроса.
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


# router.get описывает чтение одной ачивки по UUID.
# nlog и validate_permissions сохраняют текущие механизмы
# журналирования и проверки доступа.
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
    project_id: ProjectIdHeader,
    achievement_id: UUID,
) -> AchievementResponse:
    """Получить одну доступную ачивку.

    Аргументы:
        request:
            HTTP-запрос с контекстом авторизации.
        project_id:
            Обязательный UUID проекта из заголовка Project-ID.
        achievement_id:
            UUID ачивки из пути запроса.

    Возвращает:
        Стандартный конверт с одной ачивкой в массиве data.

    Примечание:
        Проверки принадлежности проекту и доступности записи
        выполняются существующим сервисным слоем.
    """
    _ = project_id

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


# router.post сохраняет статус успешного создания HTTP 201.
# nlog журналирует вызов, validate_permissions проверяет доступ.
# Обработчик принимает JSON, а не multipart-запрос с файлом.
@router.post(
    "",
    response_model=AchievementResponse,
    response_model_exclude_none=True,
    status_code=status.HTTP_201_CREATED,
    summary="Создать ачивку",
    description=(
        "Создаёт объект в Registry Планки. "
        "Бизнес-поля Boost передаются внутри data запроса. "
        "Для изображения передайте готовую ссылку в data.image_url, "
        "предварительно загрузив файл в файловое хранилище. "
        "Созданная ачивка возвращается в списке data ответа."
    ),
)
@nlog(level="INFO")
@validate_permissions
async def create_achievement(
    request: Request,
    project_id: ProjectIdHeader,
    payload: AchievementCreateRequest,
) -> AchievementResponse:
    """Создать ачивку из JSON-запроса.

    Аргументы:
        request:
            HTTP-запрос с контекстом авторизации.
        project_id:
            Обязательный UUID проекта из заголовка Project-ID.
        payload:
            Поля новой ачивки. Готовая ссылка на изображение
            передаётся клиентом внутри data.image_url.

    Возвращает:
        Конверт с созданной ачивкой; HTTP-статус задаётся
        декоратором маршрута и равен 201.

    Примечание:
        Обработчик передаёт данные существующему сервису создания.
        Сам обработчик не принимает файл, не загружает изображение
        и не выполняет отдельную операцию прикрепления.
    """
    _ = project_id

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
        info=ResponseInfo(count=1),
    )


# router.patch регистрирует частичное обновление JSON-полей.
# nlog и validate_permissions остаются в прежнем порядке.
# Для замены ссылки используется эта же операция, без файлового API.
@router.patch(
    "/{achievement_id}",
    response_model=AchievementResponse,
    response_model_exclude_none=True,
    summary="Обновить ачивку",
    description=(
        "Частичное обновление ачивки. "
        "Передавайте только изменяемые поля. "
        "Для замены изображения передайте новую готовую ссылку "
        "в data.image_url. "
        "Обновлённая ачивка возвращается в списке data."
    ),
)
@nlog(level="INFO")
@validate_permissions
async def update_achievement(
    request: Request,
    project_id: ProjectIdHeader,
    achievement_id: UUID,
    payload: AchievementPatch,
) -> AchievementResponse:
    """Частично обновить существующую ачивку.

    Аргументы:
        request:
            HTTP-запрос с контекстом авторизации.
        project_id:
            Обязательный UUID проекта из заголовка Project-ID.
        achievement_id:
            UUID изменяемой ачивки.
        payload:
            Изменяемые поля. Новая ссылка на изображение передаётся
            в data.image_url обычного JSON-запроса.

    Возвращает:
        Конверт с обновлённой ачивкой в массиве data.

    Примечание:
        Объединение переданных полей с существующими данными
        остаётся обязанностью сервисного слоя.
        Отдельная загрузка или прикрепление файла не выполняется
        этим обработчиком.
    """
    _ = project_id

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
            message="Ачивка обновлена",
        ),
        data=[result],
        info=ResponseInfo(count=1),
    )


# router.delete сохраняет HTTP 204 без тела ответа.
# nlog и validate_permissions сохраняют журналирование и проверку прав.
# Сам механизм логического удаления находится в сервисном слое.
@router.delete(
    "/{achievement_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Удалить ачивку",
    description=(
        "Логически удаляет ачивку. "
        "Физическая запись в Registry не уничтожается: "
        "сервис переводит объект в неактивный статус."
    ),
)
@nlog(level="INFO")
@validate_permissions
async def delete_achievement(
    request: Request,
    project_id: ProjectIdHeader,
    achievement_id: UUID,
) -> Response:
    """Логически удалить ачивку.

    Аргументы:
        request:
            HTTP-запрос с контекстом авторизации.
        project_id:
            Обязательный UUID проекта из заголовка Project-ID.
        achievement_id:
            UUID удаляемой ачивки.

    Возвращает:
        Пустой ответ HTTP 204.

    Примечание:
        Поведение удаления не меняется в рамках удаления
        файловых эндпоинтов. Проверки проекта и изменение
        технического статуса выполняются существующим сервисом.
    """
    _ = project_id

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
