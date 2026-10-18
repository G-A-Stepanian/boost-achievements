"""Документация Swagger не меняет контракт методов API."""

import unittest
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
