"""Проверки создания ачивки через HTTP без записи в Registry.

Для каждого теста создаётся отдельное FastAPI-приложение:
- подключается настоящий роутер ачивок;
- задаётся тестовая конфигурация с открытым доступом;
- подключаются middleware контекста и обработчики исключений.

Production-приложение и его lifespan не используются.
Внешние HTTP-клиенты и доставка логов не запускаются.

В успешном сценарии вызывается реальный метод сервиса create.
Подменяется только операция создания в клиенте Registry,
а контекст проекта и аккаунта задаётся локальными настройками.

Оба HTTP-запроса передают обязательный заголовок Project-ID.
Проверки настоящей авторизации остаются в отдельных тестах.
"""

import asyncio
import importlib
import json
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI

from app.config import settings
from app.exception_handlers import register_exception_handlers
from app.libs.auth.schema import AuthConfig, DebugMode
from app.libs.nestorlog.context import clear_context
from app.libs.session_context import SessionContextMiddleware
from app.schemas.achievement import Achievement, AchievementCreate


# Получаем модуль явно, чтобы использовать тот же экземпляр сервиса,
# к которому обращается настоящий обработчик HTTP-запроса.
router_module = importlib.import_module(
    "app.routers.achievements"
)
achievement_service = router_module.achievement_service


CATALOG_PATH = (
    Path(__file__).resolve().parents[1]
    / "fixtures"
    / "boost_achievements_catalog.json"
)
PROJECT_ID = UUID("2c03471b-7792-4f9a-aa8a-6811810959f0")
ACCOUNT_ID = UUID("03d8b795-d343-4d92-aabd-ae5a59b5cd78")


class AchievementCreateTests(unittest.TestCase):
    """Проверяет HTTP-ответ и реальный сервисный путь до Registry."""

    def setUp(self):
        """Подготовить изолированное приложение для каждого теста."""
        clear_context()
        self.addCleanup(clear_context)

        self.app = FastAPI()

        # Конфигурация относится только к тестовому приложению.
        # Если на роутере уже установлен декоратор авторизации,
        # он найдёт auth_config и разрешит открытый тестовый метод.
        # Production-конфигурация доступа не изменяется.
        self.app.state.auth_config = AuthConfig(
            debug_mode=DebugMode.DEV,
            permissions={},
            groups={},
        )

        self.app.add_middleware(SessionContextMiddleware)
        self.app.include_router(router_module.router)
        register_exception_handlers(self.app)

    def test_create_first_step_through_fastapi(self):
        """Корректный запрос создаёт ачивку через реальный сервис."""
        entries = json.loads(
            CATALOG_PATH.read_text(encoding="utf-8"),
        )["achievements"]
        first_step = next(
            item for item in entries
            if item["name"] == "Первый шаг"
        )

        payload = {
            "name": first_step["name"],
            "object_code": first_step["object_code"],
            "data": {
                "description": first_step["description"],
            },
        }
        created = Achievement(
            id=uuid4(),
            project_id=PROJECT_ID,
            account_id=ACCOUNT_ID,
            name=first_step["name"],
            object_code=first_step["object_code"],
            data=payload["data"],
        )

        async def check_request():
            # Эти настройки задают локальный контекст сервисного
            # метода. Они не снимают уже установленный декоратор
            # авторизации: для него выше задан отдельный auth_config.
            #
            # Все изменения настроек снимаются при выходе из with.
            with (
                patch.object(settings, "ENVIRONMENT", "local"),
                patch.object(settings, "AUTH_ENABLED", False),
                patch.object(
                    settings,
                    "LOCAL_TEST_PROJECT_ID",
                    PROJECT_ID,
                ),
                patch.object(
                    settings,
                    "LOCAL_TEST_ACCOUNT_ID",
                    ACCOUNT_ID,
                ),
                patch.object(
                    achievement_service.registry_client,
                    "create",
                    new_callable=AsyncMock,
                    return_value=created,
                ) as create,
            ):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=self.app),
                    base_url="http://testserver",
                ) as client:
                    # HTTP-контракт требует заголовок независимо
                    # от локального контекста сервисного метода.
                    response = await client.post(
                        "/achievements",
                        headers={"Project-ID": str(PROJECT_ID)},
                        json=payload,
                    )

                self.assertEqual(
                    response.status_code,
                    201,
                    response.text,
                )

                body = response.json()

                self.assertEqual(
                    set(body),
                    {"detail", "data", "info"},
                )
                self.assertEqual(body["detail"]["code"], "OK")
                self.assertEqual(len(body["data"]), 1)
                self.assertEqual(
                    body["data"][0]["id"],
                    str(created.id),
                )
                self.assertEqual(
                    body["data"][0]["name"],
                    first_step["name"],
                )
                self.assertEqual(
                    body["info"]["api_version"],
                    settings.VERSION,
                )

                # Сервисный метод не подменяется.
                # Проверяем фактически переданную клиенту Registry
                # модель, включая контекст и предметные поля.
                create.assert_awaited_once()
                sent = create.await_args.args[1]

                self.assertIsInstance(sent, AchievementCreate)
                self.assertEqual(sent.project_id, PROJECT_ID)
                self.assertEqual(sent.account_id, ACCOUNT_ID)
                self.assertEqual(sent.name, payload["name"])
                self.assertEqual(
                    sent.object_code,
                    payload["object_code"],
                )
                self.assertEqual(sent.data, payload["data"])
                self.assertIsNone(sent.user_id)

        asyncio.run(check_request())

    def test_invalid_payload_is_rejected_before_registry(self):
        """Некорректное тело отклоняется до обращения к Registry."""
        async def check_request():
            with patch.object(
                achievement_service.registry_client,
                "create",
                new_callable=AsyncMock,
            ) as create:
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=self.app),
                    base_url="http://testserver",
                ) as client:
                    # Заголовок корректен: отсутствие Project-ID
                    # не должно маскировать проверку тела запроса.
                    response = await client.post(
                        "/achievements",
                        headers={"Project-ID": str(PROJECT_ID)},
                        json={"object_item": "not-a-uuid"},
                    )

                self.assertEqual(
                    response.status_code,
                    400,
                    response.text,
                )
                self.assertEqual(
                    set(response.json()),
                    {"detail"},
                )
                create.assert_not_awaited()

        asyncio.run(check_request())


if __name__ == "__main__":
    unittest.main()
