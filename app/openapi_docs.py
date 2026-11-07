"""Документация единого API ачивок.

Создание и изменение поддерживают:
- application/json: данные без загрузки файла;
- multipart/form-data: JSON-строку payload и изображение file.

Документация сохраняет сценарий передачи готовой ссылки
в data.image_url через обычный JSON-запрос.

Модуль дополняет OpenAPI, но не выполняет проверку токенов,
загрузку файлов или обращения к Registry.
"""

import json
from copy import deepcopy

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

from app.schemas.achievement import (
    AchievementCreateRequest,
    AchievementPatch,
)


# Дополняем только реально зарегистрированные операции.
# Словарь не создаёт маршруты и не меняет их обработчики.
METHODS = {
    ("get", "/health"): (
        "Проверить состояние сервиса",
        "Проверка доступности Backend Boost.",
    ),
    ("get", "/achievements"): (
        "Получить каталог ачивок",
        "Каталог ачивок с фильтрацией и пагинацией.",
    ),
    ("get", "/achievements/{achievement_id}"): (
        "Получить ачивку",
        "Получить карточку ачивки по UUID.",
    ),
    ("post", "/achievements"): (
        "Создать ачивку",
        "Поддерживает два формата тела. "
        "`application/json`: данные ачивки без загрузки файла; "
        "готовую ссылку можно передать в `data.image_url`. "
        "`multipart/form-data`: обязательные поля `payload` "
        "(JSON-объект в текстовом виде) и `file` (изображение). "
        "Разрешены неанимированные JPEG/PNG до 5 МиБ "
        "и до 20 миллионов пикселей. "
        "После загрузки сервис сохраняет ссылку в `data.image_url`.",
    ),
    ("patch", "/achievements/{achievement_id}"): (
        "Обновить ачивку",
        "Поддерживает два формата тела. "
        "`application/json`: изменяемые поля без загрузки файла; "
        "готовую ссылку можно передать в `data.image_url`. "
        "`multipart/form-data`: обязательные поля `payload` "
        "(JSON-объект в текстовом виде) и `file` "
        "(новое изображение). "
        "Для замены только изображения передайте `payload`: `{}`. "
        "Разрешены неанимированные JPEG/PNG до 5 МиБ "
        "и до 20 миллионов пикселей. "
        "После загрузки сервис сохраняет новую ссылку "
        "в `data.image_url`.",
    ),
    ("get", "/achievement-awards"): (
        "Получить историю выдач",
        "Возвращает факты выдачи с необязательной фильтрацией "
        "по achievement_id.",
    ),
    ("post", "/achievement-awards"): (
        "Выдать ачивку сотруднику",
        "Регистрирует факт выдачи ачивки сотруднику.",
    ),
}


# Пояснения добавляются только к существующим полям.
# Типы и обязательность полей остаются определёнными моделями.
FIELDS = {
    "Achievement": {
        "id": "Уникальный идентификатор ачивки",
        "object_code": "Стабильный код ачивки",
        "data": (
            "Бизнес-атрибуты. data.image_url содержит ссылку "
            "на изображение: переданную в JSON либо сохранённую "
            "сервисом после multipart-загрузки."
        ),
        "meta": "Служебные атрибуты записи реестра",
        "created_date": "Дата и время создания записи",
        "modified_date": "Дата и время последнего изменения записи",
    },
    "AchievementAward": {
        "id": "Уникальный идентификатор факта выдачи",
        "object_code": "Стабильный код факта выдачи",
        "data": "Атрибуты выдачи: достижение, сотрудник и причина",
        "meta": "Служебные атрибуты записи реестра",
        "created_date": "Дата и время создания записи",
        "modified_date": "Дата и время последнего изменения записи",
    },
}


# URL является демонстрационным и не проверяется по сети.
# В реальном JSON-запросе клиент подставляет готовую ссылку.
# Для multipart этот URL исключается из примера payload,
# поскольку итоговую ссылку определяет загрузка файла.
EXAMPLES = {
    "AchievementCreateRequest": {
        "name": "Первое задание",
        "object_code": "first-task-completed",
        "data": {
            "description": "За выполнение первого задания",
            "criterion": "Выполнить первое задание",
            "image_url": (
                "https://storage.example.invalid/achievement.png"
            ),
            "icon_color": "#3B82F6",
            "status": "active",
        },
    },
    "AchievementPatch": {
        "name": "Обновлённое название",
        "data": {
            "image_url": (
                "https://storage.example.invalid/new-achievement.png"
            ),
        },
    },
    "AchievementAwardCreate": {
        "achievement_id": "00000000-0000-4000-8000-000000000001",
        "employee_id": "00000000-0000-4000-8000-000000000002",
        "reason": "Ручная выдача из панели Boost",
    },
}


