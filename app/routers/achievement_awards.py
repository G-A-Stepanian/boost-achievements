"""HTTP API выдачи ачивок и чтения истории.

Поддерживаются только:
- GET /achievement-awards;
- POST /achievement-awards.

Отмена выдачи не предоставляется.

Без параметров страницы история обрабатывается по прежнему сценарию.
Явный limit включает новый постраничный режим.

Роутер сохраняет проверки прав, журналирование,
обязательный Project-ID и стандартный конверт ответа.
"""

from typing import Annotated
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.exceptions import RequestValidationError

from app.dependencies.project_id import get_project_id
from app.exceptions.service_exceptions import (
    ACHIEVEMENT_AWARD_CODE_MAP,
    ACHIEVEMENT_AWARD_DEFAULT_EXCEPTION,
    ACHIEVEMENT_AWARD_EXCEPTION_MAP,
)
from app.libs.auth import validate_permissions
from app.libs.exceptions import raise_from_code
from app.libs.nestorlog import nlog
from app.schemas.achievement_award import (
    AchievementAwardCreate,
    AwardPagination,
)
from app.schemas.achievement_response_schemas import (
    AchievementAwardResponse,
    AchievementAwardsResponse,
)
from app.schemas.base.response_schemas import (
    ResponseDetail,
    ResponseInfo,
)
from app.services.achievements.award_service import (
    achievement_award_service,
)


# Заголовок проверяется общим dependency.
# Его имя сохраняется для существующего журналирования.
ProjectIdHeader = Annotated[UUID, Depends(get_project_id)]

router = APIRouter(
    prefix="/achievement-awards",
    tags=["Achievement awards"],
)


async def get_award_pagination(
    limit: int | None = Query(
        default=None,
        ge=1,
        description=(
            "Размер страницы истории. Если параметр отсутствует "
            "вместе с offset, сохраняется прежний режим без пагинации."
        ),
    ),
    offset: int | None = Query(
        default=None,
        ge=0,
        description=(
            "Смещение от начала отфильтрованной истории. "
            "Допускается только вместе с limit. "
            "При наличии limit по умолчанию равно 0."
        ),
    ),
) -> AwardPagination | None:
    """Различить прежний режим и явно запрошенную страницу.

    Не задаём размер страницы по умолчанию:
    это изменило бы текущие запросы frontend без limit.

    Некорректные значения отдельных параметров проверяет FastAPI.
    Здесь дополнительно проверяем зависимость offset от limit.
    """

    if limit is None:
        if offset is not None:
            raise RequestValidationError(
                [
                    {
                        "type": "missing",
                        "loc": ("query", "limit"),
                        "msg": "Для offset необходимо передать limit",
                        "input": None,
                    },
                ],
            )

        return None

    return AwardPagination(
        limit=limit,
        offset=0 if offset is None else offset,
    )


AwardPaginationQuery = Annotated[
    AwardPagination | None,
    Depends(get_award_pagination),
]


def build_award_page_link(
    *,
    limit: int,
    offset: int,
    achievement_id: UUID | None,
    employee_id: UUID | None,
) -> str:
    """Сформировать относительную ссылку на тот же endpoint.

    Ссылка содержит только строку запроса и разрешается
    относительно URL текущего запроса API.

    Это сохраняет внешний путь при проксировании и не раскрывает
    внутренний адрес Registry. В ссылку включаются только
    поддерживаемые и уже проверенные параметры.
    """

    params = {
        "limit": str(limit),
        "offset": str(offset),
    }

    if achievement_id is not None:
        params["achievement_id"] = str(achievement_id)

    if employee_id is not None:
        params["employee_id"] = str(employee_id)

    return f"?{urlencode(params)}"


@router.get(
    "",
    response_model=AchievementAwardsResponse,
    response_model_exclude_none=True,
)
@nlog(level="INFO")
@validate_permissions("view_achievement_awards")
async def get_achievement_awards(
    request: Request,
    project_id: ProjectIdHeader,
    achievement_id: UUID | None = None,
    employee_id: UUID | None = None,
    pagination: AwardPaginationQuery = None,
) -> AchievementAwardsResponse:
    """Получить историю в прежнем либо постраничном режиме.

    employee_id содержит ID профиля получателя в Sigma.
    При передаче обоих фильтров применяются оба ограничения.

    Без limit и offset сохраняются прежний метод сервиса
    и прежний состав info: версия API и count.

    При явном limit дополнительно возвращаются total
    и доступные ссылки next/previous. Поля со значением None
    не включаются в JSON, как и в остальных ответах этого роутера.
    """

    try:
        if pagination is None:
            result = await achievement_award_service.list(
                request,
                achievement_id=achievement_id,
                employee_id=employee_id,
            )

            info = ResponseInfo(
                count=len(result.results),
            )
        else:
            result = await achievement_award_service.list_page(
                request,
                limit=pagination.limit,
                offset=pagination.offset,
                achievement_id=achievement_id,
                employee_id=employee_id,
            )

            next_link = None
            previous_link = None

            if pagination.offset + pagination.limit < result.total:
                next_link = build_award_page_link(
                    limit=pagination.limit,
                    offset=pagination.offset + pagination.limit,
                    achievement_id=achievement_id,
                    employee_id=employee_id,
                )

            if pagination.offset > 0:
                previous_link = build_award_page_link(
                    limit=pagination.limit,
                    offset=max(
                        pagination.offset - pagination.limit,
                        0,
                    ),
                    achievement_id=achievement_id,
                    employee_id=employee_id,
                )

            info = ResponseInfo(
                count=len(result.results),
                total=result.total,
                next=next_link,
                previous=previous_link,
            )
    except Exception as exc:
        raise_from_code(
            exc,
            ACHIEVEMENT_AWARD_CODE_MAP,
            ACHIEVEMENT_AWARD_DEFAULT_EXCEPTION,
            ACHIEVEMENT_AWARD_EXCEPTION_MAP,
        )

    return AchievementAwardsResponse(
        detail=ResponseDetail(
            code="OK",
            message="История выдач ачивок получена",
        ),
        data=result.results,
        info=info,
    )


@router.post(
    "",
    response_model=AchievementAwardResponse,
    response_model_exclude_none=True,
    status_code=status.HTTP_201_CREATED,
)
@nlog(level="INFO")
@validate_permissions("issue_achievement_award")
async def issue_achievement_award(
    request: Request,
    project_id: ProjectIdHeader,
    payload: AchievementAwardCreate,
) -> AchievementAwardResponse:
    """Создать факт выдачи и вернуть его внутри массива data.

    Проект, пользователь и организация определяются сервисом
    из проверенного контекста, а не из произвольных полей запроса.
    """

    try:
        result = await achievement_award_service.create(
            request,
            payload,
        )
    except Exception as exc:
        raise_from_code(
            exc,
            ACHIEVEMENT_AWARD_CODE_MAP,
            ACHIEVEMENT_AWARD_DEFAULT_EXCEPTION,
            ACHIEVEMENT_AWARD_EXCEPTION_MAP,
        )

    return AchievementAwardResponse(
        detail=ResponseDetail(
            code="OK",
            message="Ачивка успешно выдана",
        ),
        data=[result],
        info=ResponseInfo(),
    )
