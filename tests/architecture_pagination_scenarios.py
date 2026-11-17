"""Проверки архитектурной пагинации каталога и истории.

Реальные роутеры вызывают реальные сервисы и Registry-клиенты.
Подменяется только сетевое взаимодействие с Registry.

JWT подписывается временным ключом.
Production-lifespan и внешние сервисы не запускаются.
Рабочий .env не изменяется.
"""

import importlib
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI

from app.config import settings
from app.exception_handlers import register_exception_handlers
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    RegistryTimeoutException,
)
from app.libs.auth.schema import AccessLevel, AuthConfig, DebugMode
from app.libs.nestorlog.context import clear_context
from app.libs.session_context import SessionContextMiddleware
from app.openapi_docs import setup_openapi_docs


catalog_router = importlib.import_module("app.routers.achievements")
award_router = importlib.import_module("app.routers.achievement_awards")

CATALOG_PATH = "/achievements"
HISTORY_PATH = "/achievement-awards"

PATHS = (CATALOG_PATH, HISTORY_PATH)
PERMISSIONS = {
    CATALOG_PATH: "get_achievements",
    HISTORY_PATH: "view_achievement_awards",
}


class ArchitecturePaginationTests(unittest.IsolatedAsyncioTestCase):
    """Проверить новый контракт на обоих HTTP-маршрутах."""

    @classmethod
    def setUpClass(cls):
        """Подготовить временный ключ для настоящего тестового JWT."""

        super().setUpClass()
        cls.private_key = rsa.generate_private_key(
            public_exponent=65537,
            key_size=2048,
        )
        cls.public_key = cls.private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("utf-8")

    def setUp(self):
        """Создать независимые данные, приложение и сетевые подмены."""

        clear_context()
        self.addCleanup(clear_context)

        self.project_id = uuid4()
        self.user_id = uuid4()
        self.achievement_id = uuid4()
        self.employee_id = uuid4()
        self.when = datetime(2026, 1, 2, tzinfo=timezone.utc)

        self.catalog_rows = [
            {
                "id": str(uuid4()),
                "project_id": str(self.project_id),
                "name": f"Ачивка {index}",
                "object_code": f"achievement-{index}",
                "meta": {"status": "active"},
                "data": {
                    "status": "active",
                    "description": f"Описание {index}",
                },
            }
            for index in range(5)
        ]

        self.award_rows = [
            {
                "id": str(uuid4()),
                "project_id": str(self.project_id),
                "object_type": "boost_achievement_award",
                "object_item": str(self.achievement_id),
                "object_code": f"award-{index}",
                "created_date": (
                    self.when - timedelta(days=index)
                ).isoformat(),
                "meta": {"status": "active"},
                "data": {
                    "employee_id": str(self.employee_id),
                    "granted_by": str(self.user_id),
                    "reason": f"Основание {index}",
                },
            }
            for index in range(5)
        ]

        self.app = FastAPI()
        self.app.state.auth_config = AuthConfig(
            debug_mode=DebugMode.PROD,
            permissions={
                permission: AccessLevel.AUTHORIZED
                for permission in PERMISSIONS.values()
            },
            groups={},
        )
        self.app.add_middleware(SessionContextMiddleware)
        self.app.include_router(catalog_router.router)
        self.app.include_router(award_router.router)
        register_exception_handlers(self.app)
        setup_openapi_docs(self.app)

        settings_patch = patch.multiple(
            settings,
            AUTH_ENABLED=True,
            JWT_ALGORITHM="RS256",
            ACCESS_TOKEN_PUBLIC_KEY=self.public_key,
        )
        settings_patch.start()
        self.addCleanup(settings_patch.stop)

        catalog_patch = patch(
            "app.services.registry.achievement_client."
            "interact_with_registry",
            new_callable=AsyncMock,
            side_effect=self.catalog_response,
        )
        self.catalog_io = catalog_patch.start()
        self.addCleanup(catalog_patch.stop)

        award_patch = patch(
            "app.services.registry.award_client."
            "interact_with_registry",
            new_callable=AsyncMock,
            side_effect=self.award_response,
        )
        self.award_io = award_patch.start()
        self.addCleanup(award_patch.stop)

    @staticmethod
    def make_page(rows, params):
        """Сымитировать одну страницу с общим количеством Registry."""

        limit = params["limit"]
        offset = params["offset"]

        return {
            "count": len(rows),
            "results": rows[offset:offset + limit],
            "next": "https://registry.private.invalid/next",
            "previous": "https://registry.private.invalid/previous",
        }

    def catalog_response(self, **kwargs):
        """Вернуть страницу каталога по переданным клиентом параметрам."""

        params = kwargs["params"]
        rows = self.catalog_rows
        if "data" in params:
            key, value = params["data"].split("=", 1)
            self.assertEqual(key, "status__exact")
            rows = [row for row in rows if row["data"].get("status") == value]
        if params.get("search"):
            term = params["search"].lower()
            rows = [
                row for row in rows
                if term in row["name"].lower()
                or term in row["data"].get("description", "").lower()
            ]
        return self.make_page(rows, params)

    def award_response(self, **kwargs):
        """Вернуть страницу истории по переданным клиентом параметрам."""

        params = kwargs["params"]
        rows = self.award_rows
        if params.get("object_item"):
            ids = params["object_item"].split(",")
            rows = [row for row in rows if row["object_item"] in ids]
        return self.make_page(rows, params)

    def make_token(self):
        """Подписать JWT с разрешениями чтения обоих списков."""

        return jwt.encode(
            {
                "sub": {
                    "project_id": str(self.project_id),
                    "user_id": str(self.user_id),
                    "permissions": {
                        settings.SERVICE_NAME: list(
                            PERMISSIONS.values(),
                        ),
                    },
                },
                "exp": int(time.time()) + 300,
            },
            self.private_key,
            algorithm="RS256",
        )

    async def get(self, path, params=None):
        """Вызвать приложение без production-lifespan и внешней сети."""

        self.catalog_io.reset_mock()
        self.award_io.reset_mock()

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://test",
        ) as client:
            return await client.get(
                path,
                params=params,
                headers={
                    "Project-ID": str(self.project_id),
                    "Authorization": f"Bearer {self.make_token()}",
                    "X-Session-ID": str(uuid4()),
                },
            )

    def operation_for(self, path):
        """Выбрать сетевую подмену соответствующего Registry-клиента."""

        return (
            self.catalog_io
            if path == CATALOG_PATH
            else self.award_io
        )

    def assert_no_registry(self):
        """Убедиться, что входная ошибка не вызвала Registry."""

        self.catalog_io.assert_not_awaited()
        self.award_io.assert_not_awaited()

    def assert_page(self, response, *, page, size, count, total):
        """Проверить полный конверт и точный состав метаданных."""

        self.assertEqual(response.status_code, 200, response.text)

        body = response.json()
        self.assertEqual(set(body), {"detail", "data", "info"})
        self.assertEqual(body["detail"]["code"], "OK")
        self.assertIsInstance(body["data"], list)
        self.assertEqual(len(body["data"]), count)
        self.assertEqual(
            body["info"],
            {
                "api_version": settings.VERSION,
                "count": count,
                "total": total,
                "page": page,
                "page_size": size,
            },
        )

        return body

    async def test_defaults_use_one_registry_page(self):
        """Без параметров оба маршрута запрашивают limit=50, offset=0."""

        for path in PATHS:
            with self.subTest(path=path):
                response = await self.get(path)
                self.assert_page(
                    response,
                    page=1,
                    size=50,
                    count=5,
                    total=5,
                )

                operation = self.operation_for(path)
                operation.assert_awaited_once()

                params = operation.await_args.kwargs["params"]
                self.assertEqual(params["limit"], 50)
                self.assertEqual(params["offset"], 0)
                self.assertEqual(
                    params["project_id"],
                    str(self.project_id),
                )

    async def test_middle_last_and_out_of_range_pages(self):
        """Проверить преобразование номера страницы и остаток выборки."""

        for path in PATHS:
            for page, count in ((2, 2), (3, 1), (9, 0)):
                with self.subTest(path=path, page=page):
                    response = await self.get(
                        path,
                        {"page": page, "per_page": 2},
                    )
                    self.assert_page(
                        response,
                        page=page,
                        size=2,
                        count=count,
                        total=5,
                    )

                    operation = self.operation_for(path)
                    operation.assert_awaited_once()
                    params = operation.await_args.kwargs["params"]
                    self.assertEqual(params["limit"], 2)
                    self.assertEqual(params["offset"], (page - 1) * 2)

    async def test_empty_collections_keep_existing_success(self):
        """Не вводить новый статус для полностью пустой выборки."""

        self.catalog_rows = []
        self.award_rows = []

        for path in PATHS:
            with self.subTest(path=path):
                response = await self.get(path)
                self.assert_page(
                    response,
                    page=1,
                    size=50,
                    count=0,
                    total=0,
                )

    async def test_legacy_parameters_are_rejected(self):
        """Отклонить старые параметры, включая пустые и смешанные."""

        cases = (
            {"limit": 2},
            {"offset": 0},
            {"limit": "", "offset": ""},
            {"page": 2, "per_page": 2, "limit": 2},
            {"page": 2, "offset": 2},
        )

        for path in PATHS:
            for params in cases:
                with self.subTest(path=path, params=params):
                    response = await self.get(path, params)

                    self.assertEqual(
                        response.status_code,
                        400,
                        response.text,
                    )
                    self.assertEqual(
                        response.json()["detail"]["code"],
                        "BAD_REQUEST",
                    )
                    self.assert_no_registry()

    async def test_invalid_page_parameters_are_rejected(self):
        """Ошибки параметров преобразуются обработчиком BOOST в 400."""

        cases = (
            {"page": 0},
            {"page": -1},
            {"page": ""},
            {"page": "bad"},
            {"per_page": 0},
            {"per_page": -1},
            {"per_page": ""},
            {"per_page": "1.5"},
        )

        for path in PATHS:
            for params in cases:
                with self.subTest(path=path, params=params):
                    response = await self.get(path, params)

                    self.assertEqual(
                        response.status_code,
                        400,
                        response.text,
                    )
                    self.assertEqual(
                        response.json()["detail"]["code"],
                        "BAD_REQUEST",
                    )
                    self.assert_no_registry()

    async def test_catalog_filters_and_nested_data_are_preserved(self):
        """Передать фильтры в Registry, не уплощая предметный data."""

        response = await self.get(
            CATALOG_PATH,
            {
                "page": 2,
                "per_page": 2,
                "search": "Ачивка",
                "ordering": "-created_date",
            },
        )
        body = self.assert_page(
            response,
            page=2,
            size=2,
            count=2,
            total=5,
        )

        params = self.catalog_io.await_args.kwargs["params"]
        self.assertEqual(params["search"], "Ачивка")
        self.assertEqual(params["ordering"], "-created_date")
        self.assertEqual(
            body["data"][0]["data"],
            self.catalog_rows[2]["data"],
        )

    async def test_catalog_status_filters_before_pagination(self):
        self.catalog_rows[1]["data"]["status"] = "draft"
        self.catalog_rows[3]["data"]["status"] = "archived"
        self.catalog_rows[4]["data"]["status"] = "archived"

        for value, indices in (
            ("active", [0, 2]), ("draft", [1]), ("archived", [3, 4]),
        ):
            for page, index in enumerate(indices, 1):
                with self.subTest(value=value, page=page):
                    response = await self.get(CATALOG_PATH, {
                        "status": value, "page": page, "per_page": 1,
                    })
                    body = self.assert_page(
                        response, page=page, size=1, count=1, total=len(indices),
                    )
                    self.assertEqual(
                        body["data"][0]["id"], self.catalog_rows[index]["id"],
                    )
                    params = self.catalog_io.await_args.kwargs["params"]
                    self.assertEqual(params["data"], f"status__exact={value}")
                    self.assertEqual(params["meta_status"], "active")
                    self.assertEqual(params["offset"], page - 1)

        response = await self.get(CATALOG_PATH)
        self.assert_page(response, page=1, size=50, count=5, total=5)
        self.assertNotIn("data", self.catalog_io.await_args.kwargs["params"])

    async def test_catalog_status_search_and_counts(self):
        self.prepare_grouped_awards()
        self.catalog_rows[0]["data"]["status"] = "archived"
        self.catalog_rows[2]["data"]["status"] = "archived"
        response = await self.get(CATALOG_PATH, {
            "status": "archived", "search": "Ачивка 0",
            "page": 1, "per_page": 1, "include_awarded_count": "true",
        })
        body = self.assert_page(response, page=1, size=1, count=1, total=1)
        self.assertEqual(body["data"][0]["awarded_count"], 2)
        self.assertEqual(
            self.award_io.await_args.kwargs["params"]["object_item"],
            self.catalog_rows[0]["id"],
        )
        response = await self.get(CATALOG_PATH, {
            "status": "draft", "include_awarded_count": "true",
        })
        self.assert_page(response, page=1, size=50, count=0, total=0)
        self.award_io.assert_not_awaited()

    async def test_invalid_catalog_status_does_not_call_registry(self):
        for value in ("all", "inactive", "ACTIVE", "", " active", "null"):
            with self.subTest(value=value):
                response = await self.get(CATALOG_PATH, {"status": value})
                self.assertEqual(response.status_code, 400, response.text)
                self.assertEqual(response.json()["detail"]["code"], "BAD_REQUEST")
                self.assert_no_registry()

    async def test_catalog_rejects_wrong_registry_status(self):
        self.catalog_io.side_effect = None
        self.catalog_io.return_value = {
            "count": 1, "results": [self.catalog_rows[0]],
        }
        response = await self.get(CATALOG_PATH, {"status": "archived"})
        self.assertEqual(response.status_code, 424, response.text)

    def test_catalog_status_openapi(self):
        schema = self.app.openapi()
        operation = schema["paths"][CATALOG_PATH]["get"]
        param = next(p for p in operation["parameters"] if p["name"] == "status")
        self.assertFalse(param["required"])
        self.assertEqual(param.get("description", ""), "")
        enum = schema["components"]["schemas"]["AchievementStatus"]
        self.assertEqual(set(enum["enum"]), {"active", "draft", "archived"})
        self.assertEqual(enum.get("description", ""), "")

    async def test_history_filters_and_ordering_are_preserved(self):
        """Передать оба фильтра до пагинации и сохранить порядок."""

        response = await self.get(
            HISTORY_PATH,
            {
                "page": 2,
                "per_page": 2,
                "achievement_id": str(self.achievement_id),
                "employee_id": str(self.employee_id),
            },
        )
        body = self.assert_page(
            response,
            page=2,
            size=2,
            count=2,
            total=5,
        )

        params = self.award_io.await_args.kwargs["params"]
        self.assertEqual(
            params["object_item"],
            str(self.achievement_id),
        )
        self.assertEqual(
            params["data"],
            f"employee_id__exact={self.employee_id}",
        )
        self.assertEqual(params["ordering"], "-created_date,-id")
        self.assertEqual(
            [item["id"] for item in body["data"]],
            [item["id"] for item in self.award_rows[2:4]],
        )

    async def test_catalog_does_not_invent_total(self):
        """Отклонить массив страницы и неверные метаданные Registry."""

        cases = (
            self.catalog_rows,
            {"results": self.catalog_rows},
            {"count": "5", "results": self.catalog_rows},
            {"count": True, "results": self.catalog_rows},
            {"count": -1, "results": []},
            {"count": 5, "results": self.catalog_rows[:1]},
        )

        self.catalog_io.side_effect = None

        for payload in cases:
            with self.subTest(payload=payload):
                self.catalog_io.return_value = payload
                response = await self.get(CATALOG_PATH)

                self.assertEqual(
                    response.status_code,
                    424,
                    response.text,
                )
                self.assertEqual(
                    response.json()["detail"]["code"],
                    "REGISTRY_ERROR",
                )

    async def test_registry_timeout_is_not_an_empty_success(self):
        """Сохранить категорию таймаута на обоих маршрутах."""

        for path in PATHS:
            with self.subTest(path=path):
                operation = self.operation_for(path)
                operation.side_effect = RegistryTimeoutException()

                response = await self.get(path)

                self.assertEqual(
                    response.status_code,
                    504,
                    response.text,
                )
                self.assertEqual(
                    response.json()["detail"]["code"],
                    "REGISTRY_ERROR",
                )

    async def test_blocked_access_does_not_call_registry(self):
        """Сохранить запрет доступа до обращения к Registry."""

        for path in PATHS:
            with self.subTest(path=path):
                self.app.state.auth_config.permissions[
                    PERMISSIONS[path]
                ] = AccessLevel.BLOCKED

                response = await self.get(path)

                self.assertEqual(
                    response.status_code,
                    403,
                    response.text,
                )
                self.assert_no_registry()

    def prepare_grouped_awards(self):
        self.award_rows[0]["object_item"] = self.catalog_rows[0]["id"]
        self.award_rows[1]["object_item"] = self.catalog_rows[0]["id"]
        self.award_rows[2]["object_item"] = self.catalog_rows[1]["id"]
        self.award_rows = self.award_rows[:3]

    async def test_catalog_counts_use_one_grouped_request(self):
        self.prepare_grouped_awards()
        response = await self.get(CATALOG_PATH, {
            "page": 1, "per_page": 3, "include_awarded_count": "true",
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([row["awarded_count"] for row in response.json()["data"]], [2, 1, 0])
        self.assertEqual(response.json()["info"]["total"], 5)
        self.assertEqual(self.catalog_io.await_count, 1)
        self.assertEqual(self.award_io.await_count, 1)
        params = self.award_io.await_args.kwargs["params"]
        self.assertEqual(params["project_id"], str(self.project_id))
        self.assertEqual(params["object_item"], ",".join(
            row["id"] for row in self.catalog_rows[:3]
        ))

    async def test_catalog_without_counts_preserves_old_contract(self):
        self.catalog_rows[0]["awarded_count"] = 999
        response = await self.get(CATALOG_PATH, {"per_page": 1})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("awarded_count", response.json()["data"][0])
        self.award_io.assert_not_awaited()

    async def test_catalog_counts_denied_without_history_permission(self):
        self.prepare_grouped_awards()
        self.app.state.auth_config.permissions["view_achievement_awards"] = AccessLevel.BLOCKED
        response = await self.get(CATALOG_PATH, {"include_awarded_count": "true"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(all("awarded_count" not in row for row in response.json()["data"]))
        self.award_io.assert_not_awaited()

    async def test_catalog_counts_check_granted_permission(self):
        self.prepare_grouped_awards()
        self.app.state.auth_config.permissions["view_achievement_awards"] = AccessLevel.GRANTED
        with patch.dict(PERMISSIONS, {HISTORY_PATH: "unrelated_permission"}):
            response = await self.get(CATALOG_PATH, {"include_awarded_count": "true"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(all("awarded_count" not in row for row in response.json()["data"]))
        self.award_io.assert_not_awaited()

    async def test_catalog_counts_registry_error_does_not_hide_catalog(self):
        self.award_io.side_effect = RegistryTimeoutException()
        response = await self.get(CATALOG_PATH, {"include_awarded_count": "true"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()["data"]), 5)
        self.assertTrue(all("awarded_count" not in row for row in response.json()["data"]))

    async def test_empty_catalog_skips_counts(self):
        response = await self.get(CATALOG_PATH, {
            "page": 10, "per_page": 1, "include_awarded_count": "true",
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"], [])
        self.award_io.assert_not_awaited()

    def test_openapi_has_target_pagination_contract(self):
        """Проверить параметры и отдельную схему info обоих списков."""

        schema = self.app.openapi()
        schemas = schema["components"]["schemas"]

        for path in PATHS:
            with self.subTest(path=path):
                operation = schema["paths"][path]["get"]
                parameters = {
                    item["name"]: item
                    for item in operation["parameters"]
                    if item["in"] == "query"
                }

                self.assertIn("page", parameters)
                self.assertIn("per_page", parameters)
                self.assertNotIn("limit", parameters)
                self.assertNotIn("offset", parameters)
                self.assertEqual(
                    parameters["page"]["schema"]["default"],
                    1,
                )
                self.assertEqual(
                    parameters["per_page"]["schema"]["default"],
                    50,
                )

                response_schema = operation["responses"]["200"][
                    "content"
                ]["application/json"]["schema"]
                model_name = response_schema["$ref"].rsplit("/", 1)[1]
                info_schema = schemas[model_name]["properties"]["info"]

                self.assertEqual(
                    info_schema["$ref"],
                    "#/components/schemas/PaginationResponseInfo",
                )

        properties = schemas["PaginationResponseInfo"]["properties"]
        self.assertEqual(
            set(properties),
            {"api_version", "count", "total", "page", "page_size"},
        )
        self.assertEqual(
            set(schemas["PaginationResponseInfo"]["required"]),
            {"count", "total", "page", "page_size"},
        )


if __name__ == "__main__":
    unittest.main()
