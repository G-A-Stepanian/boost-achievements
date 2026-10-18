"""Документация Swagger не меняет контракт методов API."""

import asyncio
import unittest

import httpx
from copy import deepcopy

from fastapi.openapi.utils import get_openapi

from app.main import app


class OpenApiDocumentationTests(unittest.TestCase):
    def test_documentation_does_not_change_contract(self):
        original = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
        )
        documented = deepcopy(app.openapi())

        for schema in (original, documented):
            schema["info"].pop("description", None)
            for methods in schema["paths"].values():
                for operation in methods.values():
                    operation.pop("summary", None)
                    operation.pop("description", None)
            for definition in schema["components"]["schemas"].values():
                definition.pop("description", None)
                definition.pop("example", None)
                for property_schema in definition.get("properties", {}).values():
                    property_schema.pop("description", None)

        self.assertEqual(original, documented)

    def test_info_hidden_from_swagger_but_route_still_available(self):
        schema = app.openapi()
        self.assertNotIn("/info", schema["paths"])
        self.assertIn("/health", schema["paths"])

        async def get_info():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                return await client.get("/info")

        response = asyncio.run(get_info())
        self.assertEqual(response.status_code, 200)
        self.assertIn("service", response.json())

    def test_examples_and_descriptions_are_visible(self):
        schema = app.openapi()
        self.assertEqual(
            schema["paths"]["/achievements"]["post"]["summary"],
            "Создать ачивку",
        )
        self.assertIn("data", schema["components"]["schemas"]["AchievementCreateRequest"]["properties"])
        self.assertIn("description", schema["components"]["schemas"]["AchievementCreateRequest"]["example"]["data"])


if __name__ == "__main__":
    unittest.main()
