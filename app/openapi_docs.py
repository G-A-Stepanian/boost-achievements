"""Описания Swagger UI, не влияющие на проверку и обработку запросов."""

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi


METHODS = {
    ("get", "/health"): ("Проверить состояние сервиса", "Проверка доступности Backend Boost."),
    ("get", "/info"): ("Получить информацию о сервисе", "Версия и окружение Backend Boost."),
    ("get", "/achievements"): ("Получить каталог ачивок", "Список ачивок из Registry Планки с фильтрацией и пагинацией."),
    ("get", "/achievements/{achievement_id}"): ("Получить ачивку", "Карточка ачивки по UUID. Данные возвращаются из Registry Планки."),
    ("post", "/achievements"): ("Создать ачивку", "Создаёт объект в Registry Планки. Бизнес-поля Boost передаются внутри `data`."),
    ("patch", "/achievements/{achievement_id}"): ("Обновить ачивку", "Частичное обновление ачивки. Передавайте только изменяемые поля."),
    ("get", "/achievement-awards"): ("Получить историю выдач", "Возвращает факты выдачи. Необязательный `achievement_id` фильтрует историю."),
    ("post", "/achievement-awards"): ("Выдать ачивку сотруднику", "Регистрирует выдачу ачивки сотруднику. Операция изменяет данные Registry."),
    ("post", "/achievement-images"): ("Загрузить изображение ачивки", "Загружает PNG, JPG или SVG до 2 МиБ через Storage Планки. В ответе возвращается ссылка для `data.image_url`."),
}

FIELDS = {
    "Achievement": {
        "id": "Идентификатор ачивки в Registry.",
        "project_id": "Идентификатор проекта.",
        "account_id": "Аккаунт, если указан.",
        "user_id": "Пользователь, если указан.",
        "name": "Название ачивки.",
        "object_code": "Код объекта Registry.",
        "object_type": "Тип связанного объекта.",
        "object_item": "Идентификатор связанного объекта.",
        "created_date": "Дата создания.",
        "modified_date": "Дата изменения.",
        "meta": "Системные метаданные Registry.",
        "data": "Данные ачивки. Boost использует description, criterion, image_url, icon_color, status и другие поля.",
    },
    "AchievementCreateRequest": {
        "name": "Название ачивки.",
        "object_code": "Код объекта Registry, если предусмотрен сценарием.",
        "object_type": "Тип связанного объекта, если используется.",
        "object_item": "UUID связанного объекта, если используется.",
        "data": "Дополнительные бизнес-поля Boost: description, criterion, image_url, icon_color, status и другие.",
    },
    "AchievementPatch": {
        "data": "Переданные поля объединяются с текущим объектом data.",
        "meta": "Метаданные Registry, например status.",
    },
    "AchievementAwardCreate": {
        "achievement_id": "UUID выдаваемой ачивки.",
        "employee_id": "UUID сотрудника — получателя.",
        "reason": "Необязательное основание выдачи.",
    },
    "AchievementAward": {
        "id": "UUID факта выдачи.",
        "achievement_id": "UUID выданной ачивки.",
        "employee_id": "UUID получателя.",
        "granted_by": "UUID выдавшего пользователя.",
        "granted_at": "Дата и время выдачи.",
        "reason": "Основание выдачи.",
        "status": "Статус факта выдачи.",
    },
    "AchievementAwardList": {
        "count": "Число найденных фактов выдачи.",
        "results": "Список фактов выдачи.",
    },
    "AchievementList": {
        "count": "Число найденных ачивок.",
        "results": "Список ачивок.",
        "next": "Ссылка на следующую страницу, если есть.",
        "previous": "Ссылка на предыдущую страницу, если есть.",
    },
    "ImageUploadResponse": {
        "file_id": "Идентификатор файла в Storage Планки.",
        "download_link": "Ссылка на изображение для сохранения в data.image_url.",
    },
    "AchievementMeta": {
        "status": "Статус записи Registry.",
        "flags": "Системные флаги Registry.",
        "internal_id": "Внутренний идентификатор Registry.",
    },
}


def setup_openapi_docs(app: FastAPI) -> None:
    """Добавляет описания, не изменяя модели Pydantic и маршруты."""

    def custom_openapi() -> dict:
        if app.openapi_schema is not None:
            return app.openapi_schema

        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=(
                "API достижений Boost. Данные ачивок и выдач хранятся в Registry Планки, "
                "файлы изображений — в Storage Планки. "
                "Методы ачивок используют Bearer JWT Sigma и Project-ID. "
                "Структура `data` расширяемая и не ограничена перечисленными примерами."
            ),
            routes=app.routes,
        )
        for (method, path), (summary, description) in METHODS.items():
            operation = schema["paths"][path][method]
            operation["summary"] = summary
            operation["description"] = description

        for name, fields in FIELDS.items():
            properties = schema["components"]["schemas"][name]["properties"]
            for key, description in fields.items():
                properties[key]["description"] = description

        schema["components"]["schemas"]["AchievementCreateRequest"]["description"] = (
            "Универсальный контракт Registry Планки. Бизнес-поля Boost передаются внутри data. "
            "Swagger не делает эти поля обязательными."
        )
        schema["components"]["schemas"]["Achievement"]["description"] = (
            "Ответ Registry с данными ачивки. id и project_id обязательны; data — расширяемый объект."
        )
        schema["components"]["schemas"]["AchievementCreateRequest"]["example"] = {
            "name": "Первый шаг",
            "object_code": "boost_first_step",
            "data": {
                "description": "За выполнение первого задания",
                "criterion": "Выполнить первое задание",
                "image_url": "https://storage.example.invalid/achievement.png",
                "icon_color": "#3B82F6",
                "status": "active",
            },
        }
        schema["components"]["schemas"]["AchievementAwardCreate"]["example"] = {
            "achievement_id": "00000000-0000-4000-8000-000000000001",
            "employee_id": "00000000-0000-4000-8000-000000000002",
            "reason": "Ручная выдача из панели Boost",
        }
        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi
