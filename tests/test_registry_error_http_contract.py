"""Проверки Registry → сервис → доменная ошибка → HTTP.

Используются:
- настоящий HTTP-роутер каталога;
- настоящий AchievementService;
- настоящий AchievementRegistryClient;
- настоящая interact_with_registry;
- настоящие карты исключений и обработчики ошибок.

Подменяются проверенный пользовательский контекст
и внешний HTTP-клиент приложения.

JWT-авторизация проверяется другими наборами.
Production-проверки безопасности не изменяются.
"""

import importlib
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import FastAPI

from app.config import settings
from app.exception_handlers import register_exception_handlers
from app.exceptions.achievement_exceptions import (
    AchievementAwardNotFound,
)
from app.exceptions.main_exceptions import NotFoundException
from app.exceptions.service_exceptions import (
    ACHIEVEMENT_AWARD_CODE_MAP,
    ACHIEVEMENT_AWARD_DEFAULT_EXCEPTION,
    ACHIEVEMENT_AWARD_EXCEPTION_MAP,
)
from app.libs.auth.schema import AuthConfig, DebugMode
from app.libs.exceptions import raise_from_code
from app.libs.nestorlog.context import clear_context
from app.libs.session_context import SessionContextMiddleware
from app.schemas.base.token_schemas import TokenInfo


router_module = importlib.import_module("app.routers.achievements")


