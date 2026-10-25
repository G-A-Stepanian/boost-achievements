"""Проверки логического удаления ачивок без реальных внешних запросов."""

import io
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import UploadFile

from app.exceptions.main_exceptions import NotFoundException
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
)
from app.main import app
from app.schemas.achievement import Achievement, AchievementPatch
from app.schemas.base.token_schemas import TokenInfo
from app.services.achievements.service import (
    AchievementService,
    achievement_service,
)
from app.services.registry.achievement_client import AchievementRegistryClient


class AchievementDeleteServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.project_id = uuid4()
        self.achievement_id = uuid4()
        self.request = SimpleNamespace()
        self.registry = SimpleNamespace(
            get=AsyncMock(),
            patch=AsyncMock(),
        )
        self.service = AchievementService(registry_client=self.registry)

        # Подменяем только получение контекста: проверяем бизнес-логику
        # удаления отдельно от криптографической проверки JWT.
        context_patch = patch.object(
            self.service,
            "_token_context",
            return_value=TokenInfo(project_id=self.project_id),
        )
        context_patch.start()
        self.addCleanup(context_patch.stop)

    def make_achievement(self, *, hidden=False, project_id=None):
        return Achievement(
            id=self.achievement_id,
            project_id=project_id or self.project_id,
            object_code="boost_first_step",
            name="Первый шаг",
            meta={
                "status": "inactive" if hidden else "active",
                "flags": 7,
                "internal_id": 42,
                "custom_marker": "keep",
            },
            data={
                "status": "active",
                "image_url": "https://storage.invalid/icon.png",
                "image_file_id": str(uuid4()),
            },
        )

    async def test_delete_only_changes_meta_status(self):
        current = self.make_achievement()
        self.registry.get.return_value = current
        self.registry.patch.return_value = self.make_achievement(hidden=True)

        result = await self.service.delete(
            self.request,
            self.achievement_id,
        )

        self.assertIsNone(result)
        self.registry.patch.assert_awaited_once()

        args = self.registry.patch.call_args.args
        self.assertIs(args[0], self.request)
        self.assertEqual(args[1], self.achievement_id)
        self.assertIsInstance(args[2], AchievementPatch)

        # В Registry отправляем только meta. Данные ачивки, код,
        # изображение и записи истории этот запрос не затрагивает.
        self.assertEqual(
            args[2].model_dump(exclude_none=True),
            {
                "meta": {
                    "status": "inactive",
                    "flags": 7,
                    "internal_id": 42,
                    "custom_marker": "keep",
                },
            },
        )
        self.assertEqual(current.meta.status, "active")
        self.assertEqual(current.object_code, "boost_first_step")
        self.assertEqual(current.data["status"], "active")

    async def test_repeated_delete_does_not_write(self):
        self.registry.get.return_value = self.make_achievement(hidden=True)

        await self.service.delete(self.request, self.achievement_id)

        self.registry.patch.assert_not_awaited()

    async def test_foreign_project_never_writes(self):
        # Проверка проекта обязательна и для уже скрытой записи.
        for hidden in (False, True):
            with self.subTest(hidden=hidden):
                self.registry.get.return_value = self.make_achievement(
                    hidden=hidden,
                    project_id=uuid4(),
                )
                with self.assertRaises(NotFoundException):
                    await self.service.delete(
                        self.request,
                        self.achievement_id,
                    )

        self.registry.patch.assert_not_awaited()

    async def test_missing_achievement_never_writes(self):
        self.registry.get.side_effect = NotFoundException()

        with self.assertRaises(NotFoundException):
            await self.service.delete(self.request, self.achievement_id)

        self.registry.patch.assert_not_awaited()

    async def test_wrong_object_returned_by_get_is_rejected(self):
        self.registry.get.return_value = self.make_achievement().model_copy(
            update={"id": uuid4()},
        )

        with self.assertRaises(IncorrectFormatInRegistryException):
            await self.service.delete(self.request, self.achievement_id)

        self.registry.patch.assert_not_awaited()

    async def test_registry_must_confirm_expected_deactivation(self):
        # Ответ с активным статусом, чужим проектом или другим объектом
        # не считается успешным удалением.
        invalid_results = (
            self.make_achievement(),
            self.make_achievement(hidden=True, project_id=uuid4()),
            self.make_achievement(hidden=True).model_copy(
                update={"id": uuid4()},
            ),
        )
        self.registry.get.return_value = self.make_achievement()

        for updated in invalid_results:
            with self.subTest(result=updated):
                self.registry.patch.return_value = updated
                with self.assertRaises(IncorrectFormatInRegistryException):
                    await self.service.delete(
                        self.request,
                        self.achievement_id,
                    )

    async def test_hidden_achievement_is_not_available_by_get(self):
        self.registry.get.return_value = self.make_achievement(hidden=True)

        with self.assertRaises(NotFoundException):
            await self.service.get(self.request, self.achievement_id)

    async def test_hidden_achievement_cannot_be_edited_or_restored(self):
        self.registry.get.return_value = self.make_achievement(hidden=True)

        # Обычный PATCH не должен восстанавливать уже скрытую ачивку.
        with self.assertRaises(NotFoundException):
            await self.service.patch(
                self.request,
                self.achievement_id,
                AchievementPatch(
                    name="Новое имя",
                    meta={"status": "active"},
                ),
            )

        self.registry.patch.assert_not_awaited()

    async def test_hidden_achievement_never_uploads_image(self):
        self.registry.get.return_value = self.make_achievement(hidden=True)
        file = UploadFile(
            filename="icon.png",
            file=io.BytesIO(b"image"),
        )

        with patch(
            "app.services.achievements.service.upload_image",
            new_callable=AsyncMock,
        ) as upload:
            with self.assertRaises(NotFoundException):
                await self.service.attach_image(
                    self.request,
                    self.achievement_id,
                    file,
                )

        upload.assert_not_awaited()
        self.registry.patch.assert_not_awaited()

    async def test_draft_with_active_registry_meta_remains_readable(self):
        # Бизнес-черновик не равнозначен технически удалённой записи.
        draft = self.make_achievement()
        draft.data["status"] = "draft"
        self.registry.get.return_value = draft

        result = await self.service.get(
            self.request,
            self.achievement_id,
        )

        self.assertIs(result, draft)


