"""HTTP-контракт создания и изменения ачивок.

Настоящий роутер используется с подменёнными сервисными методами.
Внешние компоненты не вызываются.

Корректный POST содержит обязательный data.status.
PATCH не обязан повторять текущий статус.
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
from app.schemas.achievement import (
    Achievement,
    AchievementCreateRequest,
    AchievementPatch,
)


router_module = importlib.import_module("app.routers.achievements")


class AchievementWriteResponseContractTests(
    unittest.IsolatedAsyncioTestCase,
):
    """Проверить конверт, HTTP-статусы и аргументы сервиса."""

    def setUp(self):
        """Создать отдельное приложение и управляемые подмены."""

        clear_context()
        self.addCleanup(clear_context)

        self.achievement_id = uuid4()
        self.project_id = uuid4()

        self.achievement = Achievement(
            id=self.achievement_id,
            project_id=self.project_id,
            object_code="boost_first_step",
            name="Первый шаг",
            meta={"status": "active"},
            data={
                "description": "Первое задание",
                "status": "active",
            },
        )

        self.create_mock = AsyncMock(
            return_value=self.achievement,
        )
        self.patch_mock = AsyncMock(
            return_value=self.achievement,
        )

        create_patch = patch.object(
            router_module.achievement_service,
            "create",
            new=self.create_mock,
        )
        create_patch.start()
        self.addCleanup(create_patch.stop)

        update_patch = patch.object(
            router_module.achievement_service,
            "patch",
            new=self.patch_mock,
        )
        update_patch.start()
        self.addCleanup(update_patch.stop)

        self.assertIs(
            router_module.achievement_service.create,
            self.create_mock,
        )
        self.assertIs(
            router_module.achievement_service.patch,
            self.patch_mock,
        )

        self.app = FastAPI()
        self.app.state.auth_config = AuthConfig(
            debug_mode=DebugMode.DEV,
            permissions={},
            groups={},
        )
        self.app.add_middleware(SessionContextMiddleware)
        self.app.include_router(router_module.router)
        register_exception_handlers(self.app)

    async def send(self, method, path, payload):
        """Выполнить запрос через ASGI с обязательным Project-ID."""

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(
                app=self.app,
                raise_app_exceptions=True,
            ),
            base_url="http://test",
        ) as client:
            return await client.request(
                method,
                path,
                json=payload,
                headers={
                    "X-Session-ID": str(uuid4()),
                    "Project-ID": str(self.project_id),
                },
            )

    def assert_achievement_response(self, response, expected_status):
        """Проверить конверт и сохранение предметного результата."""

        self.assertEqual(
            response.status_code,
            expected_status,
            response.text,
        )
        body = response.json()

        self.assertEqual(set(body), {"detail", "data", "info"})
        self.assertEqual(body["detail"]["code"], "OK")
        self.assertTrue(body["detail"]["message"])
        self.assertIsInstance(body["data"], list)
        self.assertEqual(len(body["data"]), 1)
        self.assertEqual(
            body["info"]["api_version"],
            settings.VERSION,
        )

        actual = Achievement.model_validate(body["data"][0])
        self.assertEqual(
            actual.model_dump(mode="json"),
            self.achievement.model_dump(mode="json"),
        )

    async def test_create_returns_201_with_single_item_list(self):
        """POST возвращает один объект внутри массива data."""

        payload = {
            "name": "Первый шаг",
            "object_code": "boost_first_step",
            "data": {
                "description": "Первое задание",
                "status": "active",
            },
        }

        response = await self.send(
            "POST",
            "/achievements",
            payload,
        )

        self.assert_achievement_response(response, 201)
        self.create_mock.assert_awaited_once()
        self.patch_mock.assert_not_awaited()

        sent = self.create_mock.await_args.args[1]
        self.assertIsInstance(sent, AchievementCreateRequest)
        self.assertEqual(
            sent.model_dump(exclude_none=True),
            payload,
        )

    async def test_patch_returns_200_and_preserves_service_arguments(self):
        """PATCH передаёт только изменение без обязательного статуса."""

        payload = {
            "name": "Обновлённое имя",
            "data": {"description": "Новое описание"},
        }

        response = await self.send(
            "PATCH",
            f"/achievements/{self.achievement_id}",
            payload,
        )

        self.assert_achievement_response(response, 200)
        self.patch_mock.assert_awaited_once()
        self.create_mock.assert_not_awaited()

        args = self.patch_mock.await_args.args
        self.assertEqual(args[1], self.achievement_id)
        self.assertIsInstance(args[2], AchievementPatch)
        self.assertEqual(
            args[2].model_dump(exclude_none=True),
            payload,
        )

    async def test_patch_not_found_keeps_domain_error(self):
        """Отсутствующая запись сохраняет доменный HTTP 404."""

        self.patch_mock.side_effect = AchievementNotFound()

        response = await self.send(
            "PATCH",
            f"/achievements/{self.achievement_id}",
            {"name": "Новое имя"},
        )

        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(set(response.json()), {"detail"})
        self.assertEqual(
            response.json()["detail"]["code"],
            "ACHIEVEMENT_NOT_FOUND",
        )
        self.patch_mock.assert_awaited_once()

    async def test_invalid_create_payload_does_not_call_service(self):
        """Неверный UUID проверяется при корректном бизнес-статусе."""

        response = await self.send(
            "POST",
            "/achievements",
            {
                "name": "Ачивка",
                "object_item": "not-a-uuid",
                "data": {"status": "active"},
            },
        )

        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(set(response.json()), {"detail"})
        self.create_mock.assert_not_awaited()
        self.patch_mock.assert_not_awaited()

    async def test_invalid_patch_payload_does_not_call_service(self):
        """Некорректный PATCH отклоняется до вызова сервиса."""

        response = await self.send(
            "PATCH",
            f"/achievements/{self.achievement_id}",
            {"object_item": "not-a-uuid"},
        )

        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(set(response.json()), {"detail"})
        self.create_mock.assert_not_awaited()
        self.patch_mock.assert_not_awaited()

    def test_openapi_documents_write_response_envelopes(self):
        """OpenAPI сохраняет HTTP-статусы и тип массива data."""

        document = self.app.openapi()

        for path, method, response_status in (
            ("/achievements", "post", "201"),
            ("/achievements/{achievement_id}", "patch", "200"),
        ):
            with self.subTest(path=path, method=method):
                operation = document["paths"][path][method]
                response_schema = operation["responses"][
                    response_status
                ]["content"]["application/json"]["schema"]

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
