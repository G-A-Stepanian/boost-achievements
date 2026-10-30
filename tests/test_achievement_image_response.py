"""Проверки стандартного ответа загрузки изображения.

Модуль дополняет существующие тесты загрузки, а не заменяет их.

Для запуска используем AUTH_ENABLED=false:
здесь проверяется формат ответа, а не механизм авторизации.
Функция обращения к файловому сервису подменяется AsyncMock.
"""

import asyncio
import importlib
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from pydantic import ValidationError

from app.schemas.achievement_image import ImageUploadData, ImageUploadResponse
from app.schemas.base.response_schemas import (
    ResponseDetail,
    ResponseInfo,
    SuccessfulResponse,
)


# Импортируем именно модуль роутера, чтобы подменять upload_image
# там, где обработчик действительно обращается к этой функции.
image_router_module = importlib.import_module(
    "app.routers.achievement_images"
)


class ImageUploadResponseSchemaTests(unittest.TestCase):
    """Проверки моделей без сетевых запросов."""

    def test_response_reuses_standard_envelope(self):
        """Ответ наследует общий конверт и содержит типизированный список."""

        image = ImageUploadData(
            file_id="test-file-id",
            download_link="https://storage.example.invalid/image.png",
        )

        response = ImageUploadResponse(
            detail=ResponseDetail(
                code="OK",
                message="Изображение достижения успешно загружено",
            ),
            data=[image],
            info=ResponseInfo(count=1),
        )

        self.assertIsInstance(response, SuccessfulResponse)

        payload = response.model_dump(mode="json", exclude_none=True)

        self.assertEqual(set(payload), {"detail", "data", "info"})
        self.assertEqual(payload["detail"]["code"], "OK")
        self.assertEqual(
            payload["detail"]["message"],
            "Изображение достижения успешно загружено",
        )
        self.assertEqual(
            payload["data"],
            [
                {
                    "file_id": "test-file-id",
                    "download_link": (
                        "https://storage.example.invalid/image.png"
                    ),
                }
            ],
        )
        self.assertEqual(payload["info"]["count"], 1)

        # Версия берётся из базовой модели, а не дублируется в роутере.
        self.assertEqual(
            payload["info"]["api_version"],
            ResponseInfo().api_version,
        )

        # Параметры пагинации не относятся к загрузке одного файла.
        self.assertNotIn("page", payload["info"])
        self.assertNotIn("page_size", payload["info"])
        self.assertNotIn("total", payload["info"])

    def test_data_must_be_a_list(self):
        """Одиночный словарь не должен подменять список результатов."""

        with self.assertRaises(ValidationError):
            ImageUploadResponse(
                detail=ResponseDetail(
                    code="OK",
                    message="Изображение достижения успешно загружено",
                ),
                data={
                    "file_id": "test-file-id",
                    "download_link": (
                        "https://storage.example.invalid/image.png"
                    ),
                },
                info=ResponseInfo(count=1),
            )

    def test_image_data_requires_both_fields(self):
        """В полезной нагрузке обязательны идентификатор и ссылка."""

        invalid_payloads = (
            {"file_id": "test-file-id"},
            {
                "download_link": (
                    "https://storage.example.invalid/image.png"
                ),
            },
        )

        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(ValidationError):
                    ImageUploadData.model_validate(payload)


class ImageUploadResponseHttpTests(unittest.TestCase):
    """Проверки HTTP-контракта с подменённым файловым сервисом."""

    def setUp(self):
        # Не используем основное приложение и его lifespan:
        # для проверки роутера не нужны реальные внешние зависимости.
        self.app = FastAPI()
        self.app.include_router(image_router_module.router)

    def test_endpoint_returns_created_with_standard_envelope(self):
        """Маршрут сохраняет статус 201 и возвращает новый конверт."""

        async def run_scenario():
            storage_result = {
                "file_id": "test-file-id",
                "download_link": (
                    "https://storage.example.invalid/image.png"
                ),
            }

            upload_mock = AsyncMock(return_value=storage_result)

            with patch.object(
                image_router_module,
                "upload_image",
                upload_mock,
            ):
                transport = httpx.ASGITransport(app=self.app)

                async with httpx.AsyncClient(
                    transport=transport,
                    base_url="http://test",
                ) as client:
                    response = await client.post(
                        "/achievement-images",
                        files={
                            "file": (
                                "image.png",
                                b"test-image-content",
                                "image/png",
                            )
                        },
                    )

            self.assertEqual(response.status_code, 201, response.text)

            payload = response.json()

            self.assertEqual(set(payload), {"detail", "data", "info"})
            self.assertEqual(payload["detail"]["code"], "OK")
            self.assertEqual(
                payload["detail"]["message"],
                "Изображение достижения успешно загружено",
            )
            self.assertEqual(payload["data"], [storage_result])
            self.assertEqual(payload["info"]["count"], 1)
            self.assertEqual(
                payload["info"]["api_version"],
                ResponseInfo().api_version,
            )

            # Старые поля больше не находятся в корне ответа.
            self.assertNotIn("file_id", payload)
            self.assertNotIn("download_link", payload)

            # Проверяем, что роутер по-прежнему вызывает сервис один раз.
            upload_mock.assert_awaited_once()

            # Роутер должен передавать загруженный файл сервису,
            # а не выполнять загрузку или чтение файла самостоятельно.
            call_args = upload_mock.await_args.args
            self.assertEqual(len(call_args), 2)
            self.assertEqual(call_args[1].filename, "image.png")

        asyncio.run(run_scenario())

    def test_openapi_describes_standard_response(self):
        """OpenAPI публикует конверт, а data описывает как массив."""

        schema = self.app.openapi()

        operation = schema["paths"]["/achievement-images"]["post"]
        response_schema = operation["responses"]["201"]["content"][
            "application/json"
        ]["schema"]

        response_model_name = response_schema["$ref"].rsplit("/", 1)[-1]
        model_schema = schema["components"]["schemas"][
            response_model_name
        ]

        properties = model_schema["properties"]

        self.assertIn("detail", properties)
        self.assertIn("data", properties)
        self.assertIn("info", properties)
        self.assertEqual(properties["data"]["type"], "array")

        # Проверяем не только наличие data, но и схему его элементов.
        item_reference = properties["data"]["items"]["$ref"]
        item_model_name = item_reference.rsplit("/", 1)[-1]
        item_schema = schema["components"]["schemas"][item_model_name]

        self.assertEqual(
            set(item_schema["required"]),
            {"file_id", "download_link"},
        )


if __name__ == "__main__":
    unittest.main()
