"""Проверки загрузки без отправки файлов в реальный Storage."""

import asyncio
import io

import httpx
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import UploadFile

from app.main import app
from app.services.achievements.image_service import MAX_IMAGE_SIZE, upload_image
from app.exceptions.main_exceptions import BadRequestException, FailedDependencyException


class AchievementImageTests(unittest.TestCase):
    def setUp(self):
        self.project_id = uuid4()
        self.client = SimpleNamespace(post=AsyncMock())
        self.request = SimpleNamespace(
            headers={"authorization": "Bearer test-token"},
            app=SimpleNamespace(requests_client=self.client),
        )

    def call(self, data=b"image", content_type="image/png"):
        file = UploadFile(filename="icon.png", file=io.BytesIO(data))
        file.headers = {"content-type": content_type}
        with (
            patch("app.services.achievements.image_service.settings.AUTH_ENABLED", True),
            patch("app.services.achievements.image_service.token_info", return_value=SimpleNamespace(project_id=self.project_id)),
        ):
            return asyncio.run(upload_image(self.request, file))

    def test_http_endpoint_returns_expected_frontend_contract(self):
        async def run():
            with patch("app.routers.achievement_images.upload_image", new_callable=AsyncMock) as upload:
                upload.return_value = {
                    "file_id": str(uuid4()),
                    "download_link": "https://storage.invalid/icon.png",
                }
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://testserver",
                ) as client:
                    response = await client.post(
                        "/achievement-images",
                        files={"file": ("icon.png", b"image", "image/png")},
                    )
                self.assertEqual(response.status_code, 201)
                self.assertEqual(response.json(), upload.return_value)
                upload.assert_awaited_once()

        asyncio.run(run())

    def test_upload_sends_file_to_storage_with_required_fields(self):
        self.client.post.return_value = SimpleNamespace(
            status_code=201,
            json=lambda: {"data": [{"id": str(uuid4()), "download_link": "https://storage.invalid/icon.png"}]},
        )
        result = self.call()
        self.assertEqual(result["download_link"], "https://storage.invalid/icon.png")
        self.client.post.assert_awaited_once()
        kwargs = self.client.post.call_args.kwargs
        self.assertEqual(kwargs["headers"]["Project-ID"], str(self.project_id))
        self.assertEqual(kwargs["data"]["access_level"], "public")
        self.assertEqual(kwargs["files"]["file"][1], b"image")

    def test_oversized_file_never_reaches_storage(self):
        with self.assertRaises(BadRequestException):
            self.call(b"x" * (MAX_IMAGE_SIZE + 1))
        self.client.post.assert_not_called()

    def test_unsupported_format_never_reaches_storage(self):
        with self.assertRaises(BadRequestException):
            self.call(content_type="application/pdf")
        self.client.post.assert_not_called()

    def test_missing_link_is_not_saved_as_file_id(self):
        self.client.post.return_value = SimpleNamespace(
            status_code=201,
            json=lambda: {"data": [{"id": str(uuid4()), "download_link": None}]},
        )
        with self.assertRaises(FailedDependencyException):
            self.call()

    def test_failed_storage_request_does_not_create_image(self):
        self.client.post.return_value = SimpleNamespace(status_code=403)
        with self.assertRaises(FailedDependencyException):
            self.call()


if __name__ == "__main__":
    unittest.main()
