from uuid import UUID

from fastapi import Request

from app.config import settings
from app.exceptions.main_exceptions import NotFoundException
from app.libs.auth.token import token_info
from app.schemas.base.token_schemas import TokenInfo
from app.schemas.achievement import (
    Achievement,
    AchievementCreate,
    AchievementCreateRequest,
    AchievementList,
    AchievementPatch,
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
        context = self._token_context(request)
        achievement = await self.registry_client.get(request, achievement_id)
        if achievement.project_id != context.project_id:
            raise NotFoundException(message="Ачивка не найдена в проекте")
        return achievement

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

    async def patch(
        self, request: Request, achievement_id: UUID, payload: AchievementPatch
    ) -> Achievement:
        context = self._token_context(request)
        current = await self.registry_client.get(request, achievement_id)
        if current.project_id != context.project_id:
            raise NotFoundException(message="Ачивка не найдена в проекте")
        # Сохраняем неизменённые данные и системные поля Registry.
        updates = payload.model_dump(exclude_none=True)
        if payload.data is not None:
            updates["data"] = {**(current.data or {}), **payload.data}
        if payload.meta is not None:
            current_meta = current.meta
            original_meta = current_meta.model_dump(exclude_none=True) if hasattr(current_meta, "model_dump") else (current_meta or {})
            updates["meta"] = {**original_meta, **payload.meta}
        patch_payload = AchievementPatch.model_validate(updates)
        return await self.registry_client.patch(request, achievement_id, patch_payload)


achievement_service = AchievementService()
