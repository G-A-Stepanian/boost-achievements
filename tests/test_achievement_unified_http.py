"""HTTP-тесты объединённого контракта ачивок.

Тесты не обращаются к настоящим Registry и Storage:
внешние операции заменяются асинхронными заглушками.

Запускать с AUTH_ENABLED=false.

Эти тесты проверяют транспортный контракт и обработку ошибок.
Полная проверка JWT и прав пользователей выполняется отдельно:
отказ сервиса изображений здесь моделируется заглушкой.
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


# Фиксированные идентификаторы используются только в тестах.
# Настоящие пользовательские данные и токены не требуются.
PROJECT_ID = UUID("00000000-0000-4000-8000-000000000001")
ACHIEVEMENT_ID = UUID("00000000-0000-4000-8000-000000000002")


class UnifiedAchievementHTTPTests(unittest.TestCase):
    """Проверить единые маршруты без обращения к внешним сервисам."""

    def setUp(self):
        """Создать изолированное приложение и тестовые данные."""

        # Реальная авторизация проверяется другими тестами.
        # Для транспортных тестов используем отключённый auth,
        # а нужные отказы явно моделируем в отдельных сценариях.
        if settings.AUTH_ENABLED:
            self.skipTest("Запустите тесты с AUTH_ENABLED=false")

        self.app = FastAPI()
        self.app.include_router(achievements.router)

        # Подключаем настоящие обработчики ошибок проекта.
        # Именно они определяют HTTP-коды и стандартный конверт.
        register_exception_handlers(self.app)
        setup_openapi_docs(self.app)

        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

        self.headers = {"Project-ID": str(PROJECT_ID)}

        # Общий результат для заглушек сервисов.
        self.result = Achievement(
            id=ACHIEVEMENT_ID,
            project_id=PROJECT_ID,
            name="Тестовая ачивка",
            data={},
        )

        # Создаём настоящее маленькое PNG в памяти.
        # Это позволяет проверить реальную валидацию изображения
        # без хранения дополнительных файлов в проекте.
        with BytesIO() as buffer:
            with Image.new("RGB", (2, 2), color="blue") as image:
                image.save(buffer, format="PNG")

            self.png = buffer.getvalue()

    def test_create_json(self):
        """JSON вызывает обычный сервис и не создаёт сервис Storage."""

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
                json={"name": "Тестовая ачивка"},
            )

        self.assertEqual(response.status_code, 201)
        operation.assert_awaited_once()
        image_factory.assert_not_called()

    def test_patch_json(self):
        """JSON-изменение использует обычный сервисный сценарий."""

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
        """Основной URL принимает JSON-строку и изображение."""

        service = AsyncMock()
        service.create.return_value = self.result

        with patch.object(
            achievements,
            "get_image_service",
            return_value=service,
        ):
            response = self.client.post(
                "/achievements",
                headers=self.headers,
                data={
                    "payload": json.dumps(
                        {"name": "Награда"},
                        ensure_ascii=False,
                    ),
                },
                files={
                    "file": ("image.png", self.png, "image/png"),
                },
            )

        self.assertEqual(response.status_code, 201)
        service.create.assert_awaited_once()

        # Проверяем MIME-тип, определённый валидатором изображения.
        self.assertEqual(
            service.create.await_args.kwargs["content_type"],
            "image/png",
        )

    def test_patch_only_image(self):
        """Пустой объект payload допускает замену только изображения."""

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
        """Некорректный JSON возвращает установленный проектом HTTP 400."""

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
                # Незавершённый JSON должен быть отклонён
                # до выполнения бизнес-операции.
                content="{",
            )

        # Глобальный обработчик RequestValidationError в проекте
        # возвращает 400, а не стандартный для FastAPI ответ 422.
        self.assertEqual(response.status_code, 400)

        # Проверяем не только статус, но и прикладной код ошибки
        # внутри стандартного конверта ответа.
        self.assertEqual(
            response.json()["detail"]["code"],
            "BAD_REQUEST",
        )

        # Некорректный запрос не должен запускать создание ачивки.
        operation.assert_not_called()
        operation.assert_not_awaited()

    def test_invalid_image(self):
        """Поддельное изображение не передаётся сервису загрузки."""

        service = AsyncMock()

        with patch.object(
            achievements,
            "get_image_service",
            return_value=service,
        ):
            response = self.client.post(
                "/achievements",
                headers=self.headers,
                data={"payload": "{}"},
                files={
                    "file": (
                        "fake.png",
                        b"not an image",
                        "image/png",
                    ),
                },
            )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["detail"]["code"],
            "IMAGE_INVALID",
        )
        service.create.assert_not_awaited()

    def test_image_too_large(self):
        """Превышение лимита выявляется до декодирования и загрузки."""

        service = AsyncMock()

        with patch.object(
            achievements,
            "get_image_service",
            return_value=service,
        ):
            response = self.client.post(
                "/achievements",
                headers=self.headers,
                data={"payload": "{}"},
                files={
                    "file": (
                        "large.png",
                        b"x" * (5 * 1024 * 1024 + 1),
                        "image/png",
                    ),
                },
            )

        self.assertEqual(response.status_code, 413)
        service.create.assert_not_awaited()

    def test_multipart_without_file(self):
        """Multipart без обязательного файла отклоняется."""

        # files с текстовой частью позволяет сформировать multipart,
        # даже когда собственно файл изображения отсутствует.
        response = self.client.post(
            "/achievements",
            headers=self.headers,
            files={"payload": (None, "{}")},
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
        """Отказ доступа к сервису изображений сохраняет HTTP 403."""

        # Подменяется только фабрика сервиса.
        # Защитные проверки приложения не отключаются в исходном коде.
        with patch.object(
            achievements,
            "get_image_service",
            side_effect=ForbiddenException(),
        ):
            response = self.client.post(
                "/achievements",
                headers=self.headers,
                data={"payload": "{}"},
                files={
                    "file": ("image.png", self.png, "image/png"),
                },
            )

        self.assertEqual(response.status_code, 403)

    def test_storage_failure_response(self):
        """Ошибка зависимого компонента сохраняет стандартный конверт."""

        service = AsyncMock()

        # Проверяем HTTP-передачу уже сформированной ошибки сервиса.
        # Специфичные ошибки клиента Storage проверяются отдельно
        # в тестах соответствующего клиента и сервисного слоя.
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
            response = self.client.post(
                "/achievements",
                headers=self.headers,
                data={"payload": "{}"},
                files={
                    "file": ("image.png", self.png, "image/png"),
                },
            )

        self.assertEqual(response.status_code, 424)
        self.assertEqual(
            response.json()["detail"]["code"],
            "ACHIEVEMENT_IMAGE_UPLOAD_FAILED",
        )

    def test_openapi_contract(self):
        """Основные операции описывают оба формата и BearerAuth."""

        schema = self.app.openapi()

        for path, method in (
            ("/achievements", "post"),
            ("/achievements/{achievement_id}", "patch"),
        ):
            operation = schema["paths"][path][method]

            # Один маршрут должен описывать оба допустимых
            # типа содержимого тела запроса.
            self.assertEqual(
                set(operation["requestBody"]["content"]),
                {"application/json", "multipart/form-data"},
            )

            # Проверяем требование, которое связывает кнопку
            # Authorize в Swagger с конкретной операцией.
            self.assertIn(
                {"BearerAuth": []},
                operation["security"],
            )

    def test_legacy_routes_not_registered(self):
        """Основной роутер не публикует старые пути /with-image."""

        paths = self.app.openapi()["paths"]

        self.assertNotIn(
            "/achievements/with-image",
            paths,
        )
        self.assertNotIn(
            "/achievements/{achievement_id}/with-image",
            paths,
        )


if __name__ == "__main__":
    # Поддерживаем непосредственный запуск файла через unittest.
    unittest.main()
