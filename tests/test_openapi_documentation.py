"""Проверки документации единого HTTP API.

Разрешённые дополнения:
- описания и примеры;
- BearerAuth бизнес-операций;
- JSON и multipart двух операций записи;
- явная регистрация их моделей.

Отмена выдачи должна отсутствовать в реальных маршрутах и OpenAPI.
Остальные параметры, ответы и модели сравниваются с FastAPI.
"""

import asyncio
import json
import unittest
from copy import deepcopy

import httpx
from fastapi.openapi.utils import get_openapi

from app.main import app
from app.schemas.achievement import (
    AchievementCreateRequest,
    AchievementPatch,
)


# Ожидания задаются независимо от модуля документации.
# После удаления отмены остаются семь бизнес-операций.
PROTECTED_OPERATIONS = (
    ("get", "/achievements"),
    ("post", "/achievements"),
    ("get", "/achievements/{achievement_id}"),
    ("patch", "/achievements/{achievement_id}"),
    ("delete", "/achievements/{achievement_id}"),
    ("get", "/achievement-awards"),
    ("post", "/achievement-awards"),
)

WRITE_OPERATIONS = (
    ("post", "/achievements", AchievementCreateRequest),
    ("patch", "/achievements/{achievement_id}", AchievementPatch),
)

REMOVED_IMAGE_PATHS = (
    "/achievement-images",
    "/achievements/{achievement_id}/image",
    "/achievements/with-image",
    "/achievements/{achievement_id}/with-image",
)

# Это отрицательное ожидание: путь не должен существовать.
REMOVED_AWARD_PATH = "/achievement-awards/{award_id}"

HTTP_METHODS = {
    "get",
    "post",
    "put",
    "patch",
    "delete",
    "head",
    "options",
    "trace",
}


