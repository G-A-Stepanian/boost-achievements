"""HTTP API истории, выдачи и удаления ачивок.

Роутер отвечает за маршрутизацию, проверку прав, журналирование
и преобразование базовых исключений в доменные ошибки Boost.

Стандартный конверт формируется только на HTTP-границе.

Проверки организации, получателя и идентичности администратора
остаются в существующем прикладном сервисе.
"""

from uuid import UUID

from fastapi import APIRouter, Request, status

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
    achievement_id: UUID | None = None,
    employee_id: UUID | None = None,
) -> AchievementAwardsResponse:
    """Получить историю выдач в стандартном конверте.

    achievement_id ограничивает историю одной ачивкой.
    employee_id — идентификатор профиля получателя в Sigma.

    Если переданы оба фильтра, применяются оба ограничения.

    В data располагаются непосредственно факты выдачи.
    info.count обозначает количество элементов текущего ответа.

    Общее количество всей истории и параметры страниц здесь
    не вычисляются. Способ получения исходной выборки
    из Registry остаётся без изменений.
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
    payload: AchievementAwardCreate,
) -> AchievementAwardResponse:
    """Выдать ачивку и вернуть созданный факт выдачи.

    Входная схема не расширяется проектом или администратором:
    эти значения по-прежнему определяет прикладной сервис.

    HTTP 201 сохраняется. Один созданный объект помещается
    в список data только после успешного выполнения операции.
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
    award_id: UUID,
) -> SuccessfulResponse:
    """Физически удалить факт выдачи ачивки из Registry.

    Этот маршрут не изменяет историю логически и не вводит
    отдельный статус отмены. Если запись найдена и относится
    к текущему проекту Boost, она удаляется физически.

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