class RegistryErrorHTTPContractTests(
    unittest.IsolatedAsyncioTestCase,
):
    """Проверить конечные HTTP-статусы и безопасность конверта."""

    def setUp(self):
        """Создать изолированное приложение и внешний клиент."""

        clear_context()
        self.addCleanup(clear_context)

        self.project_id = uuid4()
        self.achievement_id = uuid4()

        self.app = FastAPI()

        # Политика относится только к отдельному приложению теста.
        # Проверенный сервисный контекст задаётся ниже.
        self.app.state.auth_config = AuthConfig(
            debug_mode=DebugMode.DEV,
            permissions={},
            groups={},
        )
        self.app.add_middleware(SessionContextMiddleware)
        self.app.include_router(router_module.router)
        register_exception_handlers(self.app)

        self.http_client = SimpleNamespace(
            get=AsyncMock(),
            post=AsyncMock(),
            put=AsyncMock(),
            patch=AsyncMock(),
            delete=AsyncMock(),
        )
        self.app.requests_client = self.http_client

        context_patch = patch.object(
            router_module.achievement_service,
            "_token_context",
            return_value=TokenInfo(
                project_id=self.project_id,
            ),
        )
        context_patch.start()
        self.addCleanup(context_patch.stop)

        credentials_patch = patch.multiple(
            settings,
            REGISTRY_BASIC_AUTH_USER="",
            REGISTRY_BASIC_AUTH_PASSWORD="",
        )
        credentials_patch.start()
        self.addCleanup(credentials_patch.stop)

    async def send(self, method="GET", *, collection=False):
        """Вызвать настоящий роутер через ASGI без внешнего сервера."""

        if collection or method == "POST":
            path = "/achievements"
        else:
            path = f"/achievements/{self.achievement_id}"

        kwargs = {
            "headers": {
                "Project-ID": str(self.project_id),
            },
        }

        if method == "POST":
            kwargs["json"] = {
                "name": "Тест",
                "data": {"status": "active"},
            }

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(
                app=self.app,
                raise_app_exceptions=False,
            ),
            base_url="http://testserver",
        ) as client:
            return await client.request(
                method,
                path,
                **kwargs,
            )

    def assert_error(self, response, status_code, code):
        """Проверить HTTP, конверт и отсутствие внутреннего текста."""

        self.assertEqual(
            response.status_code,
            status_code,
            response.text,
        )

        body = response.json()

        self.assertEqual(set(body), {"detail"})
        self.assertEqual(
            set(body["detail"]),
            {"code", "message"},
        )
        self.assertEqual(body["detail"]["code"], code)
        self.assertTrue(body["detail"]["message"])
        self.assertNotIn("private-marker", response.text)

    async def test_registry_401_403_500_are_424(self):
        """Отказы Registry не становятся пользовательским 401 или 404."""

        for upstream_status in (401, 403, 500):
            with self.subTest(status=upstream_status):
                self.http_client.get.return_value = httpx.Response(
                    upstream_status,
                    text="<html>private-marker</html>",
                )

                response = await self.send()

                self.assert_error(response, 424, "REGISTRY_ERROR")

    async def test_registry_503_and_504_survive_domain_mapping(self):
        """Доменная карта сохраняет недоступность и таймаут."""

        for upstream_status in (503, 504):
            with self.subTest(status=upstream_status):
                self.http_client.get.return_value = httpx.Response(
                    upstream_status,
                    text="private-marker",
                )

                response = await self.send()

                self.assert_error(
                    response,
                    upstream_status,
                    "REGISTRY_ERROR",
                )

    async def test_transport_categories_survive_to_http(self):
        """Сетевые исключения сохраняют категорию до HTTP-ответа."""

        upstream_request = httpx.Request(
            "GET",
            "https://registry.test/api/achievement/",
        )

        cases = (
            (
                httpx.ReadTimeout(
                    "private-marker",
                    request=upstream_request,
                ),
                504,
            ),
            (
                httpx.ConnectError(
                    "private-marker",
                    request=upstream_request,
                ),
                503,
            ),
        )

        for source, expected_status in cases:
            with self.subTest(source=type(source).__name__):
                self.http_client.get.reset_mock()
                self.http_client.get.side_effect = source

                response = await self.send()

                self.assert_error(
                    response,
                    expected_status,
                    "REGISTRY_ERROR",
                )
                self.http_client.get.assert_awaited_once()

        self.http_client.get.side_effect = None

    async def test_single_404_is_domain_not_found(self):
        """Одиночный 404 получает код отсутствующего шаблона."""

        self.http_client.get.return_value = httpx.Response(
            404,
            text="<html>private-marker</html>",
        )

        response = await self.send()

        self.assert_error(
            response,
            404,
            "ACHIEVEMENT_NOT_FOUND",
        )

    async def test_list_404_is_not_successful_empty_list(self):
        """404 списка не превращается в успешный data=[]."""

        self.http_client.get.return_value = httpx.Response(
            404,
            text="private-marker",
        )

        response = await self.send(collection=True)

        self.assert_error(response, 424, "REGISTRY_ERROR")

    async def test_null_and_invalid_success_body_are_424(self):
        """Успешный HTTP не отменяет проверку контракта ответа."""

        for upstream_response in (
            httpx.Response(200, content=b"null"),
            httpx.Response(200, text="private-marker"),
            httpx.Response(200, json={"unexpected": "body"}),
        ):
            with self.subTest(body=upstream_response.content):
                self.http_client.get.return_value = upstream_response

                response = await self.send()

                self.assert_error(response, 424, "REGISTRY_ERROR")

    async def test_500_null_is_not_404(self):
        """500 с JSON null не маскируется под отсутствие."""

        self.http_client.get.return_value = httpx.Response(
            500,
            content=b"null",
        )

        response = await self.send()

        self.assert_error(response, 424, "REGISTRY_ERROR")

    async def test_409_write_reaches_http_as_conflict(self):
        """Стандартный конфликт не становится 400 или 500."""

        self.http_client.post.return_value = httpx.Response(
            409,
            text="private-marker",
        )

        response = await self.send("POST")

        self.assert_error(response, 409, "ENTITY_EXISTS")

    async def test_400_exists_text_is_not_inferred_conflict(self):
        """Нестандартная текстовая эвристика не возвращается."""

        self.http_client.post.return_value = httpx.Response(
            400,
            json={"message": "private-marker exists"},
        )

        response = await self.send("POST")

        self.assert_error(response, 424, "REGISTRY_ERROR")

    async def test_programming_failure_is_safe_500(self):
        """Программная ошибка остаётся внутренней ошибкой backend."""

        self.http_client.get.side_effect = RuntimeError(
            "private-marker",
        )

        response = await self.send()

        self.assert_error(
            response,
            500,
            "INTERNAL_SERVER_ERROR",
        )

    async def test_empty_registry_collection_remains_success(self):
        """Корректная пустая коллекция сохраняет успешный конверт."""

        self.http_client.get.return_value = httpx.Response(
            200,
            json={
                "count": 0,
                "next": None,
                "previous": None,
                "results": [],
            },
        )

        response = await self.send(collection=True)

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()

        self.assertEqual(body["detail"]["code"], "OK")
        self.assertEqual(body["data"], [])
        self.assertEqual(body["info"]["count"], 0)
        self.assertEqual(body["info"]["total"], 0)


class AwardNotFoundMappingTests(unittest.TestCase):
    """Проверить различие отсутствия выдачи и отсутствия шаблона.

    Сам сценарий отмены выдачи не изменяется.
    Проверяется только преобразование существующего кода ошибки.
    """

    def test_award_not_found_keeps_its_own_domain_code(self):
        """Код отсутствующей выдачи не заменяется кодом шаблона."""

        source = NotFoundException(
            code="ACHIEVEMENT_AWARD_NOT_FOUND",
            message="Факт выдачи ачивки не найден",
        )

        with self.assertRaises(AchievementAwardNotFound) as caught:
            raise_from_code(
                source,
                ACHIEVEMENT_AWARD_CODE_MAP,
                ACHIEVEMENT_AWARD_DEFAULT_EXCEPTION,
                ACHIEVEMENT_AWARD_EXCEPTION_MAP,
            )

        self.assertEqual(caught.exception.status_code, 404)
        self.assertEqual(
            caught.exception.code,
            "ACHIEVEMENT_AWARD_NOT_FOUND",
        )
        self.assertIs(caught.exception.__cause__, source)


if __name__ == "__main__":
    unittest.main()
