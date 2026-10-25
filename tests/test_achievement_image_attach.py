"""Проверки прикрепления изображения к ачивке.

Сценарий связывает Storage и Registry:

1. Ачивка должна быть найдена и доступна.
2. Файл загружается в Storage.
3. Ссылка и идентификатор файла сохраняются в data ачивки.
4. При ошибке загрузки Registry не обновляется.
"""

import io
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import UploadFile

from app.exceptions.main_exceptions import (
    FailedDependencyException,
    NotFoundException,
)
from app.schemas.achievement import Achievement, AchievementPatch
from app.schemas.base.token_schemas import TokenInfo
from app.services.achievements.service import AchievementService


class AchievementImageAttachTests(unittest.IsolatedAsyncioTestCase):
    """Проверки бизнес-сценария прикрепления изображения."""

    def setUp(self):
        self.project_id = uuid4()
        self.achievement_id = uuid4()
        self.file_id = str(uuid4())
        self.download_link = f"https://storage.invalid/{self.file_id}.png"

        self.request = object()
        self.uploaded = {
            "file_id": self.file_id,
            "download_link": self.download_link,
        }

        self.registry = type(
            "RegistryClient",
            (),
            {
                "get": AsyncMock(),
                "patch": AsyncMock(),
            },
        )()

        self.service = AchievementService(
            registry_client=self.registry,
        )

        context_patch = patch.object(
            self.service,
            "_token_context",
            return_value=TokenInfo(
                project_id=self.project_id,
            ),
        )
        context_patch.start()
        self.addCleanup(context_patch.stop)

    def make_achievement(
        self,
        *,
        hidden: bool = False,
        project_id=None,
    ) -> Achievement:
        return Achievement(
            id=self.achievement_id,
            project_id=project_id or self.project_id,
            object_code="boost_first_step",
            name="Первый шаг",
            meta={
                "status": "inactive" if hidden else "active",
            },
            data={
                "status": "active",
            },
        )

    def make_file(self) -> UploadFile:
        return UploadFile(
            filename="icon.png",
            file=io.BytesIO(b"image"),
            headers={"content-type": "image/png"},
        )

    async def test_upload_result_is_saved_in_achievement_data(self):
        """Успешная загрузка сохраняет ссылку и file_id в data."""

        current = self.make_achievement()
        updated = current.model_copy(
            update={
                "data": {
                    "status": "active",
                    "image_url": self.download_link,
                    "image_file_id": self.file_id,
                },
            },
        )

        self.registry.get.return_value = current
        self.registry.patch.return_value = updated

        with patch(
            "app.services.achievements.service.upload_image",
            new_callable=AsyncMock,
            return_value=self.uploaded,
        ) as upload:
            result = await self.service.attach_image(
                self.request,
                self.achievement_id,
                self.make_file(),
            )

        self.assertIs(result, updated)

        upload.assert_awaited_once()
        self.assertEqual(
            upload.await_args.kwargs["achievement_id"],
            self.achievement_id,
        )

        # Первый get выполняется в attach_image для проверки ачивки.
        # Второй get выполняется внутри patch перед обновлением data.
        self.registry.get.assert_awaited_with(
            self.request,
            self.achievement_id,
        )
        self.assertEqual(self.registry.get.await_count, 2)

        self.registry.patch.assert_awaited_once()

        call_args = self.registry.patch.await_args.args
        self.assertEqual(call_args[0], self.request)
        self.assertEqual(call_args[1], self.achievement_id)

        patch_payload = call_args[2]
        self.assertIsInstance(patch_payload, AchievementPatch)

        # patch объединяет текущие data ачивки с данными изображения.
        self.assertEqual(
            patch_payload.data,
            {
                "status": "active",
                "image_url": self.download_link,
                "image_file_id": self.file_id,
            },
        )

    async def test_failed_upload_does_not_patch_registry(self):
        """Ошибка Storage не должна приводить к обновлению ачивки."""

        current = self.make_achievement()
        self.registry.get.return_value = current

        with patch(
            "app.services.achievements.service.upload_image",
            new_callable=AsyncMock,
            side_effect=FailedDependencyException(
                code="STORAGE_ERROR",
                message="Storage недоступен",
            ),
        ):
            with self.assertRaises(FailedDependencyException):
                await self.service.attach_image(
                    self.request,
                    self.achievement_id,
                    self.make_file(),
                )

        self.registry.get.assert_awaited_once()
        self.registry.patch.assert_not_awaited()

    async def test_foreign_achievement_is_not_uploaded(self):
        """Ачивка другого проекта не должна отправляться в Storage."""

        foreign_achievement = self.make_achievement(
            project_id=uuid4(),
        )
        self.registry.get.return_value = foreign_achievement

        with patch(
            "app.services.achievements.service.upload_image",
            new_callable=AsyncMock,
        ) as upload:
            with self.assertRaises(NotFoundException):
                await self.service.attach_image(
                    self.request,
                    self.achievement_id,
                    self.make_file(),
                )

        upload.assert_not_awaited()
        self.registry.patch.assert_not_awaited()

    async def test_hidden_achievement_is_not_uploaded(self):
        """Скрытая ачивка недоступна для прикрепления изображения."""

        hidden_achievement = self.make_achievement(hidden=True)
        self.registry.get.return_value = hidden_achievement

        with patch(
            "app.services.achievements.service.upload_image",
            new_callable=AsyncMock,
        ) as upload:
            with self.assertRaises(NotFoundException):
                await self.service.attach_image(
                    self.request,
                    self.achievement_id,
                    self.make_file(),
                )

        upload.assert_not_awaited()
        self.registry.patch.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
