"""Проверки фоновой доставки пакетов NestorLog."""

import asyncio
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


class FailingAsyncLogHandler:
    """Сохраняет наблюдения и имитирует отказ доставки."""

    def __init__(self, expected_attempts=1):
        self.expected_attempts = expected_attempts
        self.packages = []
        self.context_sessions = []
        self.completed = asyncio.Event()

    async def send(self, package):
        self.packages.append(package)
        self.context_sessions.append(get_current_session())

        try:
            raise RuntimeError("async-log-delivery-unavailable")
        finally:
            if len(self.packages) >= self.expected_attempts:
                self.completed.set()


class NestorLogAsyncDeliveryTests(
    unittest.IsolatedAsyncioTestCase,
):
    """Проверяет изоляцию бизнес-операций от фоновой доставки."""

    def setUp(self):
        clear_context()
        self.addCleanup(clear_context)

        config_patch = patch.multiple(
            config,
            enabled=True,
            levels_str="DEBUG,INFO,ERROR",
            async_send=True,
        )
        config_patch.start()
        self.addCleanup(config_patch.stop)

        self.handler = FailingAsyncLogHandler()

        with patch.object(
            logger_module,
            "get_handler",
            return_value=self.handler,
        ):
            self.logger = Logger(
                service_name="boost-async-log-delivery-test",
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

    async def wait_for_delivery(self):
        await asyncio.wait_for(
            self.handler.completed.wait(),
            timeout=2.0,
        )

    async def send(self, path, session_id=None):
        session_id = session_id or uuid4()

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(
                app=self.app,
                raise_app_exceptions=False,
            ),
            base_url="http://test",
        ) as client:
            return await client.get(
                path,
                headers={"X-Session-ID": str(session_id)},
            )

    async def test_async_failure_preserves_successful_response(self):
        response = await self.send("/success")
        await self.wait_for_delivery()

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"result": "ok"})
        self.assertEqual(len(self.handler.packages), 1)
        self.assertNotIn(
            "async-log-delivery-unavailable",
            response.text,
        )

    async def test_async_failure_preserves_domain_error(self):
        response = await self.send("/not-found")
        await self.wait_for_delivery()

        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(
            response.json()["detail"]["code"],
            "ACHIEVEMENT_NOT_FOUND",
        )
        self.assertEqual(len(self.handler.packages), 1)
        self.assertNotIn(
            "async-log-delivery-unavailable",
            response.text,
        )

    async def test_background_delivery_has_no_active_session(self):
        session_id = uuid4()

        self.logger.start_session(session_id=session_id)
        self.logger.log_output(
            {"result": "ok"},
            level="INFO",
            name="test_result",
        )

        await self.logger.send_package()

        self.assertIsNone(
            get_current_session(),
            "После запуска доставки осталась активная сессия",
        )

        await self.wait_for_delivery()

        self.assertEqual(len(self.handler.packages), 1)
        self.assertEqual(
            self.handler.packages[0].session_id,
            session_id,
        )
        self.assertEqual(
            self.handler.context_sessions,
            [None],
            "Фоновая задача унаследовала активную сессию",
        )
        self.assertIsNone(get_current_session())

    async def test_parallel_requests_have_separate_packages(self):
        self.handler.expected_attempts = 2

        first_session_id = uuid4()
        second_session_id = uuid4()

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(
                app=self.app,
                raise_app_exceptions=False,
            ),
            base_url="http://test",
        ) as client:
            first_response, second_response = await asyncio.gather(
                client.get(
                    "/success",
                    headers={
                        "X-Session-ID": str(first_session_id),
                    },
                ),
                client.get(
                    "/not-found",
                    headers={
                        "X-Session-ID": str(second_session_id),
                    },
                ),
            )

        await self.wait_for_delivery()

        self.assertEqual(
            first_response.status_code,
            200,
            first_response.text,
        )
        self.assertEqual(
            first_response.json(),
            {"result": "ok"},
        )
        self.assertEqual(
            second_response.status_code,
            404,
            second_response.text,
        )
        self.assertEqual(
            second_response.json()["detail"]["code"],
            "ACHIEVEMENT_NOT_FOUND",
        )

        self.assertEqual(len(self.handler.packages), 2)

        packages_by_session = {
            package.session_id: package
            for package in self.handler.packages
        }

        self.assertEqual(
            set(packages_by_session),
            {first_session_id, second_session_id},
        )
        self.assertIsNot(
            packages_by_session[first_session_id],
            packages_by_session[second_session_id],
        )

        for package in self.handler.packages:
            self.assertTrue(package.entries)
            self.assertIsNotNone(package.end_time)

        self.assertEqual(
            self.handler.context_sessions,
            [None, None],
        )


if __name__ == "__main__":
    unittest.main()
