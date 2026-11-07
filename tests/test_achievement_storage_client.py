"""Изолированные проверки загрузки изображения в Storage.

Все запросы перехватывает httpx.MockTransport.
Тесты не обращаются к настоящему Storage и не создают внешних файлов.
"""

import unittest
from uuid import UUID

import httpx
from starlette.requests import Request

from app.services.achievements.storage_client import (
    AchievementStorageClient,
    StorageUploadError,
)


PROJECT_ID = UUID("11111111-1111-4111-8111-111111111111")
FILE_ID = UUID("22222222-2222-4222-8222-222222222222")
DOWNLOAD_LINK = "https://files.example.test/image.png"


def make_request() -> Request:
    """Создать HTTP-контекст с заведомо тестовым токеном."""

    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/achievements",
            "headers": [
                (b"authorization", b"Bearer test-token"),
                (b"project-id", str(PROJECT_ID).encode()),
            ],
        }
    )
    request.state.session_id = "test-session"
    return request


class AchievementStorageClientTests(unittest.IsolatedAsyncioTestCase):
    """Проверить контракт загрузки и безопасную классификацию ошибок."""

    async def upload_with_handler(self, handler):
        """Выполнить загрузку только через тестовый транспорт."""

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
        ) as http_client:
            client = AchievementStorageClient(
                "https://storage.example.test",
                client=http_client,
            )
            return await client.upload(
                make_request(),
                project_id=PROJECT_ID,
                content=b"checked-image-content",
                content_type="image/png",
            )

    async def test_upload_forwards_context_and_returns_link(self):
        """Передать токен, проект, корреляцию и multipart-поля."""

        def handler(request):
            self.assertEqual(request.method, "POST")
            self.assertEqual(
                str(request.url),
                "https://storage.example.test/file",
            )
            self.assertEqual(
                request.headers["Authorization"],
                "Bearer test-token",
            )
            self.assertEqual(
                request.headers["Project-ID"],
                str(PROJECT_ID),
            )
            self.assertEqual(
                request.headers["X-Session-ID"],
                "test-session",
            )
            self.assertTrue(
                request.headers["Content-Type"].startswith(
                    "multipart/form-data; boundary="
                )
            )

            body = request.content
            self.assertIn(b'name="access_level"', body)
            self.assertIn(b"corporate", body)
            self.assertIn(b'name="file"', body)
            self.assertIn(b"checked-image-content", body)
            self.assertIn(b"Content-Type: image/png", body)

            return httpx.Response(
                201,
                json={
                    "data": [
                        {
                            "id": str(FILE_ID),
                            "download_link": DOWNLOAD_LINK,
                        }
                    ]
                },
            )

        result = await self.upload_with_handler(handler)

        self.assertEqual(result.file_id, FILE_ID)
        self.assertEqual(result.download_link, DOWNLOAD_LINK)

    async def test_missing_link_preserves_file_id(self):
        """Сохранить ID для компенсации при отсутствии ссылки."""

        for item in (
            {"id": str(FILE_ID)},
            {"id": str(FILE_ID), "download_link": None},
            {"id": str(FILE_ID), "download_link": ""},
        ):
            with self.subTest(item=item):
                with self.assertRaises(StorageUploadError) as caught:
                    await self.upload_with_handler(
                        lambda request: httpx.Response(
                            201,
                            json={"data": [item]},
                        )
                    )

                error = caught.exception
                self.assertEqual(
                    error.code,
                    "STORAGE_DOWNLOAD_LINK_MISSING",
                )
                self.assertEqual(error.file_id, FILE_ID)
                self.assertFalse(error.outcome_unknown)

    async def test_invalid_link_is_rejected(self):
        """Не принимать неподходящий URL даже при успешной загрузке."""

        for link in (
            "/relative/image.png",
            "javascript:alert(1)",
            "https://user:secret@files.example.test/image.png",
        ):
            with self.subTest(link=link):
                with self.assertRaises(StorageUploadError) as caught:
                    await self.upload_with_handler(
                        lambda request: httpx.Response(
                            201,
                            json={
                                "data": [
                                    {
                                        "id": str(FILE_ID),
                                        "download_link": link,
                                    }
                                ]
                            },
                        )
                    )

                self.assertEqual(
                    caught.exception.code,
                    "STORAGE_DOWNLOAD_LINK_INVALID",
                )
                self.assertEqual(caught.exception.file_id, FILE_ID)

    async def test_invalid_success_body_has_unknown_outcome(self):
        """Некорректный ответ 201 не означает, что файл не создан."""

        for payload in (
            None,
            {},
            {"data": []},
            {"data": [{"id": "invalid"}]},
            {"data": [{}, {}]},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(StorageUploadError) as caught:
                    await self.upload_with_handler(
                        lambda request: httpx.Response(
                            201,
                            json=payload,
                        )
                    )

                self.assertEqual(
                    caught.exception.code,
                    "STORAGE_INVALID_UPLOAD_RESPONSE",
                )
                self.assertTrue(caught.exception.outcome_unknown)

    async def test_invalid_json_has_unknown_outcome(self):
        """Обработать успешный статус с невалидным JSON."""

        with self.assertRaises(StorageUploadError) as caught:
            await self.upload_with_handler(
                lambda request: httpx.Response(
                    201,
                    content=b"not-json",
                )
            )

        self.assertTrue(caught.exception.outcome_unknown)

    async def test_http_errors_are_classified_without_body_leak(self):
        """Не включать upstream-текст и секреты в исключения."""

        for status_code, unknown in (
            (403, False),
            (422, False),
            (408, True),
            (500, True),
            (502, True),
            (307, True),
        ):
            with self.subTest(status_code=status_code):
                with self.assertRaises(StorageUploadError) as caught:
                    await self.upload_with_handler(
                        lambda request: httpx.Response(
                            status_code,
                            json={"secret": "must-not-leak"},
                        )
                    )

                error = caught.exception
                self.assertEqual(error.outcome_unknown, unknown)
                self.assertEqual(error.upstream_status, status_code)
                self.assertNotIn("must-not-leak", str(error))
                self.assertNotIn("test-token", str(error))

    async def test_timeout_does_not_retry(self):
        """При таймауте сделать ровно одну попытку загрузки."""

        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            raise httpx.ReadTimeout(
                "sensitive-transport-details",
                request=request,
            )

        with self.assertRaises(StorageUploadError) as caught:
            await self.upload_with_handler(handler)

        self.assertEqual(calls, 1)
        self.assertTrue(caught.exception.outcome_unknown)
        self.assertNotIn(
            "sensitive-transport-details",
            str(caught.exception),
        )

    async def test_redirect_is_not_followed(self):
        """Не передавать токен по адресу перенаправления."""

        calls = []

        def handler(request):
            calls.append(str(request.url))
            return httpx.Response(
                307,
                headers={
                    "Location": "https://other.example.test/file",
                },
            )

        with self.assertRaises(StorageUploadError):
            await self.upload_with_handler(handler)

        self.assertEqual(
            calls,
            ["https://storage.example.test/file"],
        )


if __name__ == "__main__":
    unittest.main()
