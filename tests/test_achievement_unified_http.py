"""HTTP-тесты единого JSON/multipart-контракта ачивок.

В корректных POST-запросах обязательно передаётся data.status.
PATCH по-прежнему допускает пустой payload для замены изображения.

Внешние сервисы заменены заглушками.
Запускать с AUTH_ENABLED=false.
"""

import json
import unittest
from io import BytesIO
from unittest.mock import AsyncMock, patch
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.config import settings
from app.exception_handlers import register_exception_handlers
from app.exceptions.main_exceptions import (
    ForbiddenException,
    ServiceException,
)
from app.openapi_docs import setup_openapi_docs
from app.routers import achievements
from app.schemas.achievement import Achievement


PROJECT_ID = UUID("00000000-0000-4000-8000-000000000001")
ACHIEVEMENT_ID = UUID("00000000-0000-4000-8000-000000000002")


class UnifiedAchievementHTTPTests(unittest.TestCase):
    """Проверить маршруты и ошибки без внешних HTTP-запросов."""

    def setUp(self):
        """Создать отдельное приложение и настоящее маленькое PNG."""

        if settings.AUTH_ENABLED:
            self.skipTest("Запустите тесты с AUTH_ENABLED=false")

        self.app = FastAPI()
        self.app.include_router(achievements.router)
        register_exception_handlers(self.app)
        setup_openapi_docs(self.app)

        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

        self.headers = {"Project-ID": str(PROJECT_ID)}
        self.result = Achievement(
            id=ACHIEVEMENT_ID,
            project_id=PROJECT_ID,
            name="Тестовая ачивка",
            data={"status": "active"},
        )

        self.create_payload = {
            "name": "Тестовая ачивка",
            "data": {"status": "active"},
        }

        with BytesIO() as buffer:
            with Image.new("RGB", (2, 2), color="blue") as image:
                image.save(buffer, format="PNG")

            self.png = buffer.getvalue()

    def post_image(self, *, content=None, filename="image.png"):
        """Отправить multipart с корректными бизнес-данными.

        Проверки изображения и Storage должны достигать своей
        целевой ветки, а не завершаться из-за отсутствия статуса.
        """

        return self.client.post(
            "/achievements",
            headers=self.headers,
            data={
                "payload": json.dumps(
                    self.create_payload,
                    ensure_ascii=False,
                ),
            },
            files={
                "file": (
                    filename,
                    self.png if content is None else content,
                    "image/png",
                ),
            },
        )

    def test_create_json(self):
        """JSON использует обычный сервис без фабрики Storage."""

        operation = AsyncMock(return_value=self.result)

        with (
            patch.object(
                achievements.achievement_service,
                "create",
                operation,
            ),
            patch.object(
                achievements,
                "get_image_service",
            ) as image_factory,
        ):
            response = self.client.post(
                "/achievements",
                headers=self.headers,
                json=self.create_payload,
            )

        self.assertEqual(response.status_code, 201)
        operation.assert_awaited_once()
        image_factory.assert_not_called()

    def test_patch_json(self):
        """Редактирование имени не требует передачи статуса."""

        operation = AsyncMock(return_value=self.result)

        with patch.object(
            achievements.achievement_service,
            "patch",
            operation,
        ):
            response = self.client.patch(
                f"/achievements/{ACHIEVEMENT_ID}",
                headers=self.headers,
                json={"name": "Новое название"},
            )

        self.assertEqual(response.status_code, 200)
        operation.assert_awaited_once()

    def test_create_multipart(self):
        """Основной POST принимает файл и статус в payload."""

        service = AsyncMock()
        service.create.return_value = self.result

        with patch.object(
            achievements,
            "get_image_service",
            return_value=service,
        ):
            response = self.post_image()

        self.assertEqual(response.status_code, 201)
        service.create.assert_awaited_once()
        self.assertEqual(
            service.create.await_args.kwargs["content_type"],
            "image/png",
        )

    def test_patch_only_image(self):
        """Пустой PATCH-payload остаётся допустимым."""

        service = AsyncMock()
        service.patch.return_value = self.result

        with patch.object(
            achievements,
            "get_image_service",
            return_value=service,
        ):
            response = self.client.patch(
                f"/achievements/{ACHIEVEMENT_ID}",
                headers=self.headers,
                data={"payload": "{}"},
                files={
                    "file": ("image.png", self.png, "image/png"),
                },
            )

        self.assertEqual(response.status_code, 200)
        service.patch.assert_awaited_once()

    def test_invalid_json(self):
        """Незавершённый JSON возвращает BAD_REQUEST."""

        with patch.object(
            achievements.achievement_service,
            "create",
            new_callable=AsyncMock,
        ) as operation:
            response = self.client.post(
                "/achievements",
                headers={
                    **self.headers,
                    "Content-Type": "application/json",
                },
                content="{",
            )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["detail"]["code"],
            "BAD_REQUEST",
        )
        operation.assert_not_called()
        operation.assert_not_awaited()

    def test_invalid_image(self):
        """Корректный payload не маскирует ошибку изображения."""

        service = AsyncMock()

        with patch.object(
            achievements,
            "get_image_service",
            return_value=service,
        ):
            response = self.post_image(
                content=b"not an image",
                filename="fake.png",
            )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["detail"]["code"],
            "IMAGE_INVALID",
        )
        service.create.assert_not_awaited()

    def test_image_too_large(self):
        """Сохраняется проверка лимита размера изображения."""

        service = AsyncMock()

        with patch.object(
            achievements,
            "get_image_service",
            return_value=service,
        ):
            response = self.post_image(
                content=b"x" * (5 * 1024 * 1024 + 1),
                filename="large.png",
            )

        self.assertEqual(response.status_code, 413)
        service.create.assert_not_awaited()

    def test_multipart_without_file(self):
        """Отсутствующий файл отклоняется проверкой структуры формы."""

        response = self.client.post(
            "/achievements",
            headers=self.headers,
            files={
                "payload": (
                    None,
                    json.dumps(self.create_payload),
                ),
            },
        )

        self.assertEqual(response.status_code, 400)

    def test_unsupported_content_type(self):
        """Произвольный текст не интерпретируется как JSON."""

        response = self.client.post(
            "/achievements",
            headers={
                **self.headers,
                "Content-Type": "text/plain",
            },
            content="{}",
        )

        self.assertEqual(response.status_code, 415)

    def test_image_authorization_failure(self):
        """После проверки payload сохраняется отказ фабрики Storage."""

        with patch.object(
            achievements,
            "get_image_service",
            side_effect=ForbiddenException(),
        ):
            response = self.post_image()

        self.assertEqual(response.status_code, 403)

    def test_storage_failure_response(self):
        """Ошибка зависимости сохраняет прикладной код и конверт."""

        service = AsyncMock()
        service.create.side_effect = ServiceException(
            status_code=424,
            code="ACHIEVEMENT_IMAGE_UPLOAD_FAILED",
            message="Ошибка загрузки изображения",
        )

        with patch.object(
            achievements,
            "get_image_service",
            return_value=service,
        ):
            response = self.post_image()

        self.assertEqual(response.status_code, 424)
        self.assertEqual(
            response.json()["detail"]["code"],
            "ACHIEVEMENT_IMAGE_UPLOAD_FAILED",
        )

    def test_openapi_contract(self):
        """Обе операции описывают JSON, multipart и BearerAuth."""

        schema = self.app.openapi()

        for path, method in (
            ("/achievements", "post"),
            ("/achievements/{achievement_id}", "patch"),
        ):
            operation = schema["paths"][path][method]

            self.assertEqual(
                set(operation["requestBody"]["content"]),
                {"application/json", "multipart/form-data"},
            )
            self.assertIn(
                {"BearerAuth": []},
                operation["security"],
            )

    def test_legacy_routes_not_registered(self):
        """Старые маршруты with-image не возвращаются."""

        paths = self.app.openapi()["paths"]

        self.assertNotIn("/achievements/with-image", paths)
        self.assertNotIn(
            "/achievements/{achievement_id}/with-image",
            paths,
        )


if __name__ == "__main__":
    unittest.main()
