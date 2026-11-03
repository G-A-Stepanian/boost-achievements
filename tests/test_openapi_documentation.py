"""Регрессионные проверки документации API ачивок.

Проверяем:
- сохранение контракта при дополнении OpenAPI;
- описание Bearer-авторизации;
- обязательность заголовка Project-ID;
- отсутствие требований авторизации и проекта у /health;
- доступность /info при отсутствии этого пути в Swagger;
- наличие примеров запросов;
- отсутствие удалённых файловых операций;
- описание передачи готовой ссылки в data.image_url.

Тесты документации не проверяют сохранение ссылки в Registry.
Проверки сервисного слоя выполняются отдельно.
"""

import asyncio
import unittest
from copy import deepcopy

import httpx
from fastapi.openapi.utils import get_openapi

from app.main import app


# Ожидаемые защищённые операции перечислены независимо
# от app.openapi_docs, чтобы тест не повторял возможную ошибку
# конфигурации документации.
#
# Всего восемь операций: пять операций каталога и три операции выдач.
PROTECTED_OPERATIONS = (
    ("get", "/achievements"),
    ("post", "/achievements"),
    ("get", "/achievements/{achievement_id}"),
    ("patch", "/achievements/{achievement_id}"),
    ("delete", "/achievements/{achievement_id}"),
    ("get", "/achievement-awards"),
    ("post", "/achievement-awards"),
    ("delete", "/achievement-awards/{award_id}"),
)


# Эти пути должны отсутствовать не только в Swagger,
# но и среди зарегистрированных маршрутов приложения.
REMOVED_IMAGE_PATHS = (
    "/achievement-images",
    "/achievements/{achievement_id}/image",
)


