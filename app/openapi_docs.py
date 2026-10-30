"""Описания Swagger UI, не влияющие на проверку и обработку запросов.

Модуль только дополняет автоматически сгенерированную OpenAPI-схему:
добавляет понятные названия, описания и примеры.

Валидация запросов, авторизация, обращение к внешним сервисам
и формирование ответов выполняются в других слоях приложения.
"""

from copy import deepcopy

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi


# Краткое название и подробное описание для каждого HTTP-метода.
# Ключ — кортеж из HTTP-метода в нижнем регистре и пути маршрута.
METHODS = {
    ("get", "/health"): (
        "Проверить состояние сервиса",
        "Проверка доступности Backend Boost.",
    ),
    ("get", "/achievements"): (
        "Получить каталог ачивок",
        "Список ачивок из Registry Планки с фильтрацией и пагинацией.",
    ),
    ("get", "/achievements/{achievement_id}"): (
        "Получить ачивку",
        "Карточка ачивки по UUID. Данные возвращаются из Registry Планки.",
    ),
    ("post", "/achievements"): (
        "Создать ачивку",
        "Создаёт объект в Registry Планки. Бизнес-поля Boost передаются "
        "внутри `data`.",
    ),
    ("patch", "/achievements/{achievement_id}"): (
        "Обновить ачивку",
        "Частичное обновление ачивки. Передавайте только изменяемые поля.",
    ),
    ("get", "/achievement-awards"): (
        "Получить историю выдач",
        "Возвращает факты выдачи. Необязательный `achievement_id` "
        "фильтрует историю.",
    ),
    ("post", "/achievement-awards"): (
        "Выдать ачивку сотруднику",
        "Регистрирует выдачу ачивки сотруднику. Операция изменяет данные "
        "Registry.",
    ),
    ("post", "/achievement-images"): (
        "Загрузить изображение ачивки",
        "Загружает PNG, JPG или SVG до 2 МиБ через Storage Планки. "
        "Результат возвращается в стандартном конверте: идентификатор файла "
        "и ссылка находятся в `data[0]`.",
    ),
}


# Дополнительные описания полей моделей ответов.
# Ключ первого уровня — имя Pydantic-модели в компонентах OpenAPI.
FIELDS = {
    "Achievement": {
        "id": "Уникальный идентификатор ачивки",
        "object_code": "Стабильный код ачивки",
        "data": "Бизнес-атрибуты ачивки",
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
    "ImageUploadData": {
        "file_id": "Идентификатор файла, возвращённый файловым сервисом",
        "download_link": "Ссылка на загруженное изображение",
    },
}


# Примеры для Swagger UI.
# Примеры не участвуют в валидации и нужны только для документации.
EXAMPLES = {
    "AchievementCreateRequest": {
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
    "AchievementAwardCreate": {
        "achievement_id": "00000000-0000-4000-8000-000000000001",
        "employee_id": "00000000-0000-4000-8000-000000000002",
        "reason": "Ручная выдача из панели Boost",
    },
}


def setup_openapi_docs(app: FastAPI) -> None:
    """Подключает кастомную генерацию OpenAPI-схемы к приложению."""

    def custom_openapi():
        """Формирует OpenAPI-схему с дополнительными описаниями."""

        # FastAPI кэширует схему в app.openapi_schema.
        # Если она уже построена, повторно генерировать её не нужно.
        if app.openapi_schema:
            return app.openapi_schema

        # Сначала получаем стандартную схему, созданную FastAPI.
        schema = get_openapi(
            title=app.title,
            version=app.version,
            routes=app.routes,
        )

        # Добавляем названия и описания операций.
        for (method, path), (summary, description) in METHODS.items():
            operation = schema["paths"].get(path, {}).get(method)

            if not operation:
                continue

            operation["summary"] = summary
            operation["description"] = description

        # Добавляем описания полей к моделям ответов.
        for model_name, field_descriptions in FIELDS.items():
            model_schema = schema["components"]["schemas"].get(model_name)

            if not model_schema:
                continue

            properties = model_schema.get("properties", {})

            for field_name, description in field_descriptions.items():
                # Проверяем наличие поля, чтобы изменение документации
                # не могло привести к KeyError при изменении модели.
                if field_name in properties:
                    properties[field_name]["description"] = description

        # Пример создания ачивки.
        #
        # Тест документации ожидает пример в модели запроса
        # AchievementCreateRequest, а не в AchievementCreate.
        achievement_create_schema = schema["components"]["schemas"].get(
            "AchievementCreateRequest"
        )

        if achievement_create_schema:
            achievement_create_schema["example"] = deepcopy(
                EXAMPLES["AchievementCreateRequest"]
            )

        # Пример выдачи ачивки.
        award_create_schema = schema["components"]["schemas"].get(
            "AchievementAwardCreate"
        )

        if award_create_schema:
            award_create_schema["example"] = deepcopy(
                EXAMPLES["AchievementAwardCreate"]
            )

        # Пример успешного ответа загрузки изображения.
        image_response_schema = schema["components"]["schemas"].get(
            "ImageUploadResponse"
        )

        if image_response_schema:
            image_response_schema["example"] = {
                "detail": {
                    "code": "OK",
                    "message": "Изображение достижения успешно загружено",
                },
                "data": [
                    {
                        "file_id": (
                            "fa8702d9-2a75-4a20-b24c-ea438dfffe05"
                        ),
                        "download_link": (
                            "https://storage.invalid/icon.png"
                        ),
                    }
                ],
                "info": {
                    "api_version": app.version,
                    "count": 1,
                },
            }

        # Сохраняем схему в кэше FastAPI и возвращаем её клиенту.
        app.openapi_schema = schema
        return schema

    # Заменяем стандартный генератор схемы приложения.
    app.openapi = custom_openapi
