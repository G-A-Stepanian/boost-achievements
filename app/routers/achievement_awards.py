from uuid import UUID

from fastapi import APIRouter, Request, status

from app.libs.auth import validate_permissions
from app.schemas.achievement_award import (
    AchievementAward,
    AchievementAwardCreate,
    AchievementAwardList,
)
from app.services.achievements.award_service import achievement_award_service

router = APIRouter(prefix="/achievement-awards", tags=["Achievement awards"])


@router.get("", response_model=AchievementAwardList)
@validate_permissions("view_achievement_awards")
async def get_achievement_awards(
    request: Request, achievement_id: UUID | None = None
) -> AchievementAwardList:
    return await achievement_award_service.list(request, achievement_id=achievement_id)


@router.post("", response_model=AchievementAward, status_code=status.HTTP_201_CREATED)
@validate_permissions("issue_achievement_award")
async def issue_achievement_award(
    request: Request, payload: AchievementAwardCreate
) -> AchievementAward:
    return await achievement_award_service.create(request, payload)
