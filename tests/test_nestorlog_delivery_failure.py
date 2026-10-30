"""Проверки устойчивости HTTP-операций к отказу отправки логов.

Желаемое поведение:
- успешная операция сохраняет успешный HTTP-ответ;
- доменная ошибка сохраняет статус и прикладной код;
- ошибка отправки не оставляет активную сессию в текущем контексте.

Тесты используют синхронную отправку пакетов: async_send=False.
"""

import importlib
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request

from app.exception_handlers import register_exception_handlers
from app.exceptions.achievement_exceptions import AchievementNotFound
from app.libs.nestorlog import nlog
from app.libs.nestorlog.config import config
from app.libs.nestorlog.context import (
    clear_context,
    get_current_session,
)
from app.libs.nestorlog.logger import Logger
from app.libs.session_context import SessionContextMiddleware


logger_module = importlib.import_module("app.libs.nestorlog.logger")


class FailingLogHandler:
    """Имитирует недоступного получателя пакетов логов."""

    def __init__(self):
        self.attempts = 0

    async def send(self, package):
        self.attempts += 1
        raise RuntimeError("log-delivery-unavailable")


class NestorLogDeliveryFailureTests(
    unittest.IsolatedAsyncioTestCase,
):
    """Отказ журналирования не должен подменять бизнес-результат."""

    def setUp(self):
        clear_context()
        self.addCleanup(clear_context)

        config_patch = patch.multiple(
            config,
            enabled=True,
            levels_str="DEBUG,INFO,ERROR",
            async_send=False,
        )
        config_patch.start()
        self.addCleanup(config_patch.stop)

        self.handler = FailingLogHandler()

        with patch.object(
            logger_module,
            "get_handler",
            return_value=self.handler,
        ):
            self.logger = Logger(
                service_name="boost-log-delivery-test",
            )

        logger_patch = patch.object(
            logger_module,
            "_logger",
            self.logger,
        )
        logger_patch.start()
        self.addCleanup(logger_patch.stop)

        self.app = FastAPI()
        self.app.add_middleware(SessionContextMiddleware)
        register_exception_handlers(self.app)

        @self.app.get("/success")
        @nlog(level="INFO")
        async def successful_operation(request: Request):
            return {"result": "ok"}

        @self.app.get("/not-found")
        @nlog(level="INFO")
        async def missing_achievement(request: Request):
            raise AchievementNotFound()

    async def send(self, path):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(
                app=self.app,
                raise_app_exceptions=False,
            ),
            base_url="http://test",
        ) as client:
            return await client.get(
                path,
                headers={"X-Session-ID": str(uuid4())},
            )

    async def test_delivery_failure_preserves_successful_response(self):
        response = await self.send("/success")

        self.assertEqual(self.handler.attempts, 1)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"result": "ok"})
        self.assertNotIn(
            "log-delivery-unavailable",
            response.text,
        )

    async def test_delivery_failure_preserves_domain_error(self):
        response = await self.send("/not-found")

        self.assertEqual(self.handler.attempts, 1)
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(
            response.json()["detail"]["code"],
            "ACHIEVEMENT_NOT_FOUND",
        )
        self.assertNotIn(
            "log-delivery-unavailable",
            response.text,
        )

    async def test_delivery_failure_clears_current_context(self):
        """Проверяет очистку в той же задаче, где создана сессия."""

        self.logger.start_session(session_id=uuid4())
        self.logger.log_output(
            {"result": "ok"},
            level="INFO",
            name="test_result",
        )

        delivery_error = None

        try:
            await self.logger.send_package()
        except Exception as exc:
            delivery_error = exc

        # Проверяем обе гарантии даже при исключении отправки.
        remaining_session = get_current_session()

        self.assertEqual(self.handler.attempts, 1)
        self.assertIsNone(
            remaining_session,
            "После отказа отправки осталась активная сессия",
        )
        self.assertIsNone(
            delivery_error,
            "Ошибка отправки пакета вышла за границу логгера",
        )


if __name__ == "__main__":
    unittest.main()