# Bearer добавляется к операциям основных бизнес-путей.
# Отдельные маршруты /with-image не используются.
PROTECTED_PATHS = {
    "/achievements",
    "/achievements/{achievement_id}",
    "/achievement-awards",
    "/achievement-awards/{award_id}",
}

# Отделяем HTTP-операции от служебных свойств Path Item.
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


def add_write_body(
    schema: dict,
    method: str,
    path: str,
    model: type[AchievementCreateRequest] | type[AchievementPatch],
) -> None:
    """Описать JSON и multipart одной операции записи.

    Модель регистрируется явно, потому что тело запроса
    разбирается зависимостью, а не параметром Body.

    В multipart payload остаётся строкой с JSON.
    Это соответствует фактическому HTTP-контракту.
    """

    operation = schema.get("paths", {}).get(path, {}).get(method)

    if operation is None:
        return

    schemas = schema.setdefault("components", {}).setdefault(
        "schemas",
        {},
    )

    model_schema = model.model_json_schema(
        ref_template="#/components/schemas/{model}"
    )

    # Переносим определения вложенных моделей в общий раздел,
    # чтобы ссылки на них оставались корректными.
    definitions = model_schema.pop("$defs", {})
    schemas.update(definitions)

    json_example = deepcopy(EXAMPLES[model.__name__])
    model_schema["example"] = deepcopy(json_example)
    schemas[model.__name__] = model_schema

    # Для загрузки файла готовая ссылка в payload не нужна.
    # Работаем с копией, не изменяя JSON-пример и константы.
    multipart_example = deepcopy(json_example)
    data = multipart_example.get("data")

    if isinstance(data, dict):
        data.pop("image_url", None)

        if not data:
            multipart_example.pop("data")

    operation["requestBody"] = {
        "required": True,
        "content": {
            "application/json": {
                "schema": {
                    "$ref": (
                        "#/components/schemas/"
                        f"{model.__name__}"
                    ),
                },
                "example": json_example,
            },
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["payload", "file"],
                    "additionalProperties": False,
                    "properties": {
                        "payload": {
                            "type": "string",
                            "description": (
                                "JSON-объект текстом, без внешних "
                                "кавычек и без обёртки payload. "
                                "При замене только изображения "
                                "передайте {}."
                            ),
                            "example": json.dumps(
                                multipart_example,
                                ensure_ascii=False,
                            ),
                        },
                        "file": {
                            "type": "string",
                            "format": "binary",
                            "description": (
                                "Изображение JPEG или PNG: "
                                "до 5 МиБ, до 20 миллионов "
                                "пикселей, без анимации."
                            ),
                        },
                    },
                },
            },
        },
    }


def setup_openapi_docs(app: FastAPI) -> None:
    """Подключить генератор после регистрации роутеров."""

    def custom_openapi():
        """Сформировать схему и сохранить её в кэше FastAPI."""

        if app.openapi_schema:
            return app.openapi_schema

        schema = get_openapi(
            title=app.title,
            version=app.version,
            routes=app.routes,
        )

        components = schema.setdefault("components", {})
        security_schemes = components.setdefault("securitySchemes", {})

        # Swagger добавляет префикс Bearer самостоятельно.
        # Эта схема не заменяет runtime-проверку JWT.
        security_schemes["BearerAuth"] = {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "JWT",
            "description": (
                "Введите JWT без префикса Bearer. "
                "Project-ID должен соответствовать проекту токена."
            ),
        }

        for path, path_item in schema.get("paths", {}).items():
            if path not in PROTECTED_PATHS:
                continue

            for method, operation in path_item.items():
                if method not in HTTP_METHODS:
                    continue

                requirements = operation.setdefault("security", [])
                requirement = {"BearerAuth": []}

                if requirement not in requirements:
                    requirements.append(requirement)

        # Описания меняем только у существующих операций.
        for (method, path), (summary, description) in METHODS.items():
            operation = schema.get("paths", {}).get(path, {}).get(method)

            if operation is not None:
                operation["summary"] = summary
                operation["description"] = description

        add_write_body(
            schema,
            "post",
            "/achievements",
            AchievementCreateRequest,
        )
        add_write_body(
            schema,
            "patch",
            "/achievements/{achievement_id}",
            AchievementPatch,
        )

        schemas = components.setdefault("schemas", {})

        for model_name, descriptions in FIELDS.items():
            properties = schemas.get(model_name, {}).get(
                "properties",
                {},
            )

            for field_name, description in descriptions.items():
                if field_name in properties:
                    properties[field_name]["description"] = description

        award_schema = schemas.get("AchievementAwardCreate")

        if award_schema is not None:
            award_schema["example"] = deepcopy(
                EXAMPLES["AchievementAwardCreate"]
            )

        app.openapi_schema = schema
        return schema

    # Меняем только генерацию документации, не обработчики API.
    app.openapi = custom_openapi
