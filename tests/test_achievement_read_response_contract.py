"""HTTP-контракт чтения ачивок.

Проверяется настоящий роутер с подменённым сервисом.
Каталог использует page/per_page и постраничный info.

Авторизация изолирована конфигурацией DEV.
Её настоящие проверки остаются в отдельных наборах.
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
    """Проверить ответы каталога и одиночной карточки."""

    def setUp(self):
        """Подготовить изолированное приложение и сервисные подмены."""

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
                count=1,
                results=[self.achievement],
            ),
        )
        self.get_mock = AsyncMock(return_value=self.achievement)

        service_patch = patch.multiple(
            router_module.achievement_service,
            list=self.list_mock,
            get=self.get_mock,
        )
        service_patch.start()
        self.addCleanup(service_patch.stop)

        self.app = FastAPI()
        self.app.state.auth_config = AuthConfig(
            debug_mode=DebugMode.DEV,
            permissions={},
            groups={},
        )
        self.app.add_middleware(SessionContextMiddleware)
        self.app.include_router(router_module.router)
        register_exception_handlers(self.app)

    async def get(self, path, *, params=None):
        """Вызвать приложение без внешнего сервера."""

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
        """Проверить стандартный успешный конверт."""

        self.assertEqual(response.status_code, 200, response.text)

        payload = response.json()
        self.assertEqual(
            set(payload),
            {"detail", "data", "info"},
        )
        self.assertEqual(payload["detail"]["code"], "OK")
        self.assertIsInstance(payload["detail"]["message"], str)
        self.assertTrue(payload["detail"]["message"])
        self.assertIsInstance(payload["data"], list)
        self.assertEqual(
            payload["info"]["api_version"],
            settings.VERSION,
        )

        return payload

    async def test_catalog_returns_items_in_data_and_totals_in_info(self):
        """Не смешивать длину последней страницы с общим количеством."""

        self.list_mock.return_value = AchievementList(
            count=21,
            results=[self.achievement],
        )

        response = await self.get(
            "/achievements",
            params={"page": 3, "per_page": 10},
        )
        payload = self.assert_success_envelope(response)

        self.assertEqual(len(payload["data"]), 1)
        self.assertEqual(
            payload["data"][0]["id"],
            str(self.achievement_id),
        )
        self.assertEqual(
            payload["info"],
            {
                "api_version": settings.VERSION,
                "count": 1,
                "total": 21,
                "page": 3,
                "page_size": 10,
            },
        )
        self.assertNotIn("count", payload)
        self.assertNotIn("results", payload)
        self.assertNotIn("next", payload["info"])
        self.assertNotIn("previous", payload["info"])

        self.list_mock.assert_awaited_once()
        self.get_mock.assert_not_awaited()

    async def test_catalog_preserves_query_parameters(self):
        """Преобразовать страницу и сохранить остальные фильтры."""

        self.list_mock.return_value = AchievementList(
            count=21,
            results=[self.achievement],
        )

        response = await self.get(
            "/achievements",
            params={
                "page": 3,
                "per_page": 10,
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
                "status": None,
            },
        )

    async def test_catalog_preserves_item_fields(self):
        """Не изменять предметную модель при добавлении метаданных."""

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
        self.assertEqual(payload["info"]["page"], 1)
        self.assertEqual(payload["info"]["page_size"], 50)

    async def test_card_returns_exactly_one_item_in_data(self):
        """Сохранить массив из одного объекта в ответе карточки."""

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
        """Не превращать отсутствие карточки в успешную коллекцию."""

        self.get_mock.side_effect = AchievementNotFound()

        response = await self.get(
            f"/achievements/{self.achievement_id}",
        )

        self.assertEqual(response.status_code, 404, response.text)
        payload = response.json()
        self.assertEqual(set(payload), {"detail"})
        self.assertEqual(
            payload["detail"]["code"],
            "ACHIEVEMENT_NOT_FOUND",
        )
        self.get_mock.assert_awaited_once()

    async def test_invalid_catalog_query_does_not_call_service(self):
        """Отклонить неверную пагинацию и старые имена параметров."""

        cases = (
            {"page": 0},
            {"per_page": 0},
            {"page": "bad"},
            {"limit": 10},
            {"offset": 20},
        )

        for params in cases:
            with self.subTest(params=params):
                response = await self.get(
                    "/achievements",
                    params=params,
                )

                self.assertEqual(
                    response.status_code,
                    400,
                    response.text,
                )
                self.assertEqual(set(response.json()), {"detail"})
                self.assertEqual(
                    response.json()["detail"]["code"],
                    "BAD_REQUEST",
                )
                self.list_mock.assert_not_awaited()
                self.get_mock.assert_not_awaited()

    def test_openapi_uses_standard_read_response_models(self):
        """Сохранить типизированный data и уточнить info каталога."""

        document = self.app.openapi()
        cases = (
            ("/achievements", "AchievementsResponse", False),
            (
                "/achievements/{achievement_id}",
                "AchievementResponse",
                True,
            ),
        )

        for path, model_name, single_item in cases:
            with self.subTest(path=path):
                response_schema = document["paths"][path]["get"][
                    "responses"
                ]["200"]["content"]["application/json"]["schema"]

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
                    "#/components/schemas/Achievement" if single_item
                    else "#/components/schemas/AchievementCatalogItem",
                )

                if single_item:
                    self.assertEqual(data_schema["minItems"], 1)
                    self.assertEqual(data_schema["maxItems"], 1)
                else:
                    self.assertEqual(
                        properties["info"]["$ref"],
                        "#/components/schemas/PaginationResponseInfo",
                    )


if __name__ == "__main__":
    unittest.main()
