"""Дополнение OpenAPI-схемы для Swagger UI.

Модуль добавляет:
- названия и описания существующих HTTP-операций;
- пояснения полей моделей;
- примеры запросов;
- описание Bearer-авторизации защищённых операций.

Обязательный заголовок Project-ID описывается зависимостями
маршрутов и попадает в OpenAPI автоматически. Повторно добавлять
его в этом модуле не нужно.

Изображение ачивки передаётся готовой ссылкой в data.image_url.
Клиент предварительно загружает файл в файловое хранилище.
Операции загрузки и отдельного прикрепления файла здесь
не описываются.

Модуль не выполняет проверку JWT, валидацию ссылок, загрузку файлов
или обращения к Registry. Эти описания не заменяют runtime-проверки.
"""

from copy import deepcopy

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi


# Дополнительные названия и описания существующих операций.
# Ключ состоит из HTTP-метода в нижнем регистре и пути.
# Запись в этом словаре не создаёт маршрут приложения.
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
        "внутри `data`. Для изображения сначала загрузите файл "
        "непосредственно в файловое хранилище, получите ссылку "
        "из успешного ответа и передайте её в `data.image_url`. "
        "Сервис ачивок принимает JSON, а не файл.",
    ),
    ("patch", "/achievements/{achievement_id}"): (
        "Обновить ачивку",
        "Частичное обновление ачивки. Передавайте только изменяемые поля. "
        "Для замены изображения предварительно загрузите новый файл "
        "в файловое хранилище и передайте полученную ссылку "
        "в `data.image_url`. Отдельная операция прикрепления "
        "изображения не требуется.",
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
}


# Дополнительные пояснения полей существующих моделей ответов.
# Ключ первого уровня соответствует имени модели в components.schemas.
# Описания не меняют типы, обязательность и правила валидации полей.
FIELDS = {
    "Achievement": {
        "id": "Уникальный идентификатор ачивки",
        "object_code": "Стабильный код ачивки",
        "data": (
            "Бизнес-атрибуты ачивки. Поле image_url внутри data "
            "содержит готовую ссылку на изображение, полученную "
            "клиентом после загрузки файла в файловое хранилище."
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


# Примеры нужны только для отображения в Swagger.
# URL изображения является демонстрационным: в реальном запросе
# клиент подставляет ссылку из успешного ответа файлового хранилища.
# Примеры не запускают загрузку и не участвуют в валидации запроса.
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


# Пути существующих бизнес-операций с проверкой авторизации.
# Для операций этих путей Swagger должен передавать Bearer-токен.
# /health не включён: требование Bearer для него не добавляется.
# Удалённые файловые пути здесь отсутствуют.
PROTECTED_PATHS = {
    "/achievements",
    "/achievements/{achievement_id}",
    "/achievement-awards",
    "/achievement-awards/{award_id}",
}


# В объекте OpenAPI Path Item могут находиться не только операции,
# но и служебные ключи, например parameters или summary.
# Только перечисленные ключи обрабатываются как HTTP-операции.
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


def setup_openapi_docs(app: FastAPI) -> None:
    """Подключить генератор дополненной OpenAPI-схемы.

    Аргументы:
        app:
            Экземпляр FastAPI с уже подключёнными маршрутизаторами.

    Функция назначает вложенный генератор в app.openapi.
    Маршруты, обработчики, зависимости и авторизация приложения
    при этом не изменяются.
    """

    def custom_openapi():
        """Сформировать или вернуть закэшированную OpenAPI-схему.

        Порядок работы:
        1. Вернуть готовую схему, если она уже закэширована.
        2. Получить стандартную схему по маршрутам приложения.
        3. Добавить описание Bearer и требования защищённых операций.
        4. Дополнить описания операций, полей и примеры запросов.
        5. Сохранить результат в кэше FastAPI.

        Заголовок Project-ID остаётся таким, каким его сформировали
        зависимости маршрутов. Файловые маршруты не создаются,
        не скрываются и не удаляются этим генератором.
        """
        # Сохраняем существующее кэширование FastAPI.
        # Для получения новой схемы после замены кода следует
        # перезапустить процесс приложения.
        if app.openapi_schema:
            return app.openapi_schema

        # Источник путей, параметров и моделей — реальные маршруты.
        # Вызов сохраняет прежний набор аргументов генерации.
        schema = get_openapi(
            title=app.title,
            version=app.version,
            routes=app.routes,
        )

        # BearerAuth нужен Swagger для формирования Authorization.
        # Описание схемы не выполняет проверку JWT и не заменяет auth.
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
                "Введите только JWT, без префикса Bearer. "
                "Swagger UI добавит префикс автоматически. "
                "В заголовке Project-ID укажите UUID проекта, "
                "соответствующий проекту токена."
            ),
        }

        # Добавляем прежнее требование Bearer только к операциям
        # существующих защищённых путей. Project-ID не дублируем.
        for path, path_item in schema.get("paths", {}).items():
            if path not in PROTECTED_PATHS:
                continue

            for method, operation in path_item.items():
                if method not in HTTP_METHODS:
                    continue

                requirements = operation.setdefault("security", [])
                bearer_requirement = {"BearerAuth": []}

                if bearer_requirement not in requirements:
                    requirements.append(bearer_requirement)

        # Дополняем только реально присутствующие операции.
        # Для операций без записи в METHODS сохраняется описание,
        # сформированное FastAPI из соответствующего роутера.
        for (method, path), (summary, description) in METHODS.items():
            operation = schema["paths"].get(path, {}).get(method)

            if not operation:
                continue

            operation["summary"] = summary
            operation["description"] = description

        # Добавляем пояснения только существующим полям моделей.
        # Отсутствующая модель или поле не создаются искусственно.
        for model_name, field_descriptions in FIELDS.items():
            model_schema = schema["components"]["schemas"].get(
                model_name
            )

            if not model_schema:
                continue

            properties = model_schema.get("properties", {})

            for field_name, description in field_descriptions.items():
                if field_name in properties:
                    properties[field_name]["description"] = description

        # Пример относится к внешней модели запроса создания.
        # deepcopy исключает совместное использование вложенных
        # изменяемых объектов константы и сгенерированной схемы.
        achievement_create_schema = schema["components"]["schemas"].get(
            "AchievementCreateRequest"
        )

        if achievement_create_schema:
            achievement_create_schema["example"] = deepcopy(
                EXAMPLES["AchievementCreateRequest"]
            )

        # Сохраняем существующий пример выдачи ачивки.
        award_create_schema = schema["components"]["schemas"].get(
            "AchievementAwardCreate"
        )

        if award_create_schema:
            award_create_schema["example"] = deepcopy(
                EXAMPLES["AchievementAwardCreate"]
            )

        # Пример ответа загрузки файла больше не добавляется:
        # соответствующая операция удалена из сервиса ачивок.
        app.openapi_schema = schema
        return schema

    # Это назначение генератора, а не декоратор HTTP-обработчика.
    # Реальные маршруты и их декораторы остаются без изменений.
    app.openapi = custom_openapi
