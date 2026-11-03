"""HTTP API истории, выдачи и удаления ачивок.

Роутер отвечает за маршрутизацию, проверку прав, журналирование
и преобразование базовых исключений в доменные ошибки Boost.

Все операции требуют обязательный заголовок Project-ID.
Его чтение и UUID-валидацию выполняет общий dependency.

Стандартный конверт формируется только на HTTP-границе.
Проверки организации, получателя и идентичности администратора
остаются в существующем прикладном сервисе.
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
    SuccessfulResponse,
)
from app.services.achievements.award_service import (
    achievement_award_service,
)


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
    """Получить историю выдач в стандартном конверте.

    project_id поступает из обязательного заголовка Project-ID.
    Параметр доступен декоратору журналирования по имени.

    achievement_id ограничивает историю одной ачивкой.
    employee_id — идентификатор профиля получателя в Sigma.
    Если переданы оба фильтра, применяются оба ограничения.

    info.count обозначает количество элементов текущего ответа.
    Способ получения исходной выборки из Registry не меняется.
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
    """Выдать ачивку и вернуть созданный факт выдачи.

    Заголовок Project-ID проверяется общим dependency.
    Входная схема не расширяется проектом или администратором:
    эти значения по-прежнему определяет прикладной сервис.

    HTTP 201 сохраняется. Один созданный объект помещается
    в список data после успешного выполнения операции.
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


@router.delete(
    "/{award_id}",
    response_model=SuccessfulResponse,
    response_model_exclude_none=True,
)
@nlog(level="INFO")
@validate_permissions("delete_achievement_award")
async def delete_achievement_award(
    request: Request,
    project_id: ProjectIdHeader,
    award_id: UUID,
) -> SuccessfulResponse:
    """Физически удалить факт выдачи ачивки из Registry.

    Заголовок Project-ID обязателен.
    Проверки принадлежности записи проекту остаются в сервисе.

    В ответе возвращается стандартный успешный конверт
    без предметных данных.
    """

    try:
        await achievement_award_service.delete(
            request,
            award_id=award_id,
        )
    except Exception as exc:
        raise_from_code(
            exc,
            ACHIEVEMENT_AWARD_CODE_MAP,
            ACHIEVEMENT_AWARD_DEFAULT_EXCEPTION,
            ACHIEVEMENT_AWARD_EXCEPTION_MAP,
        )

    return SuccessfulResponse(
        detail=ResponseDetail(
            code="OK",
            message="Выдача ачивки удалена",
        ),
        data=[],
        info=ResponseInfo(),
    )
