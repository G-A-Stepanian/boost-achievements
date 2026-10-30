"""HTTP-контракт привязки изображения к ачивке.

Тесты проверяют HTTP-маршрут и форму ответа, подменяя прикладной
метод attach_image. Они не обращаются к Storage или Registry.

Тестовое приложение получает собственную конфигурацию доступа:
DEV с открытыми методами. Глобальные настройки авторизации
не изменяются.

Сервисные тесты test_achievement_image_attach.py сохраняются:
этот набор дополняет их, а не заменяет.

Проверки настоящей авторизации остаются в отдельных наборах.
"""

import importlib
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import FastAPI

from app.config import settings
from app.exception_handlers import register_exception_handlers
from app.exceptions.achievement_exceptions import AchievementNotFound
from app.libs.auth.schema import AuthConfig, DebugMode
from app.libs.nestorlog.context import clear_context
from app.libs.session_context import SessionContextMiddleware
from app.schemas.achievement import Achievement


router_module = importlib.import_module("app.routers.achievements")


class AchievementImageAttachResponseContractTests(
    unittest.IsolatedAsyncioTestCase,
):
    """Проверяет ответ, аргументы сервиса и формат ошибок."""

    def setUp(self):
        clear_context()
        self.addCleanup(clear_context)

        self.achievement_id = uuid4()
        self.project_id = uuid4()
        self.file_id = uuid4()
        self.image_url = (
            f"https://storage.invalid/{self.file_id}.png"
        )
        self.file_content = b"test-image-content"

        self.achievement = Achievement(
            id=self.achievement_id,
            project_id=self.project_id,
            object_code="boost_first_step",
            name="Первый шаг",
            meta={
                "status": "active",
                "flags": 7,
                "custom_marker": "keep",
            },
            data={
                "status": "active",
                "description": "Первое задание",
                "image_url": self.image_url,
                "image_file_id": str(self.file_id),
            },
        )

        self.received_file = None
        self.received_content = None

        self.attach_mock = AsyncMock(
            side_effect=self.capture_attachment,
        )

        attach_patch = patch.object(
            router_module.achievement_service,
            "attach_image",
            new=self.attach_mock,
        )
        attach_patch.start()
        self.addCleanup(attach_patch.stop)

        self.app = FastAPI()

        # Конфигурация действует только внутри этого приложения.
        # Production-настройки и глобальный AUTH_ENABLED не меняются.
        self.app.state.auth_config = AuthConfig(
            debug_mode=DebugMode.DEV,
            permissions={},
            groups={},
        )

        self.app.add_middleware(SessionContextMiddleware)
        self.app.include_router(router_module.router)
        register_exception_handlers(self.app)

    async def capture_attachment(
        self,
        *,
        request,
        achievement_id,
        file,
    ):
        """Читает файл во время вызова, пока multipart-ресурс открыт."""

        self.received_file = {
            "filename": file.filename,
            "content_type": file.content_type,
        }
        self.received_content = await file.read()

        return self.achievement

    async def send(self, achievement_id=None, *, include_file=True):
        """Отправляет multipart-запрос без внешних интеграций."""

        target_id = (
            self.achievement_id
            if achievement_id is None
            else achievement_id
        )

        files = None

        if include_file:
            files = {
                "file": (
                    "icon.png",
                    self.file_content,
                    "image/png",
                ),
            }

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(
                app=self.app,
                raise_app_exceptions=True,
            ),
            base_url="http://test",
        ) as client:
            return await client.post(
                f"/achievements/{target_id}/image",
                files=files,
                headers={
                    "X-Session-ID": str(uuid4()),
                    "Project-ID": str(self.project_id),
                },
            )

    async def test_success_returns_updated_achievement_in_list(self):
        response = await self.send()

        self.assertEqual(
            response.status_code,
            200,
            response.text,
        )

        payload = response.json()

        self.assertEqual(
            set(payload),
            {"detail", "data", "info"},
        )
        self.assertEqual(payload["detail"]["code"], "OK")
        self.assertTrue(payload["detail"]["message"])
        self.assertIsInstance(payload["data"], list)
        self.assertEqual(len(payload["data"]), 1)
        self.assertEqual(
            payload["info"]["api_version"],
            settings.VERSION,
        )

        actual = Achievement.model_validate(payload["data"][0])

        self.assertEqual(
            actual.model_dump(mode="json"),
            self.achievement.model_dump(mode="json"),
        )
        self.assertEqual(
            actual.data["image_url"],
            self.image_url,
        )
        self.assertEqual(
            actual.data["image_file_id"],
            str(self.file_id),
        )

    async def test_service_receives_original_file_and_achievement_id(self):
        response = await self.send()

        self.assertEqual(
            response.status_code,
            200,
            response.text,
        )
        self.attach_mock.assert_awaited_once()

        kwargs = self.attach_mock.await_args.kwargs

        self.assertEqual(
            kwargs["achievement_id"],
            self.achievement_id,
        )
        self.assertIn("request", kwargs)
        self.assertIn("file", kwargs)
        self.assertEqual(
            self.received_file,
            {
                "filename": "icon.png",
                "content_type": "image/png",
            },
        )
        self.assertEqual(
            self.received_content,
            self.file_content,
        )

    async def test_not_found_keeps_domain_error_without_data(self):
        self.attach_mock.side_effect = AchievementNotFound()

        response = await self.send()

        self.assertEqual(
            response.status_code,
            404,
            response.text,
        )
        self.assertEqual(
            set(response.json()),
            {"detail"},
        )
        self.assertEqual(
            response.json()["detail"]["code"],
            "ACHIEVEMENT_NOT_FOUND",
        )
        self.attach_mock.assert_awaited_once()

    async def test_missing_file_is_rejected_before_service(self):
        response = await self.send(include_file=False)

        self.assertEqual(
            response.status_code,
            400,
            response.text,
        )
        self.assertEqual(
            set(response.json()),
            {"detail"},
        )
        self.attach_mock.assert_not_awaited()

    async def test_invalid_achievement_id_is_rejected_before_service(self):
        response = await self.send(
            achievement_id="not-a-uuid",
        )

        self.assertEqual(
            response.status_code,
            400,
            response.text,
        )
        self.assertEqual(
            set(response.json()),
            {"detail"},
        )
        self.attach_mock.assert_not_awaited()

    def test_openapi_describes_achievement_response_and_multipart(self):
        """Документация сохраняет multipart и описывает конверт."""

        document = self.app.openapi()
        operation = document["paths"][
            "/achievements/{achievement_id}/image"
        ]["post"]

        self.assertIn(
            "multipart/form-data",
            operation["requestBody"]["content"],
        )

        response_schema = (
            operation["responses"]["200"]
            ["content"]["application/json"]["schema"]
        )
        self.assertEqual(
            response_schema["$ref"],
            "#/components/schemas/AchievementResponse",
        )

        model_schema = document["components"]["schemas"][
            "AchievementResponse"
        ]
        data_schema = model_schema["properties"]["data"]

        self.assertEqual(data_schema["type"], "array")
        self.assertEqual(data_schema["minItems"], 1)
        self.assertEqual(data_schema["maxItems"], 1)
        self.assertEqual(
            data_schema["items"]["$ref"],
            "#/components/schemas/Achievement",
        )


if __name__ == "__main__":
    unittest.main()
