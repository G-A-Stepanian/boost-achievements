"""Документация единого HTTP API ачивок.

Сохраняются JSON и multipart на основных POST/PATCH-маршрутах.

При создании обязателен data.status.
При PATCH статус необязателен и проверяется только при передаче.
Удаление шаблона задаётся через meta.status=inactive.
"""

import json
from copy import deepcopy

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

from app.schemas.achievement import (
    AchievementCreateRequest,
    AchievementPatch,
)


# Дополняем только зарегистрированные операции.
# Описания не создают новые маршруты и не меняют проверки доступа.
METHODS = {
    ("get", "/health"): (
        "Проверить состояние сервиса",
        "Проверка доступности Backend Boost.",
    ),
    ("get", "/achievements"): (
        "Получить каталог ачивок",
        "Каталог ачивок с фильтрацией и пагинацией. "
        "Бизнес-статусы active, draft и archived "
        "не равнозначны техническому удалению записи.",
    ),
    ("get", "/achievements/{achievement_id}"): (
        "Получить ачивку",
        "Получить карточку неудалённой ачивки по UUID. "
        "Старые записи без data.status остаются читаемыми.",
    ),
    ("post", "/achievements"): (
        "Создать ачивку",
        "Поддерживает application/json и multipart/form-data. "
        "В данных создания обязателен data.status: "
        "active — активная, draft — черновик, "
        "archived — архивная. "
        "Автоматической подстановки статуса нет. "
        "В JSON готовую ссылку можно передать в data.image_url. "
        "В multipart обязательны payload — JSON-строка "
        "с данными ачивки, включая data.status, "
        "и file — изображение. "
        "Разрешены неанимированные JPEG/PNG до 5 МиБ "
        "и до 20 миллионов пикселей. "
        "После загрузки ссылка сохраняется в data.image_url.",
    ),
    ("patch", "/achievements/{achievement_id}"): (
        "Обновить ачивку",
        "Поддерживает application/json и multipart/form-data. "
        "data.status необязателен: если поле отсутствует, "
        "текущий статус сохраняется. "
        "Допустимы active, draft и archived; "
        "переходы между ними разрешены. "
        "Смена статуса не отменяет существующие выдачи. "
        "В JSON готовую ссылку можно передать в data.image_url. "
        "В multipart обязательны payload и file. "
        "Для замены только изображения передайте payload: {}. "
        "Разрешены неанимированные JPEG/PNG до 5 МиБ "
        "и до 20 миллионов пикселей.",
    ),
    ("delete", "/achievements/{achievement_id}"): (
        "Логически удалить ачивку",
        "Устанавливает meta.status=inactive. "
        "data.status и остальные бизнес-атрибуты сохраняются. "
        "Факты выдачи не удаляются. "
        "Восстановление удалённой записи этим API не предусмотрено.",
    ),
    ("get", "/achievement-awards"): (
        "Получить историю выдач",
        "Возвращает факты выдачи с необязательными фильтрами "
        "achievement_id и employee_id. "
        "Архивирование шаблона не удаляет историю.",
    ),
    ("post", "/achievement-awards"): (
        "Выдать ачивку сотруднику",
        "Регистрирует факт выдачи сотруднику. "
        "Выдача разрешена только для активного шаблона "
        "при допустимом техническом состоянии записи. "
        "Черновой, архивный, отсутствующий или неизвестный "
        "бизнес-статус не считается активным.",
    ),
}


# Пояснения относятся только к существующим полям моделей.
FIELDS = {
    "Achievement": {
        "id": "Уникальный идентификатор ачивки",
        "object_code": "Стабильный код ачивки",
        "data": (
            "Бизнес-атрибуты. status: active, draft или archived. "
            "В старых записях статус может отсутствовать. "
            "image_url содержит готовую ссылку на изображение."
        ),
        "meta": (
            "Технические атрибуты Registry. "
            "meta.status=inactive означает логическое удаление, "
            "а не архивирование шаблона."
        ),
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


# Адреса в примерах демонстрационные и не проверяются по сети.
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


# Маршрут отмены выдачи пока сохраняется:
# его удаление согласовано как отдельная будущая задача.
PROTECTED_PATHS = {
    "/achievements",
    "/achievements/{achievement_id}",
    "/achievement-awards",
    "/achievement-awards/{award_id}",
}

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
    """Описать JSON и multipart для существующей операции записи.

    Тело разбирается dependency роутера, поэтому модель
    регистрируется в OpenAPI явно.

    Ограничения data.status берутся из модели Pydantic,
    а не дублируются отдельным независимым списком.
    """

    operation = schema.get("paths", {}).get(path, {}).get(method)

    if operation is None:
        return

    schemas = schema.setdefault("components", {}).setdefault(
        "schemas",
        {},
    )

    model_schema = model.model_json_schema(
        ref_template="#/components/schemas/{model}",
    )

    # Вложенные определения переносятся в общий раздел,
    # чтобы ссылки оставались корректными.
    definitions = model_schema.pop("$defs", {})
    schemas.update(definitions)

    json_example = deepcopy(EXAMPLES[model.__name__])
    model_schema["example"] = deepcopy(json_example)
    schemas[model.__name__] = model_schema

    # В multipart готовый URL не нужен: его вернёт Storage.
    # При создании обязательный status из примера сохраняется.
    multipart_example = deepcopy(json_example)
    data = multipart_example.get("data")

    if isinstance(data, dict):
        data.pop("image_url", None)

        if not data:
            multipart_example.pop("data")

    if model is AchievementCreateRequest:
        payload_description = (
            "JSON-объект текстом без внешней обёртки payload. "
            "Обязательно передайте data.status: "
            "active, draft или archived."
        )
    else:
        payload_description = (
            "JSON-объект текстом без внешней обёртки payload. "
            "data.status необязателен. "
            "Для замены только изображения передайте {}."
        )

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
                            "description": payload_description,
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
    """Подключить генератор после регистрации маршрутов."""

    def custom_openapi():
        """Сформировать документацию и сохранить её в кэше."""

        if app.openapi_schema:
            return app.openapi_schema

        schema = get_openapi(
            title=app.title,
            version=app.version,
            routes=app.routes,
        )

        components = schema.setdefault("components", {})
        security_schemes = components.setdefault(
            "securitySchemes",
            {},
        )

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

        for (method, path), descriptions in METHODS.items():
            operation = schema.get("paths", {}).get(path, {}).get(
                method,
            )

            if operation is not None:
                summary, description = descriptions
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
                EXAMPLES["AchievementAwardCreate"],
            )

        app.openapi_schema = schema
        return schema

    # Меняется документация, а не реализация HTTP-маршрутов.
    app.openapi = custom_openapi