class AchievementDeleteRegistryTests(unittest.IsolatedAsyncioTestCase):
    async def test_catalog_filter_is_sent_before_pagination(self):
        project_id = uuid4()
        client = AchievementRegistryClient("https://registry.invalid/api")

        with patch(
            "app.services.registry.achievement_client.interact_with_registry",
            new_callable=AsyncMock,
            return_value={
                "count": 0,
                "next": None,
                "previous": None,
                "results": [],
            },
        ) as interact:
            result = await client.list(
                object(),
                project_id=project_id,
                limit=10,
                offset=20,
            )

        params = interact.call_args.kwargs["params"]
        self.assertEqual(params["project_id"], str(project_id))
        self.assertEqual(params["meta_status"], "active")
        self.assertEqual(params["limit"], 10)
        self.assertEqual(params["offset"], 20)
        self.assertEqual(result.count, 0)


class AchievementDeleteEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def test_endpoint_returns_204_without_body(self):
        achievement_id = uuid4()

        # Здесь проверяем HTTP-контракт, а не права:
        # для проверки реального декоратора нужен отдельный тест
        # с AUTH_ENABLED=True до импорта приложения.
        with patch.object(
            achievement_service,
            "delete",
            new_callable=AsyncMock,
            return_value=None,
        ) as delete:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                response = await client.delete(
                    f"/achievements/{achievement_id}",
                )

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")
        delete.assert_awaited_once()
        self.assertEqual(delete.call_args.args[1], achievement_id)

    async def test_openapi_contains_delete_without_response_body(self):
        # Строим актуальную схему, не полагаясь на кеш app.openapi().
        from fastapi.openapi.utils import get_openapi

        schema = get_openapi(
            title=app.title,
            version=app.version,
            routes=app.routes,
        )
        operation = schema["paths"]["/achievements/{achievement_id}"]["delete"]

        self.assertIn("204", operation["responses"])
        self.assertNotIn(
            "content",
            operation["responses"]["204"],
        )


if __name__ == "__main__":
    unittest.main()
