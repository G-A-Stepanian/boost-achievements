"""HTTP-тесты JSON-контракта создания и изменения ачивок.

Используется настоящий роутер приложения.
Методы прикладного сервиса заменяются AsyncMock:
Registry, Corporation и Storage по сети не вызываются.

Изображение передаётся только готовой ссылкой в data.image_url.
Multipart и обычные формы должны отклоняться до вызова сервиса.

Тестовое приложение имеет собственную конфигурацию доступа DEV.
Она нужна для проверки HTTP-контракта и не меняет настройки
авторизации рабочего приложения или тестового сервера.

Объединение данных внутри AchievementService проверяется отдельно.
Этот набор проверяет HTTP-границу, аргументы сервиса и ответы.
"""

import json
import unittest
from unittest.mock import AsyncMock, patch
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.exception_handlers import register_exception_handlers
from app.libs.auth.schema import AuthConfig, DebugMode
from app.libs.nestorlog.context import clear_context
from app.libs.session_context import SessionContextMiddleware
from app.openapi_docs import setup_openapi_docs
from app.routers import achievements
from app.schemas.achievement import (
    Achievement,
    AchievementCreateRequest,
    AchievementPatch,
)


PROJECT_ID = UUID("00000000-0000-4000-8000-000000000001")
ACHIEVEMENT_ID = UUID("00000000-0000-4000-8000-000000000002")

IMAGE_URL = "https://storage.example.invalid/achievement.png"
NEW_IMAGE_URL = "https://storage.example.invalid/new-achievement.png"


