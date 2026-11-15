"""HTTP API выдачи ачивок и чтения истории.

GET всегда получает одну страницу истории через list_page.
Публичные параметры пагинации: page и per_page.

POST, проверки прав, журналирование, Project-ID
и предметная модель факта выдачи сохраняются.

Отмена выдачи не предоставляется.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status

from app.dependencies.project_id import get_project_id
from app.exceptions.service_exceptions import (
    ACHIEVEMENT_AWARD_CODE_MAP,
    ACHIEVEMENT_AWARD_DEFAULT_EXCEPTION,
    ACHIEVEMENT_AWARD_EXCEPTION_MAP,
)
from app.libs.auth import validate_permissions
from app.libs.exceptions import raise_from_code
from app.libs.nestorlog import nlog
from app.schemas.achievement_award import AchievementAwardCreate
from app.schemas.achievement_response_schemas import (
    AchievementAwardResponse,
    AchievementAwardsResponse,
)
from app.schemas.base.pagination_schemas import PaginationQuery
from app.schemas.base.response_schemas import (
    PaginationResponseInfo,
    ResponseDetail,
    ResponseInfo,
)
from app.services.achievements.award_service import (
    achievement_award_service,
)


ProjectIdHeader = Annotated[UUID, Depends(get_project_id)]

router = APIRouter(
    prefix="/achievement-awards",
    tags=["Achievement awards"],
)


# Сохраняется отдельное разрешение просмотра истории.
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
    pagination: PaginationQuery,
    achievement_id: UUID | None = None,
    employee_id: UUID | None = None,
) -> AchievementAwardsResponse:
    """Получить страницу истории с существующими фильтрами.

    employee_id содержит UUID профиля получателя в Sigma.
    Оба фильтра передаются Registry до выбора страницы.

    Без параметров запрашивается первая страница по 50 записей.
    Непостраничный метод list из HTTP-обработчика не вызывается.

    Порядок истории сохраняется в существующем Registry-клиенте:
    created_date по убыванию, затем id по убыванию.
    """

    _ = project_id

    try:
        result = await achievement_award_service.list_page(
            request,
            limit=pagination.limit,
            offset=pagination.offset,
            achievement_id=achievement_id,
            employee_id=employee_id,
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
        info=PaginationResponseInfo(
            count=len(result.results),
            total=result.total,
            page=pagination.page,
            page_size=pagination.per_page,
        ),
    )


# Сохраняется существующее разрешение выдачи ачивки.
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
    из проверенного контекста, а не из тела запроса.
    """

    _ = project_id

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
