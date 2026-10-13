from uuid import UUID

from fastapi import Request

from app.config import settings
from app.libs.auth.token import token_info
from app.schemas.base.token_schemas import TokenInfo
from app.schemas.achievement import (
    Achievement,
    AchievementCreate,
    AchievementCreateRequest,
    AchievementList,
)
from app.services.registry.achievement_client import (
    AchievementRegistryClient,
    achievement_registry_client,
)


class AchievementService:
    def __init__(self, registry_client: AchievementRegistryClient | None = None):
        self.registry_client = registry_client or achievement_registry_client

    @staticmethod
    def _token_context(request: Request) -> TokenInfo:
        if settings.AUTH_ENABLED:
            return token_info(request)

        if settings.ENVIRONMENT.lower() != "local":
            raise RuntimeError("Отключать авторизацию разрешено только в локальном окружении")
        if settings.LOCAL_TEST_PROJECT_ID is None:
            raise RuntimeError("Укажите LOCAL_TEST_PROJECT_ID в локальном .env")

        return TokenInfo(
            project_id=settings.LOCAL_TEST_PROJECT_ID,
            account_id=settings.LOCAL_TEST_ACCOUNT_ID,
        )

    async def list(
        self,
        request: Request,
        *,
        limit: int | None = None,
        offset: int | None = None,
        search: str | None = None,
        ordering: str | None = None,
        object_code: str | None = None,
    ) -> AchievementList:
        context = self._token_context(request)

        return await self.registry_client.list(
            request,
            project_id=context.project_id,
            account_id=context.account_id,
            limit=limit,
            offset=offset,
            search=search,
            ordering=ordering,
            object_code=object_code,
        )

    async def get(
        self,
        request: Request,
        achievement_id: UUID,
    ) -> Achievement:
        return await self.registry_client.get(request, achievement_id)

    async def create(
        self,
        request: Request,
        payload: AchievementCreateRequest,
    ) -> Achievement:
        context = self._token_context(request)

        registry_payload = AchievementCreate(
            project_id=context.project_id,
            account_id=context.account_id,
            **payload.model_dump(exclude_none=True),
        )

        return await self.registry_client.create(request, registry_payload)


achievement_service = AchievementService()
