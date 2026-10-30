"""Проверки глобальных обработчиков ошибок FastAPI."""

import unittest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError

import httpx

from app.exception_handlers import register_exception_handlers
from app.exceptions.achievement_exceptions import (
    AchievementNotFound,
    AchievementRegistryFormatError,
)
from app.exceptions.main_exceptions import (
    FailedValidationException,
    ForbiddenException,
)


class ErrorhandlerTests(unittest.IsolatedAsyncioTestCase):
    """Проверки единого формата HTTP-ошибок."""

    def setUp(self):
        self.app = FastAPI()
        register_exception_handlers(self.app)

        @self.app.get("/not-found")
        async def not_found(request: Request):
            raise AchievementNotFound()

        @self.app.get("/inactive")
        async def inactive(request: Request):
            raise FailedValidationException(
                code="ACHIEVEMENT_NOT_ACTIVE",
                message="Выдавать можно только активные ачивки",
            )

        @self.app.get("/forbidden")
        async def forbidden(request: Request):
            raise ForbiddenException(
                code="AWARD_PERMISSION_ERROR",
                message="Выдача ачивок не настроена",
            )

        @self.app.get("/registry-error")
        async def registry_error(request: Request):
            raise AchievementRegistryFormatError()

        @self.app.get("/unexpected")
        async def unexpected(request: Request):
            raise RuntimeError("secret internal details")

        @self.app.get("/validation")
        async def validation(request: Request):
            raise RequestValidationError([])

    async def send(self, path: str) -> httpx.Response:
        transport = httpx.ASGITransport(
            app=self.app,
            raise_app_exceptions=False,
        )

        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as client:
            return await client.get(path)

    async def test_domain_not_found_uses_404_and_domain_code(self):
        response = await self.send("/not-found")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json()["detail"]["code"],
            "ACHIEVEMENT_NOT_FOUND",
        )

    async def test_inactive_achievement_uses_422(self):
        response = await self.send("/inactive")

        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["detail"]["code"],
            "ACHIEVEMENT_NOT_ACTIVE",
        )
        self.assertEqual(
            response.json()["detail"]["message"],
            "Выдавать можно только активные ачивки",
        )

    async def test_permission_error_uses_403(self):
        response = await self.send("/forbidden")

        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            response.json()["detail"]["code"],
            "AWARD_PERMISSION_ERROR",
        )

    async def test_registry_error_uses_424(self):
        response = await self.send("/registry-error")

        self.assertEqual(response.status_code, 424)
        self.assertEqual(
            response.json()["detail"]["code"],
            "REGISTRY_ERROR",
        )

    async def test_unexpected_error_is_safe(self):
        response = await self.send("/unexpected")

        self.assertEqual(response.status_code, 500)

        payload = response.json()
        self.assertEqual(
            payload["detail"]["code"],
            "INTERNAL_SERVER_ERROR",
        )
        self.assertEqual(
            payload["detail"]["message"],
            "Внутренняя ошибка компонентов сервера",
        )
        self.assertNotIn("secret internal details", response.text)

    async def test_validation_error_uses_400(self):
        response = await self.send("/validation")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["detail"]["code"],
            "BAD_REQUEST",
        )


if __name__ == "__main__":
    unittest.main()
