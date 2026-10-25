"""Проверки отсутствия исходного ввода в ошибках валидации."""

import unittest

import httpx
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel

from app.exception_handlers import register_exception_handlers


class ValidationPrivacyPayload(BaseModel):
    count: int


class ValidationErrorPrivacyTests(unittest.IsolatedAsyncioTestCase):
    """Проверяет безопасный HTTP-контракт ошибок валидации."""

    def setUp(self):
        self.app = FastAPI()
        register_exception_handlers(self.app)

        self.secret = "private-value-do-not-echo"

        @self.app.post("/validate")
        async def validate(payload: ValidationPrivacyPayload):
            return {"count": payload.count}

        @self.app.get("/custom-error")
        async def custom_error():
            raise RequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ("body", "password"),
                        "msg": f"Invalid value: {self.secret}",
                        "input": self.secret,
                    },
                ],
            )

        @self.app.get("/empty-error")
        async def empty_error():
            raise RequestValidationError([])

    async def send(self, method, path, **kwargs):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://test",
        ) as client:
            return await client.request(method, path, **kwargs)

    def assert_safe_validation_response(self, response):
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(
            response.json(),
            {
                "detail": {
                    "code": "BAD_REQUEST",
                    "message": (
                        "Ошибка форматного контроля входных данных"
                    ),
                },
            },
        )
        self.assertNotIn(self.secret, response.text)

    async def test_invalid_body_does_not_echo_input(self):
        response = await self.send(
            "POST",
            "/validate",
            json={"count": self.secret},
        )

        self.assert_safe_validation_response(response)

    async def test_custom_error_does_not_echo_message_or_input(self):
        response = await self.send("GET", "/custom-error")

        self.assert_safe_validation_response(response)

    async def test_empty_errors_remain_safe(self):
        response = await self.send("GET", "/empty-error")

        self.assert_safe_validation_response(response)

    async def test_valid_body_is_not_affected(self):
        response = await self.send(
            "POST",
            "/validate",
            json={"count": 3},
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"count": 3})


if __name__ == "__main__":
    unittest.main()
