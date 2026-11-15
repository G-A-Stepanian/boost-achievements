"""Проверки документации JSON API ачивок.

Разрешённые дополнения к стандартной схеме FastAPI:
- описания и примеры;
- BearerAuth бизнес-операций;
- JSON-тела двух операций записи;
- явная регистрация их входных моделей.

Создание и изменение принимают только application/json.
Изображение передаётся готовой ссылкой в data.image_url.

Файловые операции и отмена выдачи должны отсутствовать
в реальных маршрутах приложения и в OpenAPI.

Остальные параметры, ответы и модели сравниваются
с исходной схемой FastAPI без исключения из проверки.
"""

import asyncio
import unittest
from copy import deepcopy

import httpx
from fastapi.openapi.utils import get_openapi

from app.main import app
from app.schemas.achievement import (
    AchievementCreateRequest,
    AchievementPatch,
)


# Ожидания задаются независимо от app.openapi_docs.
# Изменение генератора документации не должно автоматически
# менять ожидаемый набор бизнес-операций.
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


def _contract_structure(value, *, names=False):
    """Убрать только аннотации документации для сравнения контрактов.

    Реализация независима от генератора приложения.
    Бизнес-примеры, значения по умолчанию и ограничения сохраняются.
    """

    if isinstance(value, list):
        return [_contract_structure(item) for item in value]

    if not isinstance(value, dict):
        return deepcopy(value)

    named_sections = {
        "$defs",
        "definitions",
        "schemas",
        "properties",
        "patternProperties",
        "dependentSchemas",
        "paths",
        "webhooks",
        "responses",
        "parameters",
        "headers",
        "requestBodies",
        "securitySchemes",
        "callbacks",
        "links",
        "content",
        "encoding",
    }
    payload_sections = {
        "example",
        "examples",
        "default",
        "enum",
        "const",
        "mapping",
    }
    annotations = {"description", "summary", "$comment"}
    result = {}

    for key, item in value.items():
        if names:
            result[key] = _contract_structure(item)
        elif key in annotations:
            continue
        elif key in payload_sections or key.startswith("x-"):
            result[key] = deepcopy(item)
        else:
            result[key] = _contract_structure(
                item,
                names=key in named_sections,
            )

    return result


