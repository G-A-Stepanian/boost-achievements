from uuid import UUID

from fastapi import APIRouter, Query, Request, status

from app.libs.auth import validate_permissions
from app.schemas.achievement import (
    Achievement,
    AchievementCreateRequest,
    AchievementList,
    AchievementPatch,
)
from app.services.achievements.service import achievement_service

router = APIRouter(prefix="/achievements", tags=["Achievements"])


@router.get("", response_model=AchievementList)
@validate_permissions
async def get_achievements(
    request: Request,
    limit: int | None = Query(default=None, ge=1),
    offset: int | None = Query(default=None, ge=0),
    search: str | None = None,
    ordering: str | None = None,
    object_code: str | None = None,
) -> AchievementList:
    return await achievement_service.list(
        request,
        limit=limit,
        offset=offset,
        search=search,
        ordering=ordering,
        object_code=object_code,
    )


@router.get("/{achievement_id}", response_model=Achievement)
@validate_permissions
async def get_achievement(
    request: Request,
    achievement_id: UUID,
) -> Achievement:
    return await achievement_service.get(request, achievement_id)


@router.post("", response_model=Achievement, status_code=status.HTTP_201_CREATED)
@validate_permissions
async def create_achievement(
    request: Request,
    payload: AchievementCreateRequest,
) -> Achievement:
    return await achievement_service.create(request, payload)


@router.patch("/{achievement_id}", response_model=Achievement)
@validate_permissions("create_achievement")
async def update_achievement(
    request: Request, achievement_id: UUID, payload: AchievementPatch
) -> Achievement:
    return await achievement_service.patch(request, achievement_id, payload)
