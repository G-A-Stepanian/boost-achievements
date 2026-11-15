"""Проверки истории выдач и формата данных Registry.

HTTP-проверки используют настоящие:
- роутер;
- прикладной сервис;
- постраничный Registry-клиент;
- JWT с временной RSA-подписью.

Подменяется только сетевое взаимодействие с Registry.
Production-приложение и его lifespan не запускаются.
"""

import asyncio
import importlib
import time
import unittest
from datetime import datetime, timezone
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
    IncorrectFormatInRegistryException,
)
from app.libs.auth.schema import AccessLevel, AuthConfig, DebugMode
from app.libs.nestorlog.context import clear_context
from app.libs.session_context import SessionContextMiddleware
from app.schemas.achievement_award import RegistryAwardResult
from app.services.registry.award_client import AwardRegistryClient


router_module = importlib.import_module(
    "app.routers.achievement_awards",
)
award_service_module = importlib.import_module(
    "app.services.achievements.award_service",
)

HISTORY_PERMISSION = "view_achievement_awards"


class AwardHistoryTests(unittest.TestCase):
    """Проверить историю через реальную внутреннюю цепочку backend."""

    @classmethod
    def setUpClass(cls):
        """Создать временную RSA-пару только в памяти."""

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
        """Подготовить независимое приложение и проект."""

        clear_context()
        self.addCleanup(clear_context)

        self.project_id = uuid4()
        self.user_id = uuid4()
        self.achievement_id = uuid4()

        self.app = FastAPI()
        self.app.add_middleware(SessionContextMiddleware)
        self.app.include_router(router_module.router)
        register_exception_handlers(self.app)
        self.app.state.auth_config = AuthConfig(
            debug_mode=DebugMode.PROD,
            permissions={},
            groups={},
        )

    def make_token(self):
        """Подписать JWT с правом чтения истории текущего проекта."""

        return jwt.encode(
            {
                "sub": {
                    "project_id": str(self.project_id),
                    "user_id": str(self.user_id),
                    "permissions": {
                        settings.SERVICE_NAME: [HISTORY_PERMISSION],
                    },
                },
                "exp": int(time.time()) + 300,
            },
            self.private_key,
            algorithm="RS256",
        )

    def request(self, *, enabled=True, granted=True, rows=None):
        """Вызвать историю с подменой только сетевой границы.

        rows содержит записи Registry в порядке, возвращаемом
        внешним сервисом. Их проверяет настоящий клиент.

        Подмена старого list служит защитой от возврата
        к непостраничному HTTP-пути.
        """

        records = [] if rows is None else rows
        payload = {
            "count": len(records),
            "results": [
                record.model_dump(mode="json")
                for record in records
            ],
        }
        config = AuthConfig(
            debug_mode=DebugMode.PROD,
            permissions=(
                {HISTORY_PERMISSION: AccessLevel.GRANTED}
                if granted
                else {}
            ),
            groups={},
        )
        token = self.make_token()

        async def run():
            """Выполнить запрос и восстановить временные подмены."""

            with (
                patch.multiple(
                    settings,
                    AUTH_ENABLED=enabled,
                    JWT_ALGORITHM="RS256",
                    ACCESS_TOKEN_PUBLIC_KEY=self.public_key,
                ),
                patch(
                    "app.services.registry.award_client."
                    "interact_with_registry",
                    new_callable=AsyncMock,
                    return_value=payload,
                ) as registry,
                patch.object(
                    award_service_module.award_registry_client,
                    "list",
                    new_callable=AsyncMock,
                    side_effect=AssertionError(
                        "История не должна вызывать старый list",
                    ),
                ) as legacy,
                patch.object(
                    self.app.state,
                    "auth_config",
                    config,
                ),
            ):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=self.app),
                    base_url="http://testserver",
                ) as client:
                    response = await client.get(
                        "/achievement-awards",
                        headers={
                            "Project-ID": str(self.project_id),
                            "Authorization": f"Bearer {token}",
                            "X-Session-ID": str(uuid4()),
                        },
                        params={
                            "achievement_id": str(
                                self.achievement_id,
                            ),
                        },
                    )

                legacy.assert_not_awaited()
                return response, registry

        return asyncio.run(run())

    def assert_registry_parameters(self, registry):
        """Проверить проект, фильтр, порядок и страницу Registry."""

        registry.assert_awaited_once()
        arguments = registry.await_args.kwargs

        self.assertEqual(arguments["registry_name"], "results")
        self.assertEqual(
            arguments["params"],
            {
                "project_id": str(self.project_id),
                "object_type": "boost_achievement_award",
                "object_item": str(self.achievement_id),
                "ordering": "-created_date,-id",
                "limit": 50,
                "offset": 0,
            },
        )
        self.assertIs(arguments["request"].app, self.app)

    def test_empty_history(self):
        """Вернуть пустую страницу с метаданными и фильтрами."""

        response, registry = self.request()

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json(),
            {
                "detail": {
                    "code": "OK",
                    "message": "История выдач ачивок получена",
                },
                "data": [],
                "info": {
                    "api_version": settings.VERSION,
                    "count": 0,
                    "total": 0,
                    "page": 1,
                    "page_size": 50,
                },
            },
        )
        self.assert_registry_parameters(registry)

    def test_history_denied_without_auth(self):
        """Запретить историю при отключённой сервисной авторизации."""

        response, registry = self.request(enabled=False)

        self.assertEqual(response.status_code, 403, response.text)
        registry.assert_not_awaited()

    def test_history_denied_without_granted_rule(self):
        """Не заменять отсутствующее правило одним правом внутри JWT."""

        response, registry = self.request(granted=False)

        self.assertEqual(response.status_code, 403, response.text)
        registry.assert_not_awaited()

    def test_newest_issuance_first(self):
        """Сохранить порядок Registry и отклонить обратный порядок."""

        base = {
            "project_id": self.project_id,
            "object_type": "boost_achievement_award",
            "object_item": self.achievement_id,
            "object_code": "award",
            "data": {
                "employee_id": str(uuid4()),
                "granted_by": str(self.user_id),
            },
        }
        old = RegistryAwardResult(
            id=uuid4(),
            created_date=datetime(
                2026,
                1,
                1,
                tzinfo=timezone.utc,
            ),
            **base,
        )
        new = RegistryAwardResult(
            id=uuid4(),
            created_date=datetime(
                2026,
                2,
                1,
                tzinfo=timezone.utc,
            ),
            **base,
        )

        with self.subTest(order="correct"):
            response, registry = self.request(rows=[new, old])

            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()

            self.assertEqual(
                set(body),
                {"detail", "data", "info"},
            )
            self.assertEqual(body["detail"]["code"], "OK")
            self.assertEqual(
                [item["id"] for item in body["data"]],
                [str(new.id), str(old.id)],
            )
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
            self.assert_registry_parameters(registry)

        with self.subTest(order="incorrect"):
            response, registry = self.request(rows=[old, new])

            self.assertEqual(response.status_code, 424, response.text)
            self.assertEqual(
                set(response.json()),
                {"detail"},
            )
            self.assertEqual(
                response.json()["detail"]["code"],
                "REGISTRY_ERROR",
            )
            self.assert_registry_parameters(registry)


