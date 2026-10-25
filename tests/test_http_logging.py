"""Проверки журналирования HTTP-операций через NestorLog."""

import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from app.libs.nestorlog import nlog


class FakeState:
    def __init__(self, session_id):
        self.session_id = session_id


class FakeRequest:
    """Минимальный объект Request для проверки декоратора nlog."""

    def __init__(self, session_id=None):
        self.headers = {}
        self.state = FakeState(session_id)


class HTTPLoggingTests(unittest.IsolatedAsyncioTestCase):
    """Проверки интеграции @nlog с обработчиками FastAPI."""

    async def test_successful_call_is_logged(self):
        """Успешный вызов создаёт сессию и логирует результат."""

        logger = MagicMock()
        logger.start_session.return_value = MagicMock()
        logger.send_package = AsyncMock()

        @nlog(level="INFO")
        async def handler(request, value):
            return {"value": value}

        session_id = str(uuid4())

        with patch(
            "app.libs.nestorlog.decorators.get_logger",
            return_value=logger,
        ):
            result = await handler(
                FakeRequest(session_id=session_id),
                value="test",
            )

        self.assertEqual(result, {"value": "test"})
        logger.start_session.assert_called_once()
        logger.log_call.assert_called_once()
        logger.log_output.assert_called()
        logger.send_package.assert_awaited_once()

    async def test_failed_call_is_logged_and_reraised(self):
        """Ошибка логируется, после чего пробрасывается дальше."""

        logger = MagicMock()
        logger.start_session.return_value = MagicMock()
        logger.send_package = AsyncMock()

        @nlog(level="INFO")
        async def handler(request):
            raise ValueError("expected error")

        session_id = str(uuid4())

        with patch(
            "app.libs.nestorlog.decorators.get_logger",
            return_value=logger,
        ):
            with self.assertRaises(ValueError):
                await handler(FakeRequest(session_id=session_id))

        logger.log_error.assert_called_once()
        logger.log_output.assert_called()
        logger.send_package.assert_awaited_once()

    async def test_missing_session_does_not_break_handler(self):
        """Отсутствие session_id не должно ломать выполнение эндпоинта."""

        @nlog(level="INFO")
        async def handler(request, value):
            return {"value": value}

        with patch(
            "app.libs.nestorlog.decorators.get_logger",
            return_value=MagicMock(),
        ):
            result = await handler(
                FakeRequest(session_id=None),
                value="test",
            )

        self.assertEqual(result, {"value": "test"})


if __name__ == "__main__":
    unittest.main()
