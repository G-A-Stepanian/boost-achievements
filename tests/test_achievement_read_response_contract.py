"""HTTP-контракт чтения ачивок.

Набор проверяет форму ответов реального роутера приложения.
Предметные сервисы заменены моками: обращения к Registry
и другим внешним API не выполняются.

У тестового приложения явно задана изолированная конфигурация
доступа DEV с открытыми методами. Это позволяет проверять
HTTP-контракт независимо от значения AUTH_ENABLED при импорте
роутера.

Проверки JWT, прав доступа и production-конфигурации выполняются
в отдельных тестах авторизации.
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
from app.schemas.achievement import Achievement, AchievementList


router_module = importlib.import_module("app.routers.achievements")


class AchievementReadResponseContractTests(
    unittest.IsolatedAsyncioTestCase,
):
    """Проверяет реальные HTTP-ответы GET-маршрутов ачивок."""

    def setUp(self):
        clear_context()
        self.addCleanup(clear_context)

        self.project_id = uuid4()
        self.achievement_id = uuid4()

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
                "description": "Выполнить первое задание",
                "image_url": "https://storage.invalid/icon.png",
            },
        )

        self.list_mock = AsyncMock(
            return_value=AchievementList(
                count=25,
                next=None,
                previous=None,
                results=[self.achievement],
            ),
        )
        self.get_mock = AsyncMock(
            return_value=self.achievement,
        )

        service_patch = patch.multiple(
            router_module.achievement_service,
            list=self.list_mock,
            get=self.get_mock,
        )
        service_patch.start()
        self.addCleanup(service_patch.stop)

        self.app = FastAPI()

        # Конфигурация принадлежит только этому тестовому приложению.
        # Production-настройки и глобальный AUTH_ENABLED не меняются.
        self.app.state.auth_config = AuthConfig(
            debug_mode=DebugMode.DEV,
            permissions={},
            groups={},
        )

        self.app.add_middleware(SessionContextMiddleware)
        self.app.include_router(router_module.router)
        register_exception_handlers(self.app)

    async def get(self, path, *, params=None):
        """Выполняет HTTP-запрос без внешних интеграций."""

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(
                app=self.app,
                raise_app_exceptions=True,
            ),
            base_url="http://test",
        ) as client:
            return await client.get(
                path,
                params=params,
                headers={
                    "X-Session-ID": str(uuid4()),
                    "Project-ID": str(self.project_id),
                },
            )

    def assert_success_envelope(self, response):
        """Проверяет обязательный detail и массив предметных данных."""

        self.assertEqual(
            response.status_code,
            200,
            response.text,
        )

        payload = response.json()

        self.assertIn("detail", payload)
        self.assertIn("data", payload)
        self.assertIn("info", payload)

        self.assertEqual(payload["detail"]["code"], "OK")
        self.assertIsInstance(
            payload["detail"]["message"],
            str,
        )
        self.assertTrue(payload["detail"]["message"])

        self.assertIsInstance(payload["data"], list)
        self.assertEqual(
            payload["info"]["api_version"],
            settings.VERSION,
        )

        return payload

    async def test_catalog_returns_items_in_data_and_totals_in_info(self):
        """Количество страницы и общее количество не смешиваются."""

        response = await self.get(
            "/achievements",
            params={
                "limit": 10,
                "offset": 20,
            },
        )

        payload = self.assert_success_envelope(response)

        self.assertEqual(len(payload["data"]), 1)
        self.assertEqual(
            payload["data"][0]["id"],
            str(self.achievement_id),
        )
        self.assertEqual(payload["info"]["count"], 1)
        self.assertEqual(payload["info"]["total"], 25)

        self.assertNotIn("count", payload)
        self.assertNotIn("results", payload)
        self.assertNotIn("next", payload)
        self.assertNotIn("previous", payload)

        self.list_mock.assert_awaited_once()
        self.get_mock.assert_not_awaited()

    async def test_catalog_preserves_query_parameters(self):
        """Изменение ответа не должно менять аргументы сервиса."""

        response = await self.get(
            "/achievements",
            params={
                "limit": 10,
                "offset": 20,
                "search": "Первый",
                "ordering": "name",
                "object_code": "boost_first_step",
            },
        )

        self.assert_success_envelope(response)

        self.list_mock.assert_awaited_once()
        self.assertEqual(
            self.list_mock.await_args.kwargs,
            {
                "limit": 10,
                "offset": 20,
                "search": "Первый",
                "ordering": "name",
                "object_code": "boost_first_step",
            },
        )

    async def test_catalog_preserves_item_fields(self):
        """Внешний конверт не изменяет содержимое предметной модели."""

        response = await self.get("/achievements")
        payload = self.assert_success_envelope(response)

        actual = Achievement.model_validate(payload["data"][0])

        self.assertEqual(
            actual.model_dump(mode="json"),
            self.achievement.model_dump(mode="json"),
        )
        self.assertEqual(
            actual.data["image_url"],
            "https://storage.invalid/icon.png",
        )

    async def test_card_returns_exactly_one_item_in_data(self):
        """Одиночная карточка также использует массив data."""

        response = await self.get(
            f"/achievements/{self.achievement_id}",
        )
        payload = self.assert_success_envelope(response)

        self.assertEqual(len(payload["data"]), 1)

        actual = Achievement.model_validate(payload["data"][0])

        self.assertEqual(
            actual.model_dump(mode="json"),
            self.achievement.model_dump(mode="json"),
        )

        self.get_mock.assert_awaited_once()
        self.assertEqual(
            self.get_mock.await_args.args[1],
            self.achievement_id,
        )
        self.list_mock.assert_not_awaited()

    async def test_missing_card_keeps_domain_error_without_data(self):
        """Ошибка не превращается в успешный ответ с пустым списком."""

        self.get_mock.side_effect = AchievementNotFound()

        response = await self.get(
            f"/achievements/{self.achievement_id}",
        )

        self.assertEqual(
            response.status_code,
            404,
            response.text,
        )

        payload = response.json()

        self.assertEqual(set(payload), {"detail"})
        self.assertEqual(
            payload["detail"]["code"],
            "ACHIEVEMENT_NOT_FOUND",
        )
        self.get_mock.assert_awaited_once()

    async def test_invalid_catalog_limit_does_not_call_service(self):
        """Проверка параметров остаётся перед вызовом сервиса."""

        response = await self.get(
            "/achievements",
            params={"limit": 0},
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
        self.list_mock.assert_not_awaited()
        self.get_mock.assert_not_awaited()

    def test_openapi_uses_standard_read_response_models(self):
        """Документация описывает тот же конверт, что и HTTP."""

        document = self.app.openapi()

        cases = (
            (
                "/achievements",
                "AchievementsResponse",
                False,
            ),
            (
                "/achievements/{achievement_id}",
                "AchievementResponse",
                True,
            ),
        )

        for path, model_name, single_item in cases:
            with self.subTest(path=path):
                response_schema = (
                    document["paths"][path]["get"]["responses"]["200"]
                    ["content"]["application/json"]["schema"]
                )

                self.assertEqual(
                    response_schema["$ref"],
                    f"#/components/schemas/{model_name}",
                )

                model_schema = document["components"]["schemas"][
                    model_name
                ]
                properties = model_schema["properties"]
                data_schema = properties["data"]

                self.assertIn("detail", properties)
                self.assertIn("info", properties)
                self.assertIn("data", model_schema["required"])
                self.assertEqual(data_schema["type"], "array")
                self.assertEqual(
                    data_schema["items"]["$ref"],
                    "#/components/schemas/Achievement",
                )

                if single_item:
                    self.assertEqual(data_schema["minItems"], 1)
                    self.assertEqual(data_schema["maxItems"], 1)


if __name__ == "__main__":
    unittest.main()
