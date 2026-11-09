"""HTTP API выдачи ачивок и чтения истории.

Поддерживаются только:
- GET /achievement-awards;
- POST /achievement-awards.

Отмена выдачи не предоставляется.

Роутер сохраняет проверки прав, журналирование,
обязательный Project-ID и стандартный конверт ответа.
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
) -> AchievementAwardsResponse:
    """Получить историю с существующими фильтрами.

    employee_id содержит ID профиля получателя в Sigma.
    При передаче обоих фильтров применяются оба ограничения.

    info.count — количество элементов текущего ответа.
    Получение исходной выборки и пагинация этим этапом не меняются.
    """

    try:
        result = await achievement_award_service.list(
            request,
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
        info=ResponseInfo(
            count=len(result.results),
        ),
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
