"""Документация JSON API ачивок.

Создание и изменение шаблонов принимают application/json.

Изображения загружаются вне сервиса BOOST.
В data.image_url передаётся готовая ссылка.

Сохраняются:
- существующие URL и HTTP-статусы;
- правила бизнес-статусов;
- обязательный Project-ID и описание BearerAuth;
- стандартные модели ответов;
- логическое удаление шаблона;
- выдача и история выдач.

История поддерживает опциональную пагинацию:
без limit и offset сохраняется прежний режим.

Файловые операции и отмена выдачи не документируются.
"""

from copy import deepcopy

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

from app.schemas.achievement import (
    AchievementCreateRequest,
    AchievementPatch,
)


# Описания дополняют только реально зарегистрированные операции.
# Они не создают маршруты и не меняют правила авторизации.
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
        "Принимает только application/json. "
        "В данных создания обязателен data.status: "
        "active — активная, draft — черновик, "
        "archived — архивная. "
        "Автоматической подстановки статуса нет. "
        "Изображение предварительно загружается вне сервиса BOOST. "
        "Готовую ссылку передайте в data.image_url. "
        "Изображение не является обязательным. "
        "Backend BOOST не принимает файл, не загружает "
        "и не скачивает изображение.",
    ),
    ("patch", "/achievements/{achievement_id}"): (
        "Обновить ачивку",
        "Принимает только application/json. "
        "data.status необязателен: если поле отсутствует, "
        "текущий статус сохраняется. "
        "Допустимы active, draft и archived; "
        "переходы между ними разрешены. "
        "Смена статуса не отменяет существующие выдачи. "
        "Для замены изображения передайте готовую ссылку "
        "в data.image_url. "
        "Если data.image_url не передан, "
        "существующая ссылка сохраняется. "
        "Backend BOOST не загружает изображения "
        "и не удаляет файлы из хранилища.",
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
        "employee_id содержит UUID профиля получателя в Sigma. "
        "Архивирование шаблона не удаляет историю. "
        "\n\n"
        "Без limit и offset сохраняются прежняя обработка истории "
        "и прежний состав info: api_version и count. "
        "Размер страницы по умолчанию не подставляется. "
        "Отсутствие параметров страницы не означает новую гарантию "
        "получения всех записей Registry: автоматический обход "
        "его страниц не выполняется. "
        "\n\n"
        "Явный limit включает постраничный режим. "
        "limit должен быть целым числом не меньше 1. "
        "offset должен быть целым числом не меньше 0; "
        "при наличии limit по умолчанию равен 0. "
        "Передача offset без limit отклоняется с HTTP 400 "
        "и кодом BAD_REQUEST. "
        "\n\n"
        "В постраничном режиме фильтры и сортировка применяются "
        "в Registry до выбора страницы. "
        "Порядок: created_date по убыванию, затем id по убыванию. "
        "Внешнее поле granted_at соответствует created_date Registry. "
        "info.count содержит количество записей текущей страницы, "
        "info.total — общее количество после фильтрации. "
        "При смещении за концом выборки возвращается пустой data. "
        "\n\n"
        "info.next и info.previous содержат относительные ссылки "
        "вида ?limit=20&offset=20 с сохранением фильтров. "
        "Ссылки разрешаются относительно URL запроса API, "
        "а не адреса страницы интерфейса. "
        "Адреса Registry не публикуются. "
        "Недоступные ссылки со значением null не включаются в JSON.",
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


# Состав публичных DTO этим этапом не сокращается.
# Описания добавляются только к уже существующим полям.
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


# Это демонстрационные данные документации, а не реальные файлы.
# Примеры не выполняют загрузку и не используются как значения по умолчанию.
EXAMPLES = {
    "AchievementCreateRequest": {
        "name": "Первое задание",
        "object_code": "first-task-completed",
        "data": {
            "description": "За выполнение первого задания",
            "criterion": "Выполнить первое задание",
            "image_url": "https://storage.example.invalid/achievement.png",
            "icon_color": "#3B82F6",
            "status": "active",
        },
    },
    "AchievementPatch": {
        "name": "Обновлённое название",
        "data": {
            "image_url": "https://storage.example.invalid/new-achievement.png",
        },
    },
    "AchievementAwardCreate": {
        "achievement_id": "00000000-0000-4000-8000-000000000001",
        "employee_id": "00000000-0000-4000-8000-000000000002",
        "reason": "Ручная выдача из панели Boost",
    },
}


# BearerAuth добавляется только существующим бизнес-путям.
# Служебный health остаётся без требования пользовательского токена.
PROTECTED_PATHS = {
    "/achievements",
    "/achievements/{achievement_id}",
    "/achievement-awards",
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
    """Описать JSON-тело существующей операции записи.

    Входную модель проверяет dependency роутера.
    Поэтому requestBody и схема модели регистрируются явно.

    Обязательность data.status и допустимые значения берутся
    из существующей модели, а не дублируются отдельными правилами.

    В content намеренно присутствует только application/json.
    Файловых полей и дополнительной обёртки payload нет.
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

    # Вложенные определения переносятся в общий раздел OpenAPI.
    definitions = model_schema.pop("$defs", {})
    schemas.update(definitions)

    json_example = deepcopy(EXAMPLES[model.__name__])
    model_schema["example"] = deepcopy(json_example)
    schemas[model.__name__] = model_schema

    operation["requestBody"] = {
        "required": True,
        "content": {
            "application/json": {
                "schema": {
                    "$ref": f"#/components/schemas/{model.__name__}",
                },
                "example": json_example,
            },
        },
    }


def setup_openapi_docs(app: FastAPI) -> None:
    """Подключить генератор после регистрации маршрутов.

    Функция изменяет описание API, но не обработчики запросов,
    правила доступа, модели ответов или бизнес-логику.
    """

    def custom_openapi():
        """Сформировать документацию и сохранить её в кэше.

        Описание строится по фактически зарегистрированным маршрутам.
        Дополнительно указываются авторизация, JSON-тела,
        пояснения и примеры существующих моделей.
        """

        if app.openapi_schema:
            return app.openapi_schema

        schema = get_openapi(
            title=app.title,
            version=app.version,
            routes=[
                route
                for route in app.routes
                if getattr(route, "path", None) != "/health"
            ],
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

        # Существующие security-требования не заменяются.
        # Добавляется только описание пользовательского Bearer-токена.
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

        # Текстовые пояснения не создают отсутствующие операции.
        for (method, path), descriptions in METHODS.items():
            operation = schema.get("paths", {}).get(path, {}).get(method)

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

        # Описания применяются только к полям, имеющимся в модели.
        # Дополнительные поля в DTO этим циклом не добавляются.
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

        _clean_swagger_descriptions(schema)

        app.openapi_schema = schema
        return schema

    # Генератор подключается после регистрации основных роутеров.
    # Отдельные файловые маршруты здесь не создаются.
    app.openapi = custom_openapi


def _clean_swagger_descriptions(
    value: object,
    *,
    named_mapping: bool = False,
) -> None:
    mapping_keys = {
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

    opaque_keys = {
        "example",
        "examples",
        "default",
        "enum",
        "const",
        "mapping",
    }

    if isinstance(value, list):
        for item in value:
            _clean_swagger_descriptions(item)
        return

    if not isinstance(value, dict):
        return

    for key in list(value):
        if not named_mapping and key in {"description", "summary"}:
            value[key] = ""
            continue

        if not named_mapping and key == "$comment":
            value.pop(key)
            continue

        if not named_mapping and (
            key in opaque_keys or key.startswith("x-")
        ):
            continue

        _clean_swagger_descriptions(
            value[key],
            named_mapping=(
                not named_mapping and key in mapping_keys
            ),
        )