class OpenApiDocumentationTests(unittest.TestCase):
    """Проверить документацию без ослабления остальных контрактов."""

    def assert_write_contract(self, schema):
        """Проверить JSON-only тела и соответствие примеров моделям.

        Эта проверка выполняется до нормализации общей схемы.
        Поэтому удаление requestBody из последующего сравнения
        не скрывает ошибку формата, ссылки на модель или примера.
        """

        schemas = schema["components"]["schemas"]

        for method, path, model in WRITE_OPERATIONS:
            with self.subTest(method=method, path=path):
                operation = schema["paths"][path][method]
                body = operation["requestBody"]

                self.assertIs(body["required"], True)
                self.assertEqual(
                    set(body["content"]),
                    {"application/json"},
                )

                json_body = body["content"]["application/json"]

                self.assertEqual(
                    json_body["schema"],
                    {
                        "$ref": (
                            f"#/components/schemas/{model.__name__}"
                        ),
                    },
                )

                # Пример запроса должен проходить настоящую
                # валидацию соответствующей входной модели.
                model.model_validate(json_body["example"])

                actual_model = deepcopy(schemas[model.__name__])
                model_example = actual_model.pop("example")

                model.model_validate(model_example)
                self.assertEqual(
                    model_example,
                    json_body["example"],
                )

                expected_model = model.model_json_schema(
                    ref_template="#/components/schemas/{model}",
                )
                definitions = expected_model.pop("$defs", {})

                self.assertEqual(
                    _contract_structure(actual_model),
                    _contract_structure(expected_model),
                )

                for name, definition in definitions.items():
                    self.assertEqual(
                        _contract_structure(schemas[name]),
                        _contract_structure(definition),
                    )

                # Операции принимают сам объект ачивки.
                # Поля файловой формы не становятся частью JSON.
                properties = actual_model.get("properties", {})

                self.assertNotIn("payload", properties)
                self.assertNotIn("file", properties)

    def test_documentation_does_not_change_contract(self):
        """Сравнить схемы после проверки разрешённых дополнений.

        Ответы, параметры и остальные модели не исключаются
        из сравнения. Нормализуются только отдельно проверенные
        дополнения документации.
        """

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
        self.assertIn(
            "BearerAuth",
            documented_schemes,
        )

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
            documented["components"].pop(
                "securitySchemes",
                None,
            )

        # Сначала независимо проверяем добавление BearerAuth,
        # затем возвращаем исходное значение для общего сравнения.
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

        # JSON requestBody уже проверен assert_write_contract.
        # Нормализуем только его и явно добавленные входные модели.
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

        # Текстовые дополнения не являются изменением контракта.
        # Структура ответов и параметров остаётся в сравнении.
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

        original["paths"].pop("/health", None)
        original["components"]["schemas"].pop("Health", None)

        self.assertEqual(
            _contract_structure(original),
            _contract_structure(documented),
        )

    def test_write_operations_accept_only_json(self):
        """Обе операции записи описывают только JSON-тело."""

        self.assert_write_contract(app.openapi())

    def test_bearer_authorization_is_documented(self):
        """Проверить BearerAuth всех семи бизнес-операций."""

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

                self.assertIn(
                    {"BearerAuth": []},
                    security,
                )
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
                self.assertEqual(
                    headers[0]["name"],
                    "Project-ID",
                )
                self.assertIs(
                    headers[0].get("required"),
                    True,
                )
                self.assertEqual(
                    headers[0]["schema"]["type"],
                    "string",
                )
                self.assertEqual(
                    headers[0]["schema"]["format"],
                    "uuid",
                )

    def test_health_does_not_require_authorization_or_project(self):
        """Служебный маршрут работает без пользовательских заголовков."""

        registered_paths = {
            getattr(route, "path", None)
            for route in app.routes
        }
        self.assertIn("/health", registered_paths)

        async def get_health():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                return await client.get("/health")

        response = asyncio.run(get_health())

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "ok")
        self.assertIn("service", response.json())
        self.assertIn("version", response.json())


    def test_health_is_absent_from_public_openapi(self):
        """Скрыть служебную операцию и её отдельную модель."""

        schema = app.openapi()

        self.assertNotIn("/health", schema["paths"])
        self.assertNotIn("Health", schema["components"]["schemas"])

        def check_references(value):
            if isinstance(value, list):
                for item in value:
                    check_references(item)
            elif isinstance(value, dict):
                reference = value.get("$ref")

                if (
                    isinstance(reference, str)
                    and reference.startswith("#/")
                ):
                    target = schema

                    for token in reference[2:].split("/"):
                        token = token.replace("~1", "/").replace("~0", "~")
                        self.assertIn(token, target, reference)
                        target = target[token]

                for key, item in value.items():
                    if key not in {"example", "examples", "default", "const"}:
                        check_references(item)

        check_references(schema)

    def test_info_hidden_from_swagger_but_route_still_available(self):
        """Скрытие /info из документации не удаляет обработчик."""

        schema = app.openapi()

        self.assertNotIn("/info", schema["paths"])
        self.assertNotIn("/health", schema["paths"])

        async def get_info():
            """Вызвать служебный маршрут через ASGI без lifespan.

            Внешний сервер и сетевые интеграции не запускаются.
            """

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                return await client.get("/info")

        response = asyncio.run(get_info())

        self.assertEqual(response.status_code, 200)
        self.assertIn("service", response.json())

    def test_examples_remain_visible_without_operation_comments(self):
        """Сохранить бизнес-примеры при очистке пояснений операций."""

        schema = app.openapi()

        for method, path in PROTECTED_OPERATIONS:
            with self.subTest(method=method, path=path):
                operation = schema["paths"][path][method]
                self.assertEqual(operation.get("summary", ""), "")
                self.assertEqual(operation.get("description", ""), "")

        create_schema = schema["components"]["schemas"][
            "AchievementCreateRequest"
        ]

        self.assertIn("data", create_schema["properties"])
        self.assertIn("description", create_schema["example"]["data"])
        self.assertEqual(
            create_schema["example"]["data"]["description"],
            "За выполнение первого задания",
        )
        AchievementCreateRequest.model_validate(create_schema["example"])

    def test_image_operations_are_absent_from_openapi(self):
        """Старые файловые пути и модели не публикуются."""

        schema = app.openapi()

        for path in REMOVED_IMAGE_PATHS:
            with self.subTest(path=path):
                self.assertNotIn(
                    path,
                    schema["paths"],
                )

        schemas = schema["components"]["schemas"]

        for name in ("ImageUploadData", "ImageUploadResponse"):
            with self.subTest(model=name):
                self.assertNotIn(name, schemas)

    def test_image_operations_are_not_registered(self):
        """Файловые пути отсутствуют в реальных маршрутах."""

        registered_paths = {
            getattr(route, "path", None)
            for route in app.routes
        }

        for path in REMOVED_IMAGE_PATHS:
            with self.subTest(path=path):
                self.assertNotIn(
                    path,
                    registered_paths,
                )

    def test_award_cancellation_is_absent_from_openapi(self):
        """Отмена выдачи не возвращается в опубликованный контракт."""

        schema = app.openapi()

        self.assertNotIn(
            REMOVED_AWARD_PATH,
            schema["paths"],
        )
        self.assertEqual(
            set(schema["paths"]["/achievement-awards"]) & HTTP_METHODS,
            {"get", "post"},
        )

    def test_award_cancellation_is_not_registered(self):
        """Отмена выдачи отсутствует и в реальном роутере."""

        registered_paths = {
            getattr(route, "path", None)
            for route in app.routes
        }

        self.assertNotIn(
            REMOVED_AWARD_PATH,
            registered_paths,
        )

    def test_image_url_workflow_is_documented(self):
        """Документировать готовую ссылку в JSON создания и изменения."""

        schema = app.openapi()
        self.assert_write_contract(schema)

        for method, path, model in WRITE_OPERATIONS:
            with self.subTest(method=method, path=path):
                operation = schema["paths"][path][method]

                self.assertEqual(operation.get("description", ""), "")

                json_body = operation["requestBody"]["content"][
                    "application/json"
                ]
                example = json_body["example"]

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

                self.assertEqual(
                    model_example,
                    example,
                )


if __name__ == "__main__":
    unittest.main()