class OpenApiDocumentationTests(unittest.TestCase):
    """Проверить документацию без ослабления действующих контрактов."""

    def assert_write_contract(self, schema):
        """Проверить оба транспорта и соответствие примеров моделям.

        Проверка выполняется до нормализации общей схемы,
        чтобы последующее сравнение не скрывало ошибки requestBody.
        """

        schemas = schema["components"]["schemas"]

        for method, path, model in WRITE_OPERATIONS:
            with self.subTest(method=method, path=path):
                operation = schema["paths"][path][method]
                body = operation["requestBody"]

                self.assertIs(body["required"], True)
                self.assertEqual(
                    set(body["content"]),
                    {"application/json", "multipart/form-data"},
                )

                json_body = body["content"]["application/json"]
                self.assertEqual(
                    json_body["schema"],
                    {
                        "$ref": (
                            "#/components/schemas/"
                            f"{model.__name__}"
                        ),
                    },
                )

                model.model_validate(json_body["example"])

                actual_model = deepcopy(schemas[model.__name__])
                model.model_validate(actual_model.pop("example"))

                expected_model = model.model_json_schema(
                    ref_template="#/components/schemas/{model}",
                )
                definitions = expected_model.pop("$defs", {})

                self.assertEqual(actual_model, expected_model)

                for name, definition in definitions.items():
                    self.assertEqual(schemas[name], definition)

                multipart = body["content"][
                    "multipart/form-data"
                ]["schema"]

                self.assertEqual(multipart["type"], "object")
                self.assertEqual(
                    set(multipart["required"]),
                    {"payload", "file"},
                )
                self.assertIs(
                    multipart["additionalProperties"],
                    False,
                )

                properties = multipart["properties"]
                self.assertEqual(
                    set(properties),
                    {"payload", "file"},
                )
                self.assertEqual(
                    properties["payload"]["type"],
                    "string",
                )
                self.assertEqual(properties["file"]["type"], "string")
                self.assertEqual(
                    properties["file"]["format"],
                    "binary",
                )

                payload = json.loads(
                    properties["payload"]["example"],
                )
                model.model_validate(payload)

                self.assertNotIn(
                    "image_url",
                    payload.get("data", {}),
                )

    def test_documentation_does_not_change_contract(self):
        """Сравнить схемы после проверки разрешённых дополнений."""

        original = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
        )
        documented = deepcopy(app.openapi())

        self.assert_write_contract(documented)

        documented_schemes = documented["components"].get(
            "securitySchemes",
            {},
        )
        self.assertIn("BearerAuth", documented_schemes)

        bearer_schema = documented_schemes.pop("BearerAuth")
        bearer_schema.pop("description", None)

        self.assertEqual(
            bearer_schema,
            {
                "type": "http",
                "scheme": "bearer",
                "bearerFormat": "JWT",
            },
        )

        if (
            not documented_schemes
            and "securitySchemes" not in original["components"]
        ):
            documented["components"].pop("securitySchemes", None)

        for method, path in PROTECTED_OPERATIONS:
            original_operation = original["paths"][path][method]
            documented_operation = documented["paths"][path][method]

            original_security = deepcopy(
                original_operation.get("security", []),
            )
            expected_security = deepcopy(original_security)
            requirement = {"BearerAuth": []}

            if requirement not in expected_security:
                expected_security.append(requirement)

            self.assertEqual(
                documented_operation.get("security"),
                expected_security,
                msg=(
                    "Некорректная авторизация: "
                    f"{method.upper()} {path}"
                ),
            )

            if "security" in original_operation:
                documented_operation["security"] = original_security
            else:
                documented_operation.pop("security", None)

        # Нормализуем только явно проверенные дополнения requestBody.
        for method, path, model in WRITE_OPERATIONS:
            original_operation = original["paths"][path][method]
            documented_operation = documented["paths"][path][method]

            if "requestBody" in original_operation:
                documented_operation["requestBody"] = deepcopy(
                    original_operation["requestBody"],
                )
            else:
                documented_operation.pop("requestBody", None)

            expected_model = model.model_json_schema(
                ref_template="#/components/schemas/{model}",
            )
            added_names = {
                model.__name__,
                *expected_model.get("$defs", {}),
            }

            for name in added_names:
                if name not in original["components"]["schemas"]:
                    documented["components"]["schemas"].pop(
                        name,
                        None,
                    )

        # Текстовые дополнения исключаются из сравнения.
        # Ответы, параметры и остальные модели не исключаются.
        for schema in (original, documented):
            schema["info"].pop("description", None)

            for path_item in schema["paths"].values():
                for method, operation in path_item.items():
                    if method not in HTTP_METHODS:
                        continue

                    operation.pop("summary", None)
                    operation.pop("description", None)

            for definition in schema["components"]["schemas"].values():
                definition.pop("description", None)
                definition.pop("example", None)

                for property_schema in definition.get(
                    "properties",
                    {},
                ).values():
                    property_schema.pop("description", None)

        self.assertEqual(original, documented)

    def test_bearer_authorization_is_documented(self):
        """Проверить BearerAuth семи оставшихся бизнес-операций."""

        schema = app.openapi()
        bearer = schema["components"]["securitySchemes"]["BearerAuth"]

        self.assertEqual(bearer["type"], "http")
        self.assertEqual(bearer["scheme"], "bearer")
        self.assertEqual(bearer["bearerFormat"], "JWT")

        for method, path in PROTECTED_OPERATIONS:
            with self.subTest(method=method, path=path):
                security = schema["paths"][path][method].get(
                    "security",
                    [],
                )
                self.assertIn({"BearerAuth": []}, security)
                self.assertNotIn({}, security)

    def test_project_id_is_required_for_business_operations(self):
        """Project-ID остаётся обязательным UUID без дублирования."""

        schema = app.openapi()

        for method, path in PROTECTED_OPERATIONS:
            with self.subTest(method=method, path=path):
                operation = schema["paths"][path][method]
                headers = [
                    parameter
                    for parameter in operation.get("parameters", [])
                    if parameter.get("in") == "header"
                    and parameter.get("name", "").lower() == "project-id"
                ]

                self.assertEqual(len(headers), 1)
                self.assertEqual(headers[0]["name"], "Project-ID")
                self.assertIs(headers[0].get("required"), True)
                self.assertEqual(
                    headers[0]["schema"]["type"],
                    "string",
                )
                self.assertEqual(
                    headers[0]["schema"]["format"],
                    "uuid",
                )

    def test_health_does_not_require_authorization_or_project(self):
        """Служебная проверка доступности остаётся открытой."""

        schema = app.openapi()
        operation = schema["paths"]["/health"]["get"]

        self.assertFalse(schema.get("security"))
        self.assertFalse(operation.get("security"))

        headers = [
            parameter
            for parameter in operation.get("parameters", [])
            if parameter.get("in") == "header"
            and parameter.get("name", "").lower() == "project-id"
        ]
        self.assertEqual(headers, [])

    def test_info_hidden_from_swagger_but_route_still_available(self):
        """Скрытие /info из документации не удаляет обработчик."""

        schema = app.openapi()
        self.assertNotIn("/info", schema["paths"])
        self.assertIn("/health", schema["paths"])

        async def get_info():
            """Выполнить запрос без запуска внешнего сервера."""

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                return await client.get("/info")

        response = asyncio.run(get_info())

        self.assertEqual(response.status_code, 200)
        self.assertIn("service", response.json())

    def test_examples_and_descriptions_are_visible(self):
        """Проверить название операции и пример бизнес-данных."""

        schema = app.openapi()

        self.assertEqual(
            schema["paths"]["/achievements"]["post"]["summary"],
            "Создать ачивку",
        )

        create_schema = schema["components"]["schemas"][
            "AchievementCreateRequest"
        ]
        self.assertIn("data", create_schema["properties"])
        self.assertIn(
            "description",
            create_schema["example"]["data"],
        )

    def test_image_operations_are_absent_from_openapi(self):
        """Старые файловые пути и модели не публикуются."""

        schema = app.openapi()

        for path in REMOVED_IMAGE_PATHS:
            with self.subTest(path=path):
                self.assertNotIn(path, schema["paths"])

        schemas = schema["components"]["schemas"]

        for name in ("ImageUploadData", "ImageUploadResponse"):
            with self.subTest(model=name):
                self.assertNotIn(name, schemas)

    def test_image_operations_are_not_registered(self):
        """Старые файловые пути отсутствуют в реальных маршрутах."""

        registered_paths = {
            getattr(route, "path", None)
            for route in app.routes
        }

        for path in REMOVED_IMAGE_PATHS:
            with self.subTest(path=path):
                self.assertNotIn(path, registered_paths)

    def test_award_cancellation_is_absent_from_openapi(self):
        """Отмена не должна возвращаться в опубликованный контракт."""

        schema = app.openapi()

        self.assertNotIn(
            REMOVED_AWARD_PATH,
            schema["paths"],
        )
        self.assertEqual(
            set(schema["paths"]["/achievement-awards"])
            & HTTP_METHODS,
            {"get", "post"},
        )

    def test_award_cancellation_is_not_registered(self):
        """Отмена отсутствует не только в Swagger, но и в роутере."""

        registered_paths = {
            getattr(route, "path", None)
            for route in app.routes
        }

        self.assertNotIn(
            REMOVED_AWARD_PATH,
            registered_paths,
        )

    def test_image_url_workflow_is_documented(self):
        """Сохранить JSON со ссылкой и существующий multipart."""

        schema = app.openapi()
        self.assert_write_contract(schema)

        for method, path, model in WRITE_OPERATIONS:
            with self.subTest(method=method, path=path):
                operation = schema["paths"][path][method]

                self.assertIn(
                    "data.image_url",
                    operation.get("description", ""),
                )

                example = operation["requestBody"]["content"][
                    "application/json"
                ]["example"]

                image_url = example["data"]["image_url"]
                self.assertIsInstance(image_url, str)
                self.assertTrue(image_url)
                self.assertNotIn(
                    "image_file_id",
                    example["data"],
                )

                model_example = schema["components"]["schemas"][
                    model.__name__
                ]["example"]
                self.assertEqual(model_example, example)


if __name__ == "__main__":
    unittest.main()
