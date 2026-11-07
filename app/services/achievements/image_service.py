"""Создание и редактирование ачивки с загрузкой изображения.

Порядок операций:
1. Проверить контекст, а при редактировании — доступность ачивки.
2. Загрузить предварительно проверенное изображение в Storage.
3. Передать полученный download_link в data.image_url.
4. Сохранить данные через существующий сервис ачивок.

Сервис не проверяет формат изображения и не принимает UploadFile.
Эту задачу выполняет входной слой до вызова методов этого класса.

Автоматических повторов, получения метаданных файла
и удаления старого изображения здесь нет.
"""

import asyncio
from uuid import UUID

from fastapi import Request

from app.exceptions.main_exceptions import NotFoundException
from app.schemas.achievement import (
    Achievement,
    AchievementCreateRequest,
    AchievementPatch,
)
from app.services.achievements.service import AchievementService
from app.services.achievements.storage_client import (
    AchievementStorageClient,
    UploadedAchievementImage,
)


class AchievementImageSaveError(Exception):
    """Сохранение ачивки завершилось ошибкой после загрузки файла.

    file_id сохраняется для последующего разбора или компенсации.
    Токен, ссылка и ответ внешнего сервиса в текст не включаются.

    Ошибка сохранения может означать неизвестный результат:
    например, Registry мог записать данные до сетевого таймаута.
    Поэтому автоматически удалять новый файл небезопасно.
    """

    def __init__(self, *, file_id: UUID) -> None:
        self.file_id = file_id
        self.outcome_unknown = True
        super().__init__("ACHIEVEMENT_IMAGE_SAVE_FAILED")


class AchievementImageService:
    """Связать загрузку изображения с существующим сервисом ачивок.

    Зависимости передаются явно, без новых глобальных клиентов
    и без зашитого адреса Storage.
    """

    def __init__(
        self,
        *,
        achievement_service: AchievementService,
        storage_client: AchievementStorageClient,
    ) -> None:
        self.achievement_service = achievement_service
        self.storage_client = storage_client

    @staticmethod
    def _validate_input(content: bytes, content_type: str) -> None:
        """Отклонить пустые аргументы до обращения к зависимостям.

        Это не проверка безопасности изображения.
        Полная проверка содержимого обязательна во входном слое.
        """

        if not content:
            raise ValueError("Нельзя загрузить пустое изображение")

        if not content_type:
            raise ValueError("Не указан проверенный MIME-тип")

    @staticmethod
    def _save_error(
        uploaded: UploadedAchievementImage,
    ) -> AchievementImageSaveError:
        """Подготовить безопасную ошибку без ссылки и токена."""

        return AchievementImageSaveError(file_id=uploaded.file_id)

    async def create(
        self,
        request: Request,
        payload: AchievementCreateRequest,
        *,
        content: bytes,
        content_type: str,
    ) -> Achievement:
        """Загрузить изображение и создать ачивку с полученной ссылкой.

        Поля исходного payload не изменяются.
        Если data.image_url уже передан, используется ссылка Storage.
        Остальные поля data сохраняются.
        """

        self._validate_input(content, content_type)
        context = self.achievement_service._token_context(request)

        uploaded = await self.storage_client.upload(
            request,
            project_id=context.project_id,
            content=content,
            content_type=content_type,
        )

        updated_payload = payload.model_copy(
            update={
                "data": {
                    **(payload.data or {}),
                    "image_url": uploaded.download_link,
                },
            },
        )

        try:
            return await self.achievement_service.create(
                request,
                updated_payload,
            )
        except asyncio.CancelledError as exc:
            # Отмена должна остаться отменой, а не обычной ошибкой.
            # ID позволяет найти уже загруженный файл без вывода ссылки.
            exc.add_note(f"Uploaded file ID: {uploaded.file_id}")
            raise
        except Exception as exc:
            # Не удаляем файл автоматически: результат записи
            # в Registry после ошибки может быть неизвестен.
            raise self._save_error(uploaded) from exc

    async def patch(
        self,
        request: Request,
        achievement_id: UUID,
        payload: AchievementPatch,
        *,
        content: bytes,
        content_type: str,
    ) -> Achievement:
        """Заменить изображение доступной ачивки текущего проекта.

        До загрузки проверяются принадлежность и видимость записи.
        Существующий patch повторно выполняет свои проверки
        и объединяет переданные поля с текущими данными Registry.
        """

        self._validate_input(content, content_type)
        context = self.achievement_service._token_context(request)

        current = await self.achievement_service.registry_client.get(
            request,
            achievement_id,
        )

        if current.project_id != context.project_id:
            raise NotFoundException(
                code="ACHIEVEMENT_NOT_FOUND",
                message="Ачивка не найдена в проекте",
            )

        self.achievement_service._require_visible(current)

        uploaded = await self.storage_client.upload(
            request,
            project_id=context.project_id,
            content=content,
            content_type=content_type,
        )

        updated_payload = payload.model_copy(
            update={
                "data": {
                    **(payload.data or {}),
                    "image_url": uploaded.download_link,
                },
            },
        )

        try:
            return await self.achievement_service.patch(
                request,
                achievement_id,
                updated_payload,
            )
        except asyncio.CancelledError as exc:
            exc.add_note(f"Uploaded file ID: {uploaded.file_id}")
            raise
        except Exception as exc:
            raise self._save_error(uploaded) from exc
