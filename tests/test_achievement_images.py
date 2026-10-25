"""Проверки загрузки изображений без отправки файлов в реальный Storage.

Проверяем:

1. Валидацию типа и размера файла до обращения к Storage.
2. Передачу контекста авторизации и файла в Storage.
3. Обработку ошибок Storage и неполного ответа.
4. HTTP-контракт маршрута со стандартным конвертом.

Функция upload_image остаётся реальной. Подменяются только
token_info и HTTP-клиент приложения, поэтому сетевые запросы
в реальный Storage не выполняются.
"""

import asyncio
import io
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import UploadFile

from app.config import settings
from app.exceptions.main_exceptions import (
    BadRequestException,
    FailedDependencyException,
)
from app.main import app
from app.services.achievements.image_service import (
    MAX_IMAGE_SIZE,
    upload_image,
)


def create_upload_file(
    filename: str = "icon.png",
    content_type: str = "image/png",
    size: int = 1024,
) -> UploadFile:
    """Создаёт настоящий UploadFile с управляемым размером.

    Сервис читает содержимое через `await file.read(...)`,
    поэтому SimpleNamespace использовать нельзя.
    """

    # Создаём содержимое нужного размера в памяти.
    content = b"0" * size

    return UploadFile(
        filename=filename,
        file=io.BytesIO(content),
        headers={"content-type": content_type},
    )


def create_request(
    authorization: str = "Bearer test-token",
) -> SimpleNamespace:
    """Создаёт заглушку запроса с регистронезависимыми заголовками."""

    return SimpleNamespace(
        headers=httpx.Headers(
            {
                "Authorization": authorization,
            }
        ),
        # Клиент Storage подменяется в каждом тесте, где он нужен.
        app=SimpleNamespace(requests_client=None),
    )


def create_storage_response(
    file_id: str,
    download_link: str,
) -> SimpleNamespace:
    """Создаёт заглушку успешного ответа Storage."""

    return SimpleNamespace(
        status_code=201,
        json=lambda: {
            "data": [
                {
                    "id": file_id,
                    "download_link": download_link,
                }
            ]
        },
    )


def create_storage_client(
    response: SimpleNamespace | None = None,
    side_effect: Exception | None = None,
) -> AsyncMock:
    """Создаёт заглушку HTTP-клиента приложения.

    Сервис вызывает не сам клиент, а его метод post:
    request.app.requests_client.post(...).

    Поэтому результат ответа задаётся именно для post.
    """

    client = AsyncMock()

    if side_effect is not None:
        client.post.side_effect = side_effect
    elif response is not None:
        client.post.return_value = response

    return client


