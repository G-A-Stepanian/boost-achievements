"""Проверки общего клиента Registry без сетевых обращений.

Используются настоящие httpx.Response и транспортные исключения.
Внешний HTTP-клиент приложения заменяется AsyncMock.
"""

import importlib
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

import httpx
from fastapi import Request

from app.config import settings
from app.exceptions.main_exceptions import (
    AlreadyExistsException,
    InternalException,
    NotFoundException,
)
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
    RegistryInteractionException,
    RegistryTimeoutException,
    RegistryUnavailableException,
)
from app.services.base.utils import Method


registry_module = importlib.import_module(
    "app.services.base.registry.registry_interaction",
)


class RegistryInteractionErrorTests(
    unittest.IsolatedAsyncioTestCase,
):
    """Проверить статусы, тело ответа и отсутствие повторов."""

    def setUp(self):
        """Подготовить независимый запрос и внешний клиент."""

        self.object_id = uuid4()
        self.http_client = SimpleNamespace(
            get=AsyncMock(),
            post=AsyncMock(),
            put=AsyncMock(),
            patch=AsyncMock(),
            delete=AsyncMock(),
        )
        self.app = SimpleNamespace(
            requests_client=self.http_client,
        )
        self.request = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/test",
                "headers": [],
                "app": self.app,
            },
        )

        settings_patch = patch.multiple(
            settings,
            REGISTRY_BASIC_AUTH_USER="",
            REGISTRY_BASIC_AUTH_PASSWORD="",
        )
        settings_patch.start()
        self.addCleanup(settings_patch.stop)

        # Диагностика перехватывается без реальной доставки логов.
        logger_patch = patch.object(
            registry_module,
            "nestor",
            new=Mock(),
        )
        self.logger = logger_patch.start()
        self.addCleanup(logger_patch.stop)

    async def call_registry(
        self,
        *,
        method=Method.GET,
        single=True,
        raise_not_found=True,
    ):
        """Вызвать настоящий общий клиент с заданной формой запроса."""

        return await registry_module.interact_with_registry(
            request=self.request,
            method=method,
            registry_url="https://registry.test/api",
            registry_name="achievement" if single else "achievements",
            _id=self.object_id if single else None,
            data={"name": "Тест"} if method != Method.GET else None,
            active_records=False,
            raise_not_found=raise_not_found,
        )

    async def test_expected_success_statuses_are_accepted(self):
        """Принять предусмотренный контрактом статус каждой операции."""

        cases = (
            (Method.GET, "get", 200, {"id": str(self.object_id)}),
            (Method.POST, "post", 201, {"id": str(self.object_id)}),
            (Method.PUT, "put", 200, {"id": str(self.object_id)}),
            (Method.PATCH, "patch", 200, {"id": str(self.object_id)}),
            (
                Method.DELETE,
                "delete",
                200,
                {"message": "Achievement deactivated"},
            ),
        )

        for method, operation_name, status_code, body in cases:
            with self.subTest(method=method):
                operation = getattr(self.http_client, operation_name)
                operation.return_value = httpx.Response(
                    status_code,
                    json=body,
                )

                result = await self.call_registry(method=method)

                self.assertEqual(result, body)
                operation.assert_awaited_once()
                operation.reset_mock()

    async def test_wrong_success_status_is_not_silently_accepted(self):
        """POST с 200 не подменяет документированный POST с 201."""

        self.http_client.post.return_value = httpx.Response(
            200,
            json={"id": str(self.object_id)},
        )

        with self.assertRaises(RegistryInteractionException):
            await self.call_registry(method=Method.POST)

    async def test_404_single_get_raises_not_found(self):
        """404 классифицируется до разбора HTML-тела ошибки."""

        self.http_client.get.return_value = httpx.Response(
            404,
            text="<html>not found</html>",
        )

        with self.assertRaises(NotFoundException):
            await self.call_registry()

    async def test_optional_404_returns_none(self):
        """Явно optional-чтение может вернуть None для отсутствия."""

        self.http_client.get.return_value = httpx.Response(404)

        result = await self.call_registry(
            raise_not_found=False,
        )

        self.assertIsNone(result)

    async def test_404_list_is_dependency_error(self):
        """Отсутствующий endpoint списка не означает пустую историю."""

        self.http_client.get.return_value = httpx.Response(404)

        with self.assertRaises(RegistryInteractionException):
            await self.call_registry(
                single=False,
                raise_not_found=False,
            )

    async def test_null_success_body_is_contract_error(self):
        """200 с null не превращается в NotFound или None."""

        self.http_client.get.return_value = httpx.Response(
            200,
            content=b"null",
        )

        with self.assertRaises(IncorrectFormatInRegistryException):
            await self.call_registry(
                raise_not_found=False,
            )

    async def test_500_null_remains_dependency_error(self):
        """HTTP 500 обрабатывается раньше проверки JSON null."""

        self.http_client.get.return_value = httpx.Response(
            500,
            content=b"null",
        )

        with self.assertRaises(RegistryInteractionException) as caught:
            await self.call_registry(
                raise_not_found=False,
            )

        self.assertEqual(caught.exception.status_code, 424)
        self.assertEqual(caught.exception.upstream_status, 500)

    async def test_http_failures_keep_dependency_category(self):
        """401/403/500 не становятся ошибкой входа пользователя."""

        for status_code in (401, 403, 500, 502):
            with self.subTest(status=status_code):
                self.http_client.get.return_value = httpx.Response(
                    status_code,
                    text="<html>private-marker</html>",
                )

                with self.assertRaises(
                    RegistryInteractionException,
                ) as caught:
                    await self.call_registry(
                        raise_not_found=False,
                    )

                self.assertEqual(caught.exception.status_code, 424)
                self.assertEqual(
                    caught.exception.upstream_status,
                    status_code,
                )
                self.assertNotIn(
                    "private-marker",
                    str(caught.exception.detail),
                )

    async def test_upstream_unavailable_and_timeout_are_distinct(self):
        """503 и 504 Registry сохраняют соответствующие категории."""

        for status_code, expected_class in (
            (503, RegistryUnavailableException),
            (504, RegistryTimeoutException),
        ):
            with self.subTest(status=status_code):
                self.http_client.get.return_value = httpx.Response(
                    status_code,
                    text="private-marker",
                )

                with self.assertRaises(expected_class) as caught:
                    await self.call_registry()

                self.assertEqual(
                    caught.exception.status_code,
                    status_code,
                )
                self.assertEqual(
                    caught.exception.code,
                    "REGISTRY_ERROR",
                )

    async def test_transport_errors_are_classified_without_retry(self):
        """Выполнить одну попытку без раскрытия исходного сообщения."""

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
                RegistryTimeoutException,
                504,
            ),
            (
                httpx.ConnectError(
                    "private-marker",
                    request=upstream_request,
                ),
                RegistryUnavailableException,
                503,
            ),
            (
                httpx.RemoteProtocolError(
                    "private-marker",
                    request=upstream_request,
                ),
                RegistryInteractionException,
                424,
            ),
        )

        for source, expected_class, expected_status in cases:
            with self.subTest(source=type(source).__name__):
                self.http_client.get.reset_mock()
                self.http_client.get.side_effect = source

                with self.assertRaises(expected_class) as caught:
                    await self.call_registry()

                self.assertEqual(
                    caught.exception.status_code,
                    expected_status,
                )
                self.assertIs(caught.exception.__cause__, source)
                self.assertNotIn(
                    "private-marker",
                    str(caught.exception.detail),
                )
                self.http_client.get.assert_awaited_once()

        self.http_client.get.side_effect = None

    async def test_invalid_success_json_is_contract_error(self):
        """Невалидный JSON успеха получает ошибку контракта."""

        self.http_client.get.return_value = httpx.Response(
            200,
            text="private-marker",
        )

        with self.assertRaises(IncorrectFormatInRegistryException):
            await self.call_registry()

        self.assertNotIn(
            "private-marker",
            str(self.logger.mock_calls),
        )

    async def test_empty_paginated_list_is_success(self):
        """Корректная пустая коллекция не становится ошибкой."""

        body = {
            "count": 0,
            "next": None,
            "previous": None,
            "results": [],
        }
        self.http_client.get.return_value = httpx.Response(
            200,
            json=body,
        )

        self.assertEqual(
            await self.call_registry(single=False),
            body,
        )

    async def test_409_write_is_standard_conflict(self):
        """Стандартный 409 записи получает ENTITY_EXISTS."""

        self.http_client.post.return_value = httpx.Response(
            409,
            text="private-marker",
        )

        with self.assertRaises(AlreadyExistsException) as caught:
            await self.call_registry(method=Method.POST)

        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(caught.exception.code, "ENTITY_EXISTS")

    async def test_400_exists_text_is_not_conflict_heuristic(self):
        """Слово exists в произвольном 400 не является контрактом."""

        self.http_client.post.return_value = httpx.Response(
            400,
            json={"message": "something exists"},
        )

        with self.assertRaises(RegistryInteractionException):
            await self.call_registry(method=Method.POST)

    async def test_delete_204_is_not_documented_success(self):
        """Не подменять документированный DELETE 200 ответом 204."""

        self.http_client.delete.return_value = httpx.Response(204)

        with self.assertRaises(RegistryInteractionException):
            await self.call_registry(method=Method.DELETE)

    async def test_programming_error_is_not_wrapped_as_registry_error(self):
        """Программная ошибка должна дойти до внутренней обработки."""

        source = RuntimeError("private-marker")
        self.http_client.get.side_effect = source

        with self.assertRaises(RuntimeError) as caught:
            await self.call_registry()

        self.assertIs(caught.exception, source)

    async def test_incomplete_basic_auth_is_internal_error(self):
        """Неполная конфигурация не означает отсутствие записи."""

        with (
            patch.object(settings, "REGISTRY_BASIC_AUTH_USER", "user"),
            patch.object(settings, "REGISTRY_BASIC_AUTH_PASSWORD", ""),
        ):
            with self.assertRaises(InternalException) as caught:
                await self.call_registry()

        self.assertEqual(caught.exception.status_code, 500)
        self.http_client.get.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
