"""Изолированные проверки общих параметров пагинации.

Используется небольшое тестовое FastAPI-приложение.
Production-приложение, авторизация, Registry и lifespan
не запускаются. Рабочий .env не изменяется.

Эти тесты проверяют только HTTP-зависимость PaginationParams.
Публичные ответы каталога и истории проверяются отдельно
при подключении зависимости к соответствующим роутерам.
"""

import unittest
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI

from app.schemas.base.pagination_schemas import PaginationParams


def make_test_app() -> FastAPI:
    """Создать приложение для проверки реального разбора query-параметров.

    Тестовый endpoint возвращает внутренние вычисления исключительно
    для утверждений теста. Это не образец публичного ответа BOOST.
    """

    app = FastAPI()

    @app.get("/pagination")
    async def read_pagination(
        pagination: Annotated[
            PaginationParams,
            Depends(PaginationParams),
        ],
    ) -> dict[str, int]:
        """Вернуть значения, полученные через HTTP-зависимость."""

        return {
            "page": pagination.page,
            "per_page": pagination.per_page,
            "limit": pagination.limit,
            "offset": pagination.offset,
        }

    return app


class PaginationParamsTests(unittest.IsolatedAsyncioTestCase):
    """Проверить значения по умолчанию, вычисления и HTTP-валидацию."""

    def setUp(self) -> None:
        """Создать независимое приложение для каждого теста."""

        self.app = make_test_app()

    async def get_page(
        self,
        params: dict[str, str | int] | None = None,
    ) -> httpx.Response:
        """Вызвать тестовый endpoint без внешнего сетевого соединения."""

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://test",
        ) as client:
            return await client.get(
                "/pagination",
                params=params,
            )

    async def test_defaults(self) -> None:
        """Без параметров запрашивается первая страница по 50 записей."""

        response = await self.get_page()

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json(),
            {
                "page": 1,
                "per_page": 50,
                "limit": 50,
                "offset": 0,
            },
        )

    async def test_explicit_page_and_size(self) -> None:
        """Третья страница по 20 записей начинается со смещения 40."""

        response = await self.get_page(
            {
                "page": 3,
                "per_page": 20,
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json(),
            {
                "page": 3,
                "per_page": 20,
                "limit": 20,
                "offset": 40,
            },
        )

    async def test_page_only_keeps_default_size(self) -> None:
        """Передача номера страницы не меняет размер по умолчанию."""

        response = await self.get_page({"page": 2})

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json(),
            {
                "page": 2,
                "per_page": 50,
                "limit": 50,
                "offset": 50,
            },
        )

    async def test_size_only_keeps_first_page(self) -> None:
        """Передача размера без номера означает первую страницу."""

        response = await self.get_page({"per_page": 7})

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json(),
            {
                "page": 1,
                "per_page": 7,
                "limit": 7,
                "offset": 0,
            },
        )

    async def test_minimum_values(self) -> None:
        """Страница из одной записи является допустимой."""

        response = await self.get_page(
            {
                "page": 1,
                "per_page": 1,
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json(),
            {
                "page": 1,
                "per_page": 1,
                "limit": 1,
                "offset": 0,
            },
        )

    async def test_size_above_fifty_is_not_artificially_limited(
        self,
    ) -> None:
        """Не сохранять прежний верхний предел 50 без согласования."""

        response = await self.get_page(
            {
                "page": 2,
                "per_page": 100,
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json(),
            {
                "page": 2,
                "per_page": 100,
                "limit": 100,
                "offset": 100,
            },
        )

    async def test_invalid_queries_are_rejected(self) -> None:
        """Отклонить неверные значения до выполнения обработчика.

        В этом изолированном приложении не подключены обработчики
        ошибок BOOST. Поэтому проверяется стандартный HTTP 422
        FastAPI, а не публичный код ошибки production-приложения.
        """

        invalid_values = (
            0,
            -1,
            "bad",
            "",
            "null",
            "true",
            "1.5",
        )

        for field in ("page", "per_page"):
            for value in invalid_values:
                with self.subTest(field=field, value=value):
                    response = await self.get_page({field: value})

                    self.assertEqual(
                        response.status_code,
                        422,
                        response.text,
                    )

                    locations = [
                        error["loc"]
                        for error in response.json()["detail"]
                    ]
                    self.assertIn(
                        ["query", field],
                        locations,
                    )

    def test_openapi_describes_only_public_parameters(self) -> None:
        """Опубликовать page/per_page без внутренних limit/offset."""

        operation = self.app.openapi()["paths"]["/pagination"]["get"]
        parameters = {
            item["name"]: item
            for item in operation["parameters"]
            if item["in"] == "query"
        }

        self.assertEqual(
            set(parameters),
            {"page", "per_page"},
        )

        for name, expected_default in (
            ("page", 1),
            ("per_page", 50),
        ):
            with self.subTest(parameter=name):
                parameter = parameters[name]
                schema = parameter["schema"]

                self.assertFalse(parameter["required"])
                self.assertEqual(schema["type"], "integer")
                self.assertEqual(schema["minimum"], 1)
                self.assertEqual(schema["default"], expected_default)
                self.assertNotIn("maximum", schema)


if __name__ == "__main__":
    unittest.main()
