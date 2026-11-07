"""Изолированные проверки последовательности Storage → Registry.

Storage заменён AsyncMock, а бизнес-логика AchievementService
остаётся настоящей. Сетевых обращений в этих тестах нет.
"""

import unittest
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from fastapi import Request

from app.exceptions.main_exceptions import NotFoundException
from app.schemas.achievement import (
    Achievement,
    AchievementCreateRequest,
    AchievementPatch,
)
from app.schemas.base.token_schemas import TokenInfo
from app.services.achievements.image_service import (
    AchievementImageSaveError,
    AchievementImageService,
)
from app.services.achievements.service import AchievementService
from app.services.achievements.storage_client import (
    StorageUploadError,
    UploadedAchievementImage,
)


class AchievementImageServiceTests(unittest.IsolatedAsyncioTestCase):
    """Проверить передачу ссылки и порядок внешних операций."""

    def setUp(self):
        self.project_id = uuid4()
        self.achievement_id = uuid4()
        self.file_id = uuid4()
        self.link = "https://storage.test/download/new-image"

        self.request = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/",
                "headers": [],
            },
        )

        self.current = Achievement(
            id=self.achievement_id,
            project_id=self.project_id,
            name="Ачивка",
            data={
                "description": "Сохранить описание",
                "image_url": "https://storage.test/download/old-image",
            },
            meta={"status": "active"},
        )

        # Подменяем только внешнюю границу Registry.
        self.registry = Mock()
        self.registry.get = AsyncMock(return_value=self.current)
        self.registry.create = AsyncMock(return_value=self.current)
        self.registry.patch = AsyncMock(return_value=self.current)

        self.achievements = AchievementService(
            registry_client=self.registry,
        )
        self.achievements._token_context = Mock(
            return_value=TokenInfo(project_id=self.project_id),
        )

        self.storage = Mock()
        self.storage.upload = AsyncMock(
            return_value=UploadedAchievementImage(
                file_id=self.file_id,
                download_link=self.link,
            ),
        )

        self.service = AchievementImageService(
            achievement_service=self.achievements,
            storage_client=self.storage,
        )

        # Сервис получает уже проверенные байты.
        # Декодирование изображения не входит в эти тесты.
        self.content = b"validated-image-content"
        self.content_type = "image/png"

    async def test_create_preserves_data_and_uses_storage_link(self):
        """Сохранить ссылку Storage, не изменив исходный payload."""

        payload = AchievementCreateRequest(
            name="Новая ачивка",
            data={
                "description": "Описание",
                "image_url": "https://client.test/ignored",
            },
        )
        original = payload.model_dump()

        # Общий mock фиксирует порядок операций разных клиентов.
        calls = Mock()
        calls.attach_mock(self.storage.upload, "upload")
        calls.attach_mock(self.registry.create, "create")

        await self.service.create(
            self.request,
            payload,
            content=self.content,
            content_type=self.content_type,
        )

        self.storage.upload.assert_awaited_once_with(
            self.request,
            project_id=self.project_id,
            content=self.content,
            content_type=self.content_type,
        )
        self.registry.create.assert_awaited_once()

        saved = self.registry.create.await_args.args[1]
        self.assertEqual(saved.project_id, self.project_id)
        self.assertEqual(saved.name, "Новая ачивка")
        self.assertEqual(
            saved.data,
            {
                "description": "Описание",
                "image_url": self.link,
            },
        )
        self.assertEqual(payload.model_dump(), original)
        self.assertEqual(
            [call[0] for call in calls.mock_calls],
            ["upload", "create"],
        )

    async def test_patch_preserves_existing_data(self):
        """Заменить ссылку, сохранив остальные поля ачивки."""

        payload = AchievementPatch(data={"points": 10})
        original = payload.model_dump()

        await self.service.patch(
            self.request,
            self.achievement_id,
            payload,
            content=self.content,
            content_type=self.content_type,
        )

        self.storage.upload.assert_awaited_once()
        self.registry.patch.assert_awaited_once()

        saved = self.registry.patch.await_args.args[2]
        self.assertEqual(
            saved.data,
            {
                "description": "Сохранить описание",
                "image_url": self.link,
                "points": 10,
            },
        )
        self.assertEqual(payload.model_dump(), original)

    async def test_foreign_project_denied_before_upload(self):
        """Не загружать файл для ачивки другого проекта."""

        self.registry.get.return_value = self.current.model_copy(
            update={"project_id": uuid4()},
        )

        with self.assertRaises(NotFoundException):
            await self.service.patch(
                self.request,
                self.achievement_id,
                AchievementPatch(),
                content=self.content,
                content_type=self.content_type,
            )

        self.storage.upload.assert_not_awaited()
        self.registry.patch.assert_not_awaited()

    async def test_hidden_achievement_denied_before_upload(self):
        """Не загружать файл для логически удалённой ачивки."""

        self.registry.get.return_value = self.current.model_copy(
            update={"meta": {"status": "inactive"}},
        )

        with self.assertRaises(NotFoundException):
            await self.service.patch(
                self.request,
                self.achievement_id,
                AchievementPatch(),
                content=self.content,
                content_type=self.content_type,
            )

        self.storage.upload.assert_not_awaited()
        self.registry.patch.assert_not_awaited()

    async def test_storage_error_prevents_registry_write(self):
        """Не создавать ачивку, если загрузка завершилась ошибкой."""

        error = StorageUploadError(
            "STORAGE_UPLOAD_UNKNOWN",
            outcome_unknown=True,
        )
        self.storage.upload.side_effect = error

        with self.assertRaises(StorageUploadError) as caught:
            await self.service.create(
                self.request,
                AchievementCreateRequest(name="Ачивка"),
                content=self.content,
                content_type=self.content_type,
            )

        self.assertIs(caught.exception, error)
        self.storage.upload.assert_awaited_once()
        self.registry.create.assert_not_awaited()

    async def test_registry_error_preserves_uploaded_file_id(self):
        """Сохранить ID файла без повторной загрузки и утечки ссылки."""

        self.registry.create.side_effect = RuntimeError(
            "Тестовая ошибка Registry",
        )

        with self.assertRaises(AchievementImageSaveError) as caught:
            await self.service.create(
                self.request,
                AchievementCreateRequest(name="Ачивка"),
                content=self.content,
                content_type=self.content_type,
            )

        self.assertEqual(caught.exception.file_id, self.file_id)
        self.assertTrue(caught.exception.outcome_unknown)
        self.assertNotIn(self.link, str(caught.exception))
        self.storage.upload.assert_awaited_once()
        self.registry.create.assert_awaited_once()

    async def test_empty_image_rejected_before_external_calls(self):
        """Не обращаться к внешним сервисам с пустым изображением."""

        with self.assertRaises(ValueError):
            await self.service.create(
                self.request,
                AchievementCreateRequest(name="Ачивка"),
                content=b"",
                content_type=self.content_type,
            )

        self.storage.upload.assert_not_awaited()
        self.registry.create.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
