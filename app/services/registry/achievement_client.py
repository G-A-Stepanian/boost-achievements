from typing import Any
from uuid import UUID

from fastapi import Request

from app.config import settings
from app.schemas.achievement import Achievement, AchievementCreate, AchievementList, AchievementPatch
from app.services.base.registry.registry_interaction import interact_with_registry
from app.services.base.utils import Method, Timeout


class AchievementRegistryClient:
    def __init__(self, base_url: str | None = None):
        self.base_url = (base_url or settings.SERVICE_REGISTRY_URL).rstrip("/")

    async def list(
        self,
        request: Request,
        *,
        project_id: UUID,
        account_id: UUID | None = None,
        user_id: UUID | None = None,
        limit: int | None = None,
        offset: int | None = None,
        search: str | None = None,
        ordering: str | None = None,
        object_type: str | None = None,
        object_code: str | None = None,
    ) -> AchievementList:
        params: dict[str, Any] = {
            "project_id": str(project_id),
            "account_id": str(account_id) if account_id else None,
            "user_id": str(user_id) if user_id else None,
            "limit": limit,
            "offset": offset,
            "search": search,
            "ordering": ordering,
            "object_type": object_type,
            "object_code": object_code,
        }
        params = {key: value for key, value in params.items() if value is not None}

        data = await interact_with_registry(
            request=request,
            method=Method.GET,
            registry_url=self.base_url,
            registry_name="achievements",
            params=params,
            active_records=False,
            timeout=Timeout.MEDIUM,
        )
        if isinstance(data, list):
            return AchievementList(count=len(data), results=[Achievement.model_validate(item) for item in data])
        return AchievementList.model_validate(data)

    async def get(self, request: Request, achievement_id: UUID) -> Achievement:
        data = await interact_with_registry(
            request=request,
            method=Method.GET,
            registry_url=self.base_url,
            registry_name="achievement",
            _id=achievement_id,
            active_records=False,
            timeout=Timeout.MEDIUM,
        )
        return Achievement.model_validate(data)

    async def create(self, request: Request, payload: AchievementCreate) -> Achievement:
        data = await interact_with_registry(
            request=request,
            method=Method.POST,
            registry_url=self.base_url,
            registry_name="achievement",
            data=payload.model_dump(exclude_none=True),
            active_records=False,
            timeout=Timeout.MEDIUM,
        )
        return Achievement.model_validate(data)

    async def patch(
        self,
        request: Request,
        achievement_id: UUID,
        payload: AchievementPatch,
    ) -> Achievement:
        data = await interact_with_registry(
            request=request,
            method=Method.PATCH,
            registry_url=self.base_url,
            registry_name="achievement",
            _id=achievement_id,
            data=payload.model_dump(exclude_none=True),
            active_records=False,
            timeout=Timeout.MEDIUM,
        )
        return Achievement.model_validate(data)


achievement_registry_client = AchievementRegistryClient()
