"""Проверки завершения фоновых отправок NestorLog."""

import asyncio
import importlib
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.libs.nestorlog.config import config
from app.libs.nestorlog.context import (
    clear_context,
    get_current_session,
)
from app.libs.nestorlog.logger import Logger


logger_module = importlib.import_module("app.libs.nestorlog.logger")


class BlockingLogHandler:
    """Позволяет управлять завершением отправки из теста."""

    def __init__(self):
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.finished = asyncio.Event()
        self.cancelled = asyncio.Event()
        self.packages = []

    async def send(self, package):
        self.packages.append(package)
        self.started.set()

        try:
            await self.release.wait()
            self.finished.set()
        except asyncio.CancelledError:
            self.cancelled.set()
            raise


class NestorLogShutdownTests(unittest.IsolatedAsyncioTestCase):
    """Проверяет ожидание, отмену и повторное закрытие логгера."""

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

        self.handler = BlockingLogHandler()

        with patch.object(
            logger_module,
            "get_handler",
            return_value=self.handler,
        ):
            self.logger = Logger(
                service_name="boost-log-shutdown-test",
            )

        self.addAsyncCleanup(self.logger.aclose, timeout=0)

    async def start_delivery(self):
        session_id = uuid4()

        self.logger.start_session(session_id=session_id)
        self.logger.log_output(
            {"result": "ok"},
            level="INFO",
            name="shutdown_test",
        )

        await self.logger.send_package()

        await asyncio.wait_for(
            self.handler.started.wait(),
            timeout=2.0,
        )

        return session_id

    async def test_close_waits_for_active_delivery(self):
        session_id = await self.start_delivery()
        close_entered = asyncio.Event()

        async def close_logger():
            close_entered.set()
            await self.logger.aclose(timeout=2.0)

        close_task = asyncio.create_task(close_logger())

        try:
            await asyncio.wait_for(
                close_entered.wait(),
                timeout=2.0,
            )

            self.assertFalse(
                close_task.done(),
                "Закрытие завершилось до окончания отправки",
            )
            self.assertFalse(self.handler.finished.is_set())

            self.handler.release.set()

            await asyncio.wait_for(
                close_task,
                timeout=3.0,
            )

            self.assertTrue(self.handler.finished.is_set())
            self.assertFalse(self.handler.cancelled.is_set())
            self.assertEqual(
                self.handler.packages[0].session_id,
                session_id,
            )
            self.assertFalse(self.logger._delivery_tasks)
        finally:
            self.handler.release.set()

            if not close_task.done():
                close_task.cancel()

            await asyncio.gather(
                close_task,
                return_exceptions=True,
            )

    async def test_close_cancels_delivery_after_timeout(self):
        await self.start_delivery()

        await asyncio.wait_for(
            self.logger.aclose(timeout=0),
            timeout=2.0,
        )

        self.assertTrue(self.handler.cancelled.is_set())
        self.assertFalse(self.handler.finished.is_set())
        self.assertFalse(self.logger._delivery_tasks)
        self.assertIsNone(get_current_session())

    async def test_close_is_idempotent(self):
        await self.start_delivery()
        self.handler.release.set()

        await asyncio.wait_for(
            self.logger.aclose(timeout=2.0),
            timeout=3.0,
        )
        await self.logger.aclose(timeout=0)

        self.assertTrue(self.handler.finished.is_set())
        self.assertFalse(self.logger._delivery_tasks)

    async def test_delivery_after_close_is_not_started(self):
        await self.logger.aclose()

        self.logger.start_session(session_id=uuid4())
        self.logger.log_output(
            {"result": "late"},
            level="INFO",
            name="late_result",
        )

        await self.logger.send_package()

        self.assertEqual(self.handler.packages, [])
        self.assertFalse(self.logger._delivery_tasks)
        self.assertIsNone(get_current_session())


if __name__ == "__main__":
    unittest.main()
