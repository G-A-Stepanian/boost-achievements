"""HTTP-проверки настоящего NestorLog с пакетами в памяти.

Используются настоящие:
- декоратор nlog;
- Logger;
- сессионный контекст;
- модели пакетов;
- SessionContextMiddleware.

Вместо отправки пакетов во внешний сервис используется
тестовый обработчик, сохраняющий пакеты в памяти.
"""

import asyncio
import importlib
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import FastAPI, File, Request, UploadFile

from app.exception_handlers import register_exception_handlers
from app.libs.nestorlog import nlog
from app.libs.nestorlog.config import config
from app.libs.nestorlog.context import (
    clear_context,
    get_current_session,
)
from app.libs.nestorlog.logger import Logger
from app.libs.session_context import SessionContextMiddleware


logger_module = importlib.import_module("app.libs.nestorlog.logger")


class MemoryLogHandler:
    """Сохраняет независимые копии отправленных пакетов."""

    def __init__(self):
        self.packages = []

    async def send(self, package):
        self.packages.append(package.model_copy(deep=True))


class NestorLogHttpIntegrationTests(
    unittest.IsolatedAsyncioTestCase,
):
    """Проверки пакетов NestorLog после настоящих HTTP-запросов."""

    def setUp(self):
        clear_context()
        self.addCleanup(clear_context)

        config_patch = patch.multiple(
            config,
            enabled=True,
            levels_str="DEBUG,INFO,ERROR",
            async_send=False,
            mask_enabled=True,
            sensitive_fields=[
                "password",
                "paypass",
                "token",
                "secret",
                "key",
                "authorization",
            ],
            max_bytes=100000,
        )
        config_patch.start()
        self.addCleanup(config_patch.stop)

        self.handler = MemoryLogHandler()

        # Создаём настоящий Logger, подменяя только транспорт пакетов.
        with patch.object(
            logger_module,
            "get_handler",
            return_value=self.handler,
        ):
            self.logger = Logger(
                service_name="boost-logging-integration-test",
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

        @self.app.get("/failure")
        @nlog(level="INFO")
        async def failed_operation(request: Request):
            raise RuntimeError("controlled-test-failure")

        @self.app.post("/upload")
        @nlog(
            level="INFO",
            exclude=["file"],
            log_output=False,
        )
        async def upload_operation(
            request: Request,
            file: UploadFile = File(...),
        ):
            content = await file.read()
            return {"size": len(content)}

        @self.app.get("/parallel")
        @nlog(level="INFO")
        async def parallel_operation(
            request: Request,
            marker: str,
        ):
            await asyncio.sleep(0.01)
            return {"marker": marker}

    async def send(self, method, path, **kwargs):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(
                app=self.app,
                raise_app_exceptions=False,
            ),
            base_url="http://test",
        ) as client:
            return await client.request(
                method,
                path,
                **kwargs,
            )

    def get_single_package(self, session_id):
        self.assertEqual(len(self.handler.packages), 1)

        package = self.handler.packages[0]
        self.assertEqual(package.session_id, session_id)
        self.assertIsNotNone(package.end_time)

        return package

    async def test_success_sends_real_package(self):
        session_id = uuid4()

        response = await self.send(
            "GET",
            "/success",
            headers={"X-Session-ID": str(session_id)},
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"result": "ok"})

        package = self.get_single_package(session_id)

        calls = [
            entry
            for entry in package.entries
            if entry.event_type == "function_call"
        ]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].name, "successful_operation")
        self.assertIsNotNone(calls[0].duration_ms)
        self.assertNotIn("request", calls[0].input_data or {})

        outputs = [
            entry
            for entry in package.entries
            if entry.event_type == "output"
        ]
        self.assertTrue(
            any(
                entry.output_data == {"result": "ok"}
                for entry in outputs
            ),
        )

        self.assertIsNone(get_current_session())

    async def test_failure_sends_error_package_and_safe_response(self):
        session_id = uuid4()

        response = await self.send(
            "GET",
            "/failure",
            headers={"X-Session-ID": str(session_id)},
        )

        self.assertEqual(response.status_code, 500, response.text)
        self.assertEqual(
            response.json()["detail"]["code"],
            "INTERNAL_SERVER_ERROR",
        )
        self.assertNotIn(
            "controlled-test-failure",
            response.text,
        )

        package = self.get_single_package(session_id)

        errors = [
            entry
            for entry in package.entries
            if entry.event_type == "error"
        ]
        self.assertTrue(errors)
        self.assertTrue(
            any(
                entry.name == "failed_operation"
                and "controlled-test-failure" in (entry.error or "")
                for entry in errors
            ),
        )

    async def test_excluded_file_is_absent_from_package(self):
        session_id = uuid4()
        file_content = b"private-file-content-marker"
        filename = "private-filename-marker.png"

        response = await self.send(
            "POST",
            "/upload",
            headers={"X-Session-ID": str(session_id)},
            files={
                "file": (
                    filename,
                    file_content,
                    "image/png",
                ),
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json(),
            {"size": len(file_content)},
        )

        package = self.get_single_package(session_id)

        calls = [
            entry
            for entry in package.entries
            if entry.event_type == "function_call"
        ]
        self.assertEqual(len(calls), 1)
        self.assertNotIn("file", calls[0].input_data or {})
        self.assertNotIn("request", calls[0].input_data or {})

        serialized = package.to_json()
        self.assertNotIn(filename, serialized)
        self.assertNotIn(file_content.decode("ascii"), serialized)

    async def test_parallel_requests_have_separate_packages(self):
        first_session = uuid4()
        second_session = uuid4()
        first_marker = "first-request-marker"
        second_marker = "second-request-marker"

        first_response, second_response = await asyncio.gather(
            self.send(
                "GET",
                "/parallel",
                headers={"X-Session-ID": str(first_session)},
                params={"marker": first_marker},
            ),
            self.send(
                "GET",
                "/parallel",
                headers={"X-Session-ID": str(second_session)},
                params={"marker": second_marker},
            ),
        )

        self.assertEqual(
            first_response.status_code,
            200,
            first_response.text,
        )
        self.assertEqual(
            second_response.status_code,
            200,
            second_response.text,
        )
        self.assertEqual(
            first_response.json(),
            {"marker": first_marker},
        )
        self.assertEqual(
            second_response.json(),
            {"marker": second_marker},
        )

        self.assertEqual(len(self.handler.packages), 2)

        packages = {
            package.session_id: package
            for package in self.handler.packages
        }
        self.assertEqual(
            set(packages),
            {first_session, second_session},
        )

        first_json = packages[first_session].to_json()
        second_json = packages[second_session].to_json()

        self.assertIn(first_marker, first_json)
        self.assertNotIn(second_marker, first_json)
        self.assertIn(second_marker, second_json)
        self.assertNotIn(first_marker, second_json)

        self.assertIsNone(get_current_session())


if __name__ == "__main__":
    unittest.main()