class AwardRegistryListTests(unittest.TestCase):
    """Сохранить проверки внутреннего непостраничного метода клиента."""

    def setUp(self):
        """Подготовить клиент с адресом-заглушкой."""

        self.project_id = uuid4()
        self.client = AwardRegistryClient(
            "https://registry.test/api",
        )

    def run_list(self, payload):
        """Передать клиенту ответ без внешнего соединения."""

        async def run():
            """Выполнить настоящий разбор результата."""

            with patch(
                "app.services.registry.award_client."
                "interact_with_registry",
                new_callable=AsyncMock,
                return_value=payload,
            ):
                return await self.client.list(
                    object(),
                    project_id=self.project_id,
                )

        return asyncio.run(run())

    def test_empty_array_from_real_registry_format(self):
        """Принять пустой массив во внутреннем непостраничном режиме."""

        self.assertEqual(self.run_list([]), [])

    def test_foreign_project_rejected(self):
        """Не принимать запись другого проекта."""

        row = {
            "id": str(uuid4()),
            "project_id": str(uuid4()),
            "object_type": "boost_achievement_award",
            "object_item": str(uuid4()),
            "object_code": "award",
            "created_date": datetime.now(timezone.utc).isoformat(),
            "data": {
                "employee_id": str(uuid4()),
                "granted_by": str(uuid4()),
            },
        }

        with self.assertRaises(IncorrectFormatInRegistryException):
            self.run_list([row])

    def test_invalid_response_rejected(self):
        """Отклонить строку вместо массива results."""

        with self.assertRaises(IncorrectFormatInRegistryException):
            self.run_list({"results": "invalid"})


if __name__ == "__main__":
    unittest.main()