# Служебные ключи OpenAPI Path Item не являются HTTP-операциями.
# Этот набор используется только при нормализации описаний.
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
    """Проверки OpenAPI и регистрации маршрутов.

    unittest.TestCase предоставляет проверки assert* и subTest.
    Подтесты позволяют отдельно увидеть ошибку конкретной операции.

    Каждый тест работает со схемой приложения или его маршрутами.
    Запуск lifespan и реальные обращения к Registry и Storage
    для этих проверок не требуются.
    """

    def test_documentation_does_not_change_contract(self):
        """Сравнить исходную и дополненную OpenAPI-схемы.

        Допускаются:
        - добавление ожидаемой схемы BearerAuth;
        - добавление её к защищённым операциям;
        - изменение названий, описаний и примеров.

        Параметры запросов, типы полей, обязательность,
        тела запросов и описания ответов не исключаются
        из сравнения.
        """
        original = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
        )

        # Последующая нормализация не должна менять кэш
        # OpenAPI приложения, используемый другими тестами.
        documented = deepcopy(app.openapi())

        documented_schemes = documented.get(
            "components", {}
        ).get("securitySchemes", {})

        self.assertIn("BearerAuth", documented_schemes)

        # Проверяем добавленную схему до её исключения
        # из сравнения остального контракта.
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

        # Пустой раздел, добавленный только ради BearerAuth,
        # не должен создавать искусственное отличие схем.
        if (
            not documented_schemes
            and "securitySchemes" not in original["components"]
        ):
            documented["components"].pop("securitySchemes", None)

        for method, path in PROTECTED_OPERATIONS:
            with self.subTest(method=method, path=path):
                original_operation = original["paths"][path][method]
                documented_operation = documented["paths"][path][method]

                original_security = deepcopy(
                    original_operation.get("security", [])
                )
                expected_security = deepcopy(original_security)

                bearer_requirement = {"BearerAuth": []}

                if bearer_requirement not in expected_security:
                    expected_security.append(bearer_requirement)

                # Проверяем точное ожидаемое изменение.
                # Нельзя просто удалить все настройки безопасности:
                # это замаскировало бы ошибочную конфигурацию.
                self.assertEqual(
                    documented_operation.get("security"),
                    expected_security,
                    msg=(
                        "Некорректная авторизация: "
                        f"{method.upper()} {path}"
                    ),
                )

                # После проверки возвращаем исходное значение
                # для сравнения остального контракта.
                if "security" in original_operation:
                    documented_operation["security"] = original_security
                else:
                    documented_operation.pop("security", None)

        # Нормализуем только ранее разрешённые дополнения
        # документации. Остальная схема сравнивается полностью.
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
                    "properties", {}
                ).values():
                    property_schema.pop("description", None)

        self.assertEqual(original, documented)

    def test_bearer_authorization_is_documented(self):
        """Проверить BearerAuth у всех восьми бизнес-операций.

        Пустое требование безопасности {} означало бы разрешение
        анонимного обращения в описании OpenAPI, поэтому отдельно
        проверяем его отсутствие.
        """
        schema = app.openapi()

        bearer_schema = schema["components"]["securitySchemes"][
            "BearerAuth"
        ]

        self.assertEqual(bearer_schema["type"], "http")
        self.assertEqual(bearer_schema["scheme"], "bearer")
        self.assertEqual(bearer_schema["bearerFormat"], "JWT")

        for method, path in PROTECTED_OPERATIONS:
            with self.subTest(method=method, path=path):
                operation = schema["paths"][path][method]

                self.assertIn(
                    {"BearerAuth": []},
                    operation.get("security", []),
                )
                self.assertNotIn(
                    {},
                    operation.get("security", []),
                )

    def test_project_id_is_required_for_business_operations(self):
        """Проверить обязательный UUID-заголовок Project-ID.

        Заголовок должен присутствовать ровно один раз
        у каждой оставшейся бизнес-операции.
        """
        schema = app.openapi()

        for method, path in PROTECTED_OPERATIONS:
            with self.subTest(method=method, path=path):
                operation = schema["paths"][path][method]

                project_headers = [
                    parameter
                    for parameter in operation.get("parameters", [])
                    if parameter.get("in") == "header"
                    and parameter.get("name", "").lower() == "project-id"
                ]

                self.assertEqual(
                    len(project_headers),
                    1,
                    msg="Project-ID должен быть описан ровно один раз",
                )

                project_header = project_headers[0]

                self.assertEqual(
                    project_header["name"],
                    "Project-ID",
                )
                self.assertIs(
                    project_header.get("required"),
                    True,
                )
                self.assertEqual(
                    project_header["schema"]["type"],
                    "string",
                )
                self.assertEqual(
                    project_header["schema"]["format"],
                    "uuid",
                )

    def test_health_does_not_require_authorization_or_project(self):
        """Проверить публичное описание операции /health.

        Проверяем отсутствие глобального требования безопасности,
        требования безопасности операции и заголовка Project-ID.
        """
        schema = app.openapi()
        operation = schema["paths"]["/health"]["get"]

        self.assertFalse(schema.get("security"))
        self.assertFalse(operation.get("security"))

        project_headers = [
            parameter
            for parameter in operation.get("parameters", [])
            if parameter.get("in") == "header"
            and parameter.get("name", "").lower() == "project-id"
        ]

        self.assertEqual(project_headers, [])

    def test_info_hidden_from_swagger_but_route_still_available(self):
        """Проверить различие скрытого и удалённого маршрута.

        /info не показывается в OpenAPI, но продолжает отвечать.
        Это сохранённое поведение служебного маршрута, в отличие
        от файловых маршрутов, которые должны быть удалены.
        """
        schema = app.openapi()

        self.assertNotIn("/info", schema["paths"])
        self.assertIn("/health", schema["paths"])

        async def get_info():
            """Выполнить локальный ASGI-запрос без сетевого сервера.

            ASGITransport вызывает приложение внутри процесса.
            Lifespan приложения здесь не запускается.
            """
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                return await client.get("/info")

        response = asyncio.run(get_info())

        self.assertEqual(response.status_code, 200)
        self.assertIn("service", response.json())

    def test_examples_and_descriptions_are_visible(self):
        """Сохранить проверки названия и примера создания ачивки."""
        schema = app.openapi()

        self.assertEqual(
            schema["paths"]["/achievements"]["post"]["summary"],
            "Создать ачивку",
        )

        create_schema = schema["components"]["schemas"][
            "AchievementCreateRequest"
        ]

        self.assertIn(
            "data",
            create_schema["properties"],
        )
        self.assertIn(
            "description",
            create_schema["example"]["data"],
        )

    def test_image_operations_are_absent_from_openapi(self):
        """Проверить отсутствие файловых путей и моделей в Swagger.

        Проверка моделей дополнительно выявляет оставшиеся
        документируемые зависимости от прежних файловых ответов.
        """
        schema = app.openapi()

        for path in REMOVED_IMAGE_PATHS:
            with self.subTest(path=path):
                self.assertNotIn(path, schema["paths"])

        model_schemas = schema.get("components", {}).get("schemas", {})

        for model_name in ("ImageUploadData", "ImageUploadResponse"):
            with self.subTest(model=model_name):
                self.assertNotIn(model_name, model_schemas)

    def test_image_operations_are_not_registered(self):
        """Проверить фактическое удаление регистрации файловых путей.

        Проверка app.routes не зависит от include_in_schema:
        простого скрытия файлового маршрута из Swagger недостаточно.
        """
        registered_paths = {
            getattr(route, "path", None)
            for route in app.routes
        }

        for path in REMOVED_IMAGE_PATHS:
            with self.subTest(path=path):
                self.assertNotIn(
                    path,
                    registered_paths,
                    msg=(
                        "Файловый маршрут должен быть удалён "
                        f"из приложения: {path}"
                    ),
                )

    def test_image_url_workflow_is_documented(self):
        """Проверить описание передачи ссылки и JSON-тело запросов.

        Для создания и обновления должно быть описано data.image_url.
        Запросы остаются JSON-запросами, а не загрузкой multipart.

        Проверка примера подтверждает наличие ссылки в документации,
        но не подтверждает её доступность или сохранение в Registry.
        """
        schema = app.openapi()

        operations = (
            ("post", "/achievements"),
            ("patch", "/achievements/{achievement_id}"),
        )

        for method, path in operations:
            with self.subTest(method=method, path=path):
                operation = schema["paths"][path][method]

                self.assertIn(
                    "data.image_url",
                    operation.get("description", ""),
                )

                content = operation["requestBody"]["content"]

                self.assertIn("application/json", content)
                self.assertNotIn("multipart/form-data", content)

        create_schema = schema["components"]["schemas"][
            "AchievementCreateRequest"
        ]
        example_data = create_schema["example"]["data"]

        self.assertIsInstance(example_data["image_url"], str)
        self.assertTrue(example_data["image_url"])
        self.assertNotIn("image_file_id", example_data)


if __name__ == "__main__":
    # Позволяет запускать файл стандартным механизмом unittest.
    unittest.main()