class UnifiedAchievementHTTPTests(unittest.TestCase):
    """Проверить JSON-only API без внешних сетевых операций."""

    def setUp(self):
        """Создать изолированное приложение и подменить сервис.

        Подменяются только методы записи.
        Парсинг тела, зависимости, декораторы, сериализация
        и обработчики ошибок остаются настоящими.
        """

        clear_context()
        self.addCleanup(clear_context)

        self.app = FastAPI()

        # Эта политика принадлежит исключительно тестовому приложению.
        # Она не меняет AUTH_ENABLED или конфигурацию основного app.
        self.app.state.auth_config = AuthConfig(
            debug_mode=DebugMode.DEV,
            permissions={},
            groups={},
        )

        self.app.add_middleware(SessionContextMiddleware)
        self.app.include_router(achievements.router)
        register_exception_handlers(self.app)
        setup_openapi_docs(self.app)

        self.headers = {
            "Project-ID": str(PROJECT_ID),
        }

        self.result = Achievement(
            id=ACHIEVEMENT_ID,
            project_id=PROJECT_ID,
            name="Тестовая ачивка",
            data={
                "status": "active",
                "description": "Тестовое описание",
                "image_url": IMAGE_URL,
            },
        )

        self.create_payload = {
            "name": "Тестовая ачивка",
            "data": {
                "status": "active",
                "description": "Тестовое описание",
                "image_url": IMAGE_URL,
            },
        }

        self.create_mock = AsyncMock(return_value=self.result)
        self.patch_mock = AsyncMock(return_value=self.result)

        create_patch = patch.object(
            achievements.achievement_service,
            "create",
            new=self.create_mock,
        )
        create_patch.start()
        self.addCleanup(create_patch.stop)

        update_patch = patch.object(
            achievements.achievement_service,
            "patch",
            new=self.patch_mock,
        )
        update_patch.start()
        self.addCleanup(update_patch.stop)

        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    @staticmethod
    def path_for(method):
        """Выбрать существующий URL операции записи."""

        if method == "POST":
            return "/achievements"

        return f"/achievements/{ACHIEVEMENT_ID}"

    def reset_operations(self):
        """Очистить историю вызовов между вариантами одного теста."""

        self.create_mock.reset_mock()
        self.patch_mock.reset_mock()

    def assert_no_write(self):
        """Подтвердить отсутствие вызова прикладной записи."""

        self.create_mock.assert_not_called()
        self.create_mock.assert_not_awaited()
        self.patch_mock.assert_not_called()
        self.patch_mock.assert_not_awaited()

    def assert_success(self, response, expected_status):
        """Проверить конверт и единственный объект результата."""

        self.assertEqual(
            response.status_code,
            expected_status,
            response.text,
        )

        body = response.json()

        self.assertEqual(
            set(body),
            {"detail", "data", "info"},
        )
        self.assertEqual(body["detail"]["code"], "OK")
        self.assertTrue(body["detail"]["message"])
        self.assertIsInstance(body["data"], list)
        self.assertEqual(len(body["data"]), 1)
        self.assertEqual(
            body["data"][0]["id"],
            str(ACHIEVEMENT_ID),
        )
        self.assertTrue(body["info"]["api_version"])

        return body

    def assert_error(self, response, expected_status, expected_code):
        """Проверить безопасный стандартный конверт ошибки."""

        self.assertEqual(
            response.status_code,
            expected_status,
            response.text,
        )

        body = response.json()

        self.assertEqual(set(body), {"detail"})
        self.assertEqual(
            set(body["detail"]),
            {"code", "message"},
        )
        self.assertEqual(
            body["detail"]["code"],
            expected_code,
        )
        self.assertTrue(body["detail"]["message"])

    def test_create_json_with_ready_image_url(self):
        """Передать готовую ссылку в обычный сервис создания."""

        response = self.client.post(
            "/achievements",
            headers=self.headers,
            json=self.create_payload,
        )

        body = self.assert_success(response, 201)

        self.create_mock.assert_awaited_once()
        self.patch_mock.assert_not_awaited()

        payload = self.create_mock.await_args.args[1]

        self.assertIsInstance(
            payload,
            AchievementCreateRequest,
        )
        self.assertEqual(
            payload.model_dump(exclude_none=True),
            self.create_payload,
        )
        self.assertEqual(
            body["data"][0]["data"]["image_url"],
            IMAGE_URL,
        )
        self.assertEqual(body["info"]["count"], 1)

    def test_create_json_without_image(self):
        """Не делать изображение обязательным для создания."""

        payload = {
            "name": "Ачивка без изображения",
            "data": {
                "status": "draft",
            },
        }

        self.create_mock.return_value = self.result.model_copy(
            update={
                "name": payload["name"],
                "data": dict(payload["data"]),
            },
        )

        response = self.client.post(
            "/achievements",
            headers=self.headers,
            json=payload,
        )

        body = self.assert_success(response, 201)

        self.create_mock.assert_awaited_once()
        sent = self.create_mock.await_args.args[1]

        self.assertEqual(
            sent.model_dump(exclude_none=True),
            payload,
        )
        self.assertNotIn("image_url", sent.data)
        self.assertNotIn(
            "image_url",
            body["data"][0]["data"],
        )

    def test_patch_json_with_ready_image_url(self):
        """Передать новую ссылку без требования повторять статус."""

        payload = {
            "data": {
                "image_url": NEW_IMAGE_URL,
            },
        }

        self.patch_mock.return_value = self.result.model_copy(
            update={
                "data": {
                    **self.result.data,
                    "image_url": NEW_IMAGE_URL,
                },
            },
        )

        response = self.client.patch(
            f"/achievements/{ACHIEVEMENT_ID}",
            headers=self.headers,
            json=payload,
        )

        body = self.assert_success(response, 200)

        self.patch_mock.assert_awaited_once()
        self.create_mock.assert_not_awaited()

        args = self.patch_mock.await_args.args
        sent = args[2]

        self.assertEqual(args[1], ACHIEVEMENT_ID)
        self.assertIsInstance(sent, AchievementPatch)
        self.assertEqual(
            sent.model_dump(exclude_none=True),
            payload,
        )
        self.assertNotIn("status", sent.data)
        self.assertEqual(
            body["data"][0]["data"]["image_url"],
            NEW_IMAGE_URL,
        )
        self.assertEqual(body["info"]["count"], 1)

    def test_patch_json_without_image_field(self):
        """Не добавлять image_url в запрос обычного редактирования.

        Этот тест проверяет передачу частичного изменения сервису.
        Сохранение старой ссылки внутри сервиса проверяется отдельно.
        """

        payload = {
            "name": "Обновлённое название",
        }

        self.patch_mock.return_value = self.result.model_copy(
            update={"name": payload["name"]},
        )

        response = self.client.patch(
            f"/achievements/{ACHIEVEMENT_ID}",
            headers=self.headers,
            json=payload,
        )

        body = self.assert_success(response, 200)

        self.patch_mock.assert_awaited_once()
        sent = self.patch_mock.await_args.args[2]

        self.assertEqual(
            sent.model_dump(exclude_none=True),
            payload,
        )
        self.assertIsNone(sent.data)
        self.assertEqual(
            body["data"][0]["name"],
            payload["name"],
        )

    def test_json_with_charset_is_supported(self):
        """Допустить стандартный параметр charset у JSON."""

        response = self.client.post(
            "/achievements",
            headers={
                **self.headers,
                "Content-Type": "application/json; charset=utf-8",
            },
            content=json.dumps(
                self.create_payload,
                ensure_ascii=False,
            ).encode("utf-8"),
        )

        self.assert_success(response, 201)
        self.create_mock.assert_awaited_once()

    def test_invalid_json_is_rejected_before_service(self):
        """Отклонить повреждённый JSON в обеих операциях."""

        for method in ("POST", "PATCH"):
            with self.subTest(method=method):
                self.reset_operations()

                response = self.client.request(
                    method,
                    self.path_for(method),
                    headers={
                        **self.headers,
                        "Content-Type": "application/json",
                    },
                    content="{",
                )

                self.assert_error(response, 400, "BAD_REQUEST")
                self.assert_no_write()

    def test_create_requires_business_status(self):
        """Сохранить обязательность data и data.status при POST."""

        invalid_payloads = (
            {},
            {"data": None},
            {"data": {}},
            {"data": {"image_url": IMAGE_URL}},
        )

        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                self.reset_operations()

                response = self.client.post(
                    "/achievements",
                    headers=self.headers,
                    json={"name": "Ачивка", **payload},
                )

                self.assert_error(response, 400, "BAD_REQUEST")
                self.assert_no_write()

    def test_invalid_business_status_is_rejected(self):
        """Не принимать технический статус удаления как бизнес-статус."""

        for method in ("POST", "PATCH"):
            with self.subTest(method=method):
                self.reset_operations()

                response = self.client.request(
                    method,
                    self.path_for(method),
                    headers=self.headers,
                    json={
                        "name": "Ачивка",
                        "data": {
                            "status": "inactive",
                        },
                    },
                )

                self.assert_error(response, 400, "BAD_REQUEST")
                self.assert_no_write()

    def test_multipart_is_rejected_before_service(self):
        """Отклонить файл в основных POST и PATCH.

        Байты файла намеренно не являются настоящим изображением.
        Проверка его содержимого не должна запускаться:
        весь формат multipart для этих операций не поддерживается.
        """

        for method in ("POST", "PATCH"):
            with self.subTest(method=method):
                self.reset_operations()

                response = self.client.request(
                    method,
                    self.path_for(method),
                    headers=self.headers,
                    data={
                        "payload": json.dumps(self.create_payload),
                    },
                    files={
                        "file": (
                            "image.png",
                            b"file-content-must-not-be-processed",
                            "image/png",
                        ),
                    },
                )

                self.assert_error(
                    response,
                    415,
                    "UNSUPPORTED_MEDIA_TYPE",
                )
                self.assert_no_write()

    def test_urlencoded_form_is_rejected_before_service(self):
        """Не принимать обычную форму вместо JSON."""

        for method in ("POST", "PATCH"):
            with self.subTest(method=method):
                self.reset_operations()

                response = self.client.request(
                    method,
                    self.path_for(method),
                    headers=self.headers,
                    data={
                        "payload": json.dumps(self.create_payload),
                    },
                )

                self.assert_error(
                    response,
                    415,
                    "UNSUPPORTED_MEDIA_TYPE",
                )
                self.assert_no_write()

    def test_text_content_type_is_rejected_before_service(self):
        """Не интерпретировать text/plain как JSON."""

        for method in ("POST", "PATCH"):
            with self.subTest(method=method):
                self.reset_operations()

                response = self.client.request(
                    method,
                    self.path_for(method),
                    headers={
                        **self.headers,
                        "Content-Type": "text/plain",
                    },
                    content="{}",
                )

                self.assert_error(
                    response,
                    415,
                    "UNSUPPORTED_MEDIA_TYPE",
                )
                self.assert_no_write()

    def test_missing_content_type_is_rejected_before_service(self):
        """Не подставлять JSON-формат при отсутствии Content-Type."""

        for method in ("POST", "PATCH"):
            with self.subTest(method=method):
                self.reset_operations()

                response = self.client.request(
                    method,
                    self.path_for(method),
                    headers=self.headers,
                    content=b"{}",
                )

                self.assert_error(
                    response,
                    415,
                    "UNSUPPORTED_MEDIA_TYPE",
                )
                self.assert_no_write()

    def test_openapi_describes_only_json(self):
        """Описать JSON-тела обеих операций и сохранить BearerAuth."""

        schema = self.app.openapi()

        cases = (
            (
                "/achievements",
                "post",
                "AchievementCreateRequest",
            ),
            (
                "/achievements/{achievement_id}",
                "patch",
                "AchievementPatch",
            ),
        )

        for path, method, model_name in cases:
            with self.subTest(path=path, method=method):
                operation = schema["paths"][path][method]
                request_body = operation["requestBody"]

                self.assertIs(request_body["required"], True)
                self.assertEqual(
                    set(request_body["content"]),
                    {"application/json"},
                )
                self.assertEqual(
                    request_body["content"]["application/json"]["schema"],
                    {
                        "$ref": (
                            f"#/components/schemas/{model_name}"
                        ),
                    },
                )
                self.assertIn(
                    {"BearerAuth": []},
                    operation["security"],
                )

    def test_legacy_file_routes_are_not_registered(self):
        """Не возвращать старые файловые пути в приложение и OpenAPI."""

        removed_paths = (
            "/achievement-images",
            "/achievements/{achievement_id}/image",
            "/achievements/with-image",
            "/achievements/{achievement_id}/with-image",
        )

        registered_paths = {
            getattr(route, "path", None)
            for route in self.app.routes
        }
        documented_paths = self.app.openapi()["paths"]

        for path in removed_paths:
            with self.subTest(path=path):
                self.assertNotIn(path, registered_paths)
                self.assertNotIn(path, documented_paths)


if __name__ == "__main__":
    unittest.main()
