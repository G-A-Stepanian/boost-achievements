"""HTTP-контракты истории и создания выдач ачивок.

Тесты используют настоящий роутер и подменяют прикладные методы.
Они не обращаются к Registry или сервису организаций.

Тестовое приложение получает собственную конфигурацию доступа:
DEV с открытыми методами. Глобальные настройки авторизации
не изменяются.

Проверки настоящей авторизации, получателя и администратора
сохраняются в отдельных наборах тестов.
"""

import importlib
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import FastAPI

from app.config import settings
from app.exception_handlers import register_exception_handlers
from app.libs.auth.schema import AuthConfig, DebugMode
from app.libs.nestorlog.context import clear_context
from app.libs.session_context import SessionContextMiddleware
from app.schemas.achievement_award import (
    AchievementAward,
    AchievementAwardCreate,
    AchievementAwardList,
)


router_module = importlib.import_module(
    "app.routers.achievement_awards",
)


class AchievementAwardResponseContractTests(
    unittest.IsolatedAsyncioTestCase,
):
    """Проверяет конверты без изменения бизнес-операций."""

    def setUp(self):
        clear_context()
        self.addCleanup(clear_context)

        self.project_id = uuid4()
        self.achievement_id = uuid4()
        self.employee_id = uuid4()
        self.admin_id = uuid4()
        self.reason = "За выполнение первого задания"

        now = datetime.now(timezone.utc)

        self.award = AchievementAward(
            id=uuid4(),
            achievement_id=self.achievement_id,
            employee_id=self.employee_id,
            granted_by=self.admin_id,
            granted_at=now,
            reason=self.reason,
            status="active",
        )
        self.older_award = self.award.model_copy(
            update={
                "id": uuid4(),
                "granted_at": now - timedelta(days=1),
            },
        )

        self.list_mock = AsyncMock(
            return_value=AchievementAwardList(
                count=2,
                results=[self.award, self.older_award],
            ),
        )
        self.create_mock = AsyncMock(
            return_value=self.award,
        )

        # create — служебный аргумент patch.multiple.
        # Методы подменяются по отдельности через patch.object.
        list_patch = patch.object(
            router_module.achievement_award_service,
            "list",
            new=self.list_mock,
        )
        list_patch.start()
        self.addCleanup(list_patch.stop)

        create_patch = patch.object(
            router_module.achievement_award_service,
            "create",
            new=self.create_mock,
        )
        create_patch.start()
        self.addCleanup(create_patch.stop)

        self.assertIs(
            router_module.achievement_award_service.list,
            self.list_mock,
        )
        self.assertIs(
            router_module.achievement_award_service.create,
            self.create_mock,
        )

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

    async def send(self, method, *, params=None, payload=None):
        """Выполняет запрос без внешнего сервера и интеграций."""

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(
                app=self.app,
                raise_app_exceptions=True,
            ),
            base_url="http://test",
        ) as client:
            return await client.request(
                method,
                "/achievement-awards",
                params=params,
                json=payload,
                headers={
                    "X-Session-ID": str(uuid4()),
                    "Project-ID": str(self.project_id),
                },
            )

    def assert_envelope(self, response, expected_status):
        """Проверяет общую форму успешного ответа."""

        self.assertEqual(
            response.status_code,
            expected_status,
            response.text,
        )

        body = response.json()

        self.assertEqual(
            set(body),
            {"detail", "data", "info"},
        )
        self.assertEqual(body["detail"]["code"], "OK")
        self.assertTrue(body["detail"]["message"])
        self.assertIsInstance(body["data"], list)
        self.assertEqual(
            body["info"]["api_version"],
            settings.VERSION,
        )

        return body

    async def test_history_returns_items_and_preserves_order(self):
        """Роут не меняет порядок, полученный от сервиса."""

        response = await self.send("GET")
        body = self.assert_envelope(response, 200)

        self.assertEqual(len(body["data"]), 2)
        self.assertEqual(body["info"]["count"], 2)
        self.assertNotIn("results", body)
        self.assertNotIn("count", body)

        actual = [
            AchievementAward.model_validate(item)
            for item in body["data"]
        ]

        self.assertEqual(
            [item.model_dump(mode="json") for item in actual],
            [
                self.award.model_dump(mode="json"),
                self.older_award.model_dump(mode="json"),
            ],
        )

        self.list_mock.assert_awaited_once()
        self.assertEqual(
            self.list_mock.await_args.kwargs,
            {"achievement_id": None, "employee_id": None},
        )
        self.create_mock.assert_not_awaited()

    async def test_history_preserves_achievement_filter(self):
        response = await self.send(
            "GET",
            params={
                "achievement_id": str(self.achievement_id),
            },
        )

        self.assert_envelope(response, 200)
        self.list_mock.assert_awaited_once()
        self.assertEqual(
            self.list_mock.await_args.kwargs,
            {
                "achievement_id": self.achievement_id,
                "employee_id": None,
            },

        )
        self.create_mock.assert_not_awaited()

    async def test_empty_service_result_remains_empty_list(self):
        """Пустой результат сервиса остаётся пустым списком.

        Проверяется только преобразование результата сервиса.
        Тест не задаёт бизнес-правило обработки пустой истории
        внутри самого прикладного сервиса.
        """

        self.list_mock.return_value = AchievementAwardList(
            count=0,
            results=[],
        )

        response = await self.send("GET")
        body = self.assert_envelope(response, 200)

        self.assertEqual(body["data"], [])
        self.assertEqual(body["info"]["count"], 0)
        self.list_mock.assert_awaited_once()

    async def test_create_returns_201_and_preserves_verified_identity(self):
        """Результат сервиса передаётся без замены администратора."""

        payload = {
            "achievement_id": str(self.achievement_id),
            "employee_id": str(self.employee_id),
            "reason": self.reason,
        }

        response = await self.send(
            "POST",
            payload=payload,
        )
        body = self.assert_envelope(response, 201)

        self.assertEqual(len(body["data"]), 1)

        actual = AchievementAward.model_validate(body["data"][0])

        self.assertEqual(
            actual.model_dump(mode="json"),
            self.award.model_dump(mode="json"),
        )
        self.assertEqual(actual.granted_by, self.admin_id)
        self.assertEqual(actual.employee_id, self.employee_id)

        self.create_mock.assert_awaited_once()
        self.list_mock.assert_not_awaited()

        sent = self.create_mock.await_args.args[1]

        self.assertIsInstance(sent, AchievementAwardCreate)
        self.assertEqual(
            sent.model_dump(mode="json"),
            payload,
        )
        self.assertNotIn(
            "granted_by",
            sent.model_dump(),
        )
        self.assertNotIn(
            "project_id",
            sent.model_dump(),
        )

    async def test_invalid_history_filter_does_not_call_service(self):
        response = await self.send(
            "GET",
            params={"achievement_id": "not-a-uuid"},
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
        self.create_mock.assert_not_awaited()

    async def test_invalid_create_payload_does_not_call_service(self):
        response = await self.send(
            "POST",
            payload={
                "achievement_id": str(self.achievement_id),
                "employee_id": "not-a-uuid",
                "reason": self.reason,
            },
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
        self.create_mock.assert_not_awaited()

    def test_openapi_documents_typed_response_arrays(self):
        """Оба метода описывают массив предметных фактов выдачи."""

        document = self.app.openapi()
        path = document["paths"]["/achievement-awards"]

        cases = (
            ("get", "200", "AchievementAwardsResponse", False),
            ("post", "201", "AchievementAwardResponse", True),
        )

        for method, response_status, model_name, single in cases:
            with self.subTest(method=method):
                response_schema = (
                    path[method]["responses"][response_status]
                    ["content"]["application/json"]["schema"]
                )

                self.assertEqual(
                    response_schema["$ref"],
                    f"#/components/schemas/{model_name}",
                )

                model_schema = document["components"]["schemas"][
                    model_name
                ]
                data_schema = model_schema["properties"]["data"]

                self.assertIn("data", model_schema["required"])
                self.assertIn("detail", model_schema["properties"])
                self.assertIn("info", model_schema["properties"])
                self.assertEqual(data_schema["type"], "array")
                self.assertEqual(
                    data_schema["items"]["$ref"],
                    "#/components/schemas/AchievementAward",
                )

                if single:
                    self.assertEqual(data_schema["minItems"], 1)
                    self.assertEqual(data_schema["maxItems"], 1)


if __name__ == "__main__":
    unittest.main()
