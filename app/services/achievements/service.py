"""Бизнес-логика каталога ачивок."""

from uuid import UUID

from fastapi import Request, UploadFile

from app.config import settings
from app.exceptions.main_exceptions import NotFoundException
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
)
from app.libs.auth.token import token_info
from app.schemas.achievement import (
    Achievement,
    AchievementCreate,
    AchievementCreateRequest,
    AchievementList,
    AchievementPatch,
)
from app.schemas.base.token_schemas import TokenInfo
from app.services.achievements.image_service import upload_image
from app.services.registry.achievement_client import (
    AchievementRegistryClient,
    achievement_registry_client,
)


class AchievementService:
    def __init__(
        self,
        registry_client: AchievementRegistryClient | None = None,
    ):
        self.registry_client = (
            registry_client or achievement_registry_client
        )

    @staticmethod
    def _token_context(request: Request) -> TokenInfo:
        if settings.AUTH_ENABLED:
            return token_info(request)

        if settings.ENVIRONMENT.lower() != "local":
            raise RuntimeError(
                "Отключать авторизацию разрешено только "
                "в локальном окружении"
            )

        if settings.LOCAL_TEST_PROJECT_ID is None:
            raise RuntimeError(
                "Укажите LOCAL_TEST_PROJECT_ID в локальном .env"
            )

        return TokenInfo(
            project_id=settings.LOCAL_TEST_PROJECT_ID,
            account_id=settings.LOCAL_TEST_ACCOUNT_ID,
        )

    @staticmethod
    def _is_hidden(achievement: Achievement) -> bool:
        """Распознаём технический статус без изменения data.status."""
        meta = achievement.meta
        if isinstance(meta, dict):
            return meta.get("status") == "inactive"
        return getattr(meta, "status", None) == "inactive"

    @classmethod
    def _require_visible(cls, achievement: Achievement) -> None:
        """Скрытая ачивка недоступна обычным операциям каталога."""
        if cls._is_hidden(achievement):
            raise NotFoundException(
                code="ACHIEVEMENT_NOT_FOUND",
                message="Ачивка не найдена",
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

        achievement = await self.registry_client.get(
            request,
            achievement_id,
        )

        if achievement.project_id != context.project_id:
            raise NotFoundException(
                code="ACHIEVEMENT_NOT_FOUND",
                message="Ачивка не найдена в проекте",
            )

        self._require_visible(achievement)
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

        return await self.registry_client.create(
            request,
            registry_payload,
        )

    async def patch(
        self,
        request: Request,
        achievement_id: UUID,
        payload: AchievementPatch,
    ) -> Achievement:
        context = self._token_context(request)

        current = await self.registry_client.get(
            request,
            achievement_id,
        )

        if current.project_id != context.project_id:
            raise NotFoundException(
                code="ACHIEVEMENT_NOT_FOUND",
                message="Ачивка не найдена в проекте",
            )

        self._require_visible(current)

        updates = payload.model_dump(exclude_none=True)

        if payload.data is not None:
            updates["data"] = {
                **(current.data or {}),
                **payload.data,
            }

        if payload.meta is not None:
            current_meta = current.meta

            if hasattr(current_meta, "model_dump"):
                original_meta = current_meta.model_dump(
                    exclude_none=True
                )
            else:
                original_meta = current_meta or {}

            updates["meta"] = {
                **original_meta,
                **payload.meta,
            }

        patch_payload = AchievementPatch.model_validate(updates)

        return await self.registry_client.patch(
            request,
            achievement_id,
            patch_payload,
        )

    async def delete(
        self,
        request: Request,
        achievement_id: UUID,
    ) -> None:
        """Скрываем ачивку, сохраняя данные, код, историю и файлы."""
        context = self._token_context(request)
        current = await self.registry_client.get(request, achievement_id)

        # Сначала проверяем проект, даже если запись уже скрыта.
        if current.project_id != context.project_id:
            raise NotFoundException(
                code="ACHIEVEMENT_NOT_FOUND",
                message="Ачивка не найдена в проекте",
            )

        if current.id != achievement_id:
            raise IncorrectFormatInRegistryException()

        # Повторный запрос не создаёт дополнительную запись в Registry.
        if self._is_hidden(current):
            return

        # Сохраняем остальные метаданные: flags, internal_id и расширения.
        if hasattr(current.meta, "model_dump"):
            original_meta = current.meta.model_dump(exclude_none=True)
        else:
            original_meta = dict(current.meta or {})

        updated = await self.registry_client.patch(
            request,
            achievement_id,
            AchievementPatch(
                meta={**original_meta, "status": "inactive"},
            ),
        )

        # Не сообщаем об успехе, если Registry не подтвердил деактивацию
        # нужного объекта в нужном проекте.
        if (
            updated.id != achievement_id
            or updated.project_id != context.project_id
            or not self._is_hidden(updated)
        ):
            raise IncorrectFormatInRegistryException()

    async def attach_image(
        self,
        request: Request,
        achievement_id: UUID,
        file: UploadFile,
    ) -> Achievement:
        """Загрузить изображение в Storage и сохранить ссылку в ачивке."""

        # Проверяем существование и проект до загрузки в Storage.
        await self.get(request, achievement_id)

        uploaded = await upload_image(
            request=request,
            file=file,
            achievement_id=achievement_id,
        )

        # Повторно читаем текущие data внутри patch после загрузки.
        return await self.patch(
            request=request,
            achievement_id=achievement_id,
            payload=AchievementPatch(
                data={
                    "image_url": uploaded["download_link"],
                    "image_file_id": uploaded["file_id"],
                }
            ),
        )


achievement_service = AchievementService()
