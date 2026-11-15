"""HTTP-контракты истории и создания выдач ачивок.

Проверяется настоящий роутер с подменёнными сервисными методами.
Для GET подменяется list_page, а не прежний list.

Конфигурация DEV относится только к тестовому приложению.
Настоящие проверки авторизации выполняются отдельно.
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
    AchievementAwardPage,
)


router_module = importlib.import_module(
    "app.routers.achievement_awards",
)


class AchievementAwardResponseContractTests(
    unittest.IsolatedAsyncioTestCase,
):
    """Проверить внешний конверт без запуска бизнес-интеграций."""

    def setUp(self):
        """Создать приложение и изолировать все методы его сервиса."""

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

        self.page_mock = AsyncMock(
            return_value=AchievementAwardPage(
                count=2,
                total=2,
                results=[self.award, self.older_award],
            ),
        )
        self.create_mock = AsyncMock(return_value=self.award)
        self.legacy_mock = AsyncMock(
            side_effect=AssertionError(
                "HTTP-роутер не должен вызывать старый list",
            ),
        )

        for name, operation in (
            ("list_page", self.page_mock),
            ("create", self.create_mock),
            ("list", self.legacy_mock),
        ):
            operation_patch = patch.object(
                router_module.achievement_award_service,
                name,
                new=operation,
            )
            operation_patch.start()
            self.addCleanup(operation_patch.stop)

        self.app = FastAPI()
        self.app.state.auth_config = AuthConfig(
            debug_mode=DebugMode.DEV,
            permissions={},
            groups={},
        )
        self.app.add_middleware(SessionContextMiddleware)
        self.app.include_router(router_module.router)
        register_exception_handlers(self.app)

    async def send(self, method, *, params=None, payload=None):
        """Вызвать приложение без внешнего сервера."""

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
        """Проверить общий успешный конверт."""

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
        self.assertEqual(
            body["info"]["api_version"],
            settings.VERSION,
        )
        self.legacy_mock.assert_not_awaited()

        return body

    def assert_no_service(self):
        """Проверить отклонение запроса до сервисных методов."""

        self.page_mock.assert_not_awaited()
        self.create_mock.assert_not_awaited()
        self.legacy_mock.assert_not_awaited()

    async def test_history_returns_items_and_preserves_order(self):
        """Не менять порядок и предметные поля результата сервиса."""

        response = await self.send("GET")
        body = self.assert_envelope(response, 200)

        self.assertEqual(
            body["info"],
            {
                "api_version": settings.VERSION,
                "count": 2,
                "total": 2,
                "page": 1,
                "page_size": 50,
            },
        )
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

        self.page_mock.assert_awaited_once()
        self.assertEqual(
            self.page_mock.await_args.kwargs,
            {
                "limit": 50,
                "offset": 0,
                "achievement_id": None,
                "employee_id": None,
            },
        )
        self.create_mock.assert_not_awaited()

    async def test_history_preserves_achievement_filter(self):
        """Передать фильтры и преобразованную страницу в сервис."""

        self.page_mock.return_value = AchievementAwardPage(
            count=1,
            total=2,
            results=[self.older_award],
        )

        response = await self.send(
            "GET",
            params={
                "page": 2,
                "per_page": 1,
                "achievement_id": str(self.achievement_id),
                "employee_id": str(self.employee_id),
            },
        )
        body = self.assert_envelope(response, 200)

        self.assertEqual(body["info"]["page"], 2)
        self.assertEqual(body["info"]["page_size"], 1)
        self.page_mock.assert_awaited_once()
        self.assertEqual(
            self.page_mock.await_args.kwargs,
            {
                "limit": 1,
                "offset": 1,
                "achievement_id": self.achievement_id,
                "employee_id": self.employee_id,
            },
        )
        self.create_mock.assert_not_awaited()

    async def test_empty_service_result_remains_empty_list(self):
        """Сохранить пустой результат и все метаданные страницы."""

        self.page_mock.return_value = AchievementAwardPage(
            count=0,
            total=0,
            results=[],
        )

        response = await self.send("GET")
        body = self.assert_envelope(response, 200)

        self.assertEqual(body["data"], [])
        self.assertEqual(
            body["info"],
            {
                "api_version": settings.VERSION,
                "count": 0,
                "total": 0,
                "page": 1,
                "page_size": 50,
            },
        )
        self.page_mock.assert_awaited_once()
        self.create_mock.assert_not_awaited()

    async def test_create_returns_201_and_preserves_verified_identity(self):
        """Не менять администратора и получателя ответа создания."""

        payload = {
            "achievement_id": str(self.achievement_id),
            "employee_id": str(self.employee_id),
            "reason": self.reason,
        }

        response = await self.send("POST", payload=payload)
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
        self.page_mock.assert_not_awaited()

        sent = self.create_mock.await_args.args[1]
        self.assertIsInstance(sent, AchievementAwardCreate)
        self.assertEqual(sent.model_dump(mode="json"), payload)
        self.assertNotIn("granted_by", sent.model_dump())
        self.assertNotIn("project_id", sent.model_dump())

    async def test_invalid_history_filter_does_not_call_service(self):
        """Отклонить неверный UUID до чтения истории."""

        response = await self.send(
            "GET",
            params={"achievement_id": "not-a-uuid"},
        )

        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(set(response.json()), {"detail"})
        self.assert_no_service()

    async def test_invalid_create_payload_does_not_call_service(self):
        """Отклонить неверный UUID получателя до создания."""

        response = await self.send(
            "POST",
            payload={
                "achievement_id": str(self.achievement_id),
                "employee_id": "not-a-uuid",
                "reason": self.reason,
            },
        )

        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(set(response.json()), {"detail"})
        self.assert_no_service()

    def test_openapi_documents_typed_response_arrays(self):
        """Описать предметные массивы и разные info для GET и POST."""

        document = self.app.openapi()
        path = document["paths"]["/achievement-awards"]
        cases = (
            ("get", "200", "AchievementAwardsResponse", False),
            ("post", "201", "AchievementAwardResponse", True),
        )

        for method, response_status, model_name, single in cases:
            with self.subTest(method=method):
                response_schema = path[method]["responses"][
                    response_status
                ]["content"]["application/json"]["schema"]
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
                else:
                    self.assertEqual(
                        model_schema["properties"]["info"]["$ref"],
                        "#/components/schemas/PaginationResponseInfo",
                    )


if __name__ == "__main__":
    unittest.main()