class AchievementImageTests(unittest.TestCase):
    """Проверки сервиса и HTTP-маршрута загрузки изображений."""

    def setUp(self):
        """Создаём общие идентификаторы и корректный файл изображения."""

        self.file_id = str(uuid4())
        self.download_link = f"https://storage.invalid/{self.file_id}.png"

        self.storage_result = {
            "file_id": self.file_id,
            "download_link": self.download_link,
        }

        self.image_file = create_upload_file()

    def test_oversized_file_never_reaches_storage(self):
        """Файл больше лимита отклоняется до сетевого запроса."""

        oversized_file = create_upload_file(
            filename="large.png",
            size=MAX_IMAGE_SIZE + 1,
        )

        request = create_request()
        storage_client = create_storage_client()

        request.app.requests_client = storage_client

        # Сервис читает реальный файл и выполняет валидацию.
        # Подменяем только получение контекста авторизации.
        with patch.object(settings, "AUTH_ENABLED", True), patch(
            "app.services.achievements.image_service.token_info",
            return_value=SimpleNamespace(project_id=uuid4()),
        ):
            with self.assertRaises(BadRequestException):
                asyncio.run(upload_image(request, oversized_file))

        # Файл отклонён до обращения к Storage.
        storage_client.post.assert_not_awaited()

    def test_unsupported_format_never_reaches_storage(self):
        """Файл неподдерживаемого формата отклоняется до Storage."""

        unsupported_file = create_upload_file(
            filename="archive.zip",
            content_type="application/zip",
        )

        request = create_request()
        storage_client = create_storage_client()

        request.app.requests_client = storage_client

        with patch.object(settings, "AUTH_ENABLED", True), patch(
            "app.services.achievements.image_service.token_info",
            return_value=SimpleNamespace(project_id=uuid4()),
        ):
            with self.assertRaises(BadRequestException):
                asyncio.run(upload_image(request, unsupported_file))

        storage_client.post.assert_not_awaited()

    def test_upload_sends_file_to_storage_with_required_fields(self):
        """Сервис передаёт в Storage файл, токен и идентификатор проекта."""

        request = create_request()

        storage_client = create_storage_client(
            response=create_storage_response(
                self.file_id,
                self.download_link,
            )
        )

        request.app.requests_client = storage_client

        project_id = uuid4()

        with patch.object(settings, "AUTH_ENABLED", True), patch(
            "app.services.achievements.image_service.token_info",
            return_value=SimpleNamespace(project_id=project_id),
        ):
            result = asyncio.run(upload_image(request, self.image_file))

        self.assertEqual(result, self.storage_result)

        storage_client.post.assert_awaited_once()

        call_args = storage_client.post.await_args

        # Проверяем адрес файлового сервиса.
        self.assertEqual(
            call_args.args[0],
            f"{settings.STORAGE_API_URL.rstrip('/')}/file",
        )

        # Проверяем обязательный контекст запроса.
        self.assertEqual(
            call_args.kwargs["headers"]["Project-ID"],
            str(project_id),
        )
        self.assertEqual(
            call_args.kwargs["headers"]["Authorization"],
            "Bearer test-token",
        )

        # Проверяем обязательные поля формы.
        self.assertEqual(
            call_args.kwargs["data"]["access_level"],
            "public",
        )
        self.assertEqual(
            call_args.kwargs["data"]["file_type"],
            "boost_achievement_image",
        )

        # Проверяем, что файл передан под исходным именем.
        uploaded_file = call_args.kwargs["files"]["file"]
        self.assertEqual(uploaded_file[0], "icon.png")
        self.assertEqual(uploaded_file[2], "image/png")

    def test_failed_storage_request_does_not_create_image(self):
        """Сетевая ошибка Storage преобразуется в ошибку зависимости."""

        request = create_request()

        storage_client = create_storage_client(
            side_effect=httpx.ConnectError("Storage недоступен")
        )

        request.app.requests_client = storage_client

        with patch.object(settings, "AUTH_ENABLED", True), patch(
            "app.services.achievements.image_service.token_info",
            return_value=SimpleNamespace(project_id=uuid4()),
        ):
            with self.assertRaises(FailedDependencyException):
                asyncio.run(upload_image(request, self.image_file))

        storage_client.post.assert_awaited_once()

    def test_missing_link_is_not_saved_as_file_id(self):
        """Ответ Storage без ссылки не должен считаться валидным."""

        request = create_request()

        # Storage возвращает 201, но без обязательной ссылки.
        invalid_storage_response = SimpleNamespace(
            status_code=201,
            json=lambda: {
                "data": [
                    {
                        "id": self.file_id,
                        "download_link": None,
                    }
                ]
            },
        )

        storage_client = create_storage_client(
            response=invalid_storage_response
        )

        request.app.requests_client = storage_client

        with patch.object(settings, "AUTH_ENABLED", True), patch(
            "app.services.achievements.image_service.token_info",
            return_value=SimpleNamespace(project_id=uuid4()),
        ):
            with self.assertRaises(FailedDependencyException):
                asyncio.run(upload_image(request, self.image_file))

        storage_client.post.assert_awaited_once()

    def test_http_endpoint_returns_expected_frontend_contract(self):
        """HTTP-ответ использует стандартный конверт приложения."""

        async def run():
            upload_mock = AsyncMock(return_value=self.storage_result)

            # Для HTTP-сценария подменяем upload_image в модуле роутера:
            # основное приложение использует AUTH_ENABLED=false,
            # а здесь проверяется только формат ответа.
            with patch(
                "app.routers.achievement_images.upload_image",
                upload_mock,
            ):
                transport = httpx.ASGITransport(app=app)

                async with httpx.AsyncClient(
                    transport=transport,
                    base_url="http://test",
                ) as client:
                    response = await client.post(
                        "/achievement-images",
                        files={
                            "file": (
                                "icon.png",
                                b"test-image-content",
                                "image/png",
                            )
                        },
                    )

            self.assertEqual(response.status_code, 201, response.text)

            payload = response.json()

            self.assertEqual(payload["detail"]["code"], "OK")
            self.assertEqual(
                payload["detail"]["message"],
                "Изображение достижения успешно загружено",
            )
            self.assertEqual(
                payload["data"],
                [
                    {
                        "file_id": self.file_id,
                        "download_link": self.download_link,
                    }
                ],
            )
            self.assertEqual(payload["info"]["count"], 1)
            self.assertIn("api_version", payload["info"])

            self.assertNotIn("file_id", payload)
            self.assertNotIn("download_link", payload)

            upload_mock.assert_awaited_once()
            self.assertEqual(
                upload_mock.await_args.args[1].filename,
                "icon.png",
            )

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
