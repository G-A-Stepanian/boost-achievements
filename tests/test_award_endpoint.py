"""Проверки отсутствия отмены выдачи.

Используется отдельное FastAPI-приложение с настоящими роутерами.
Ни production-lifespan, ни внешние сервисы не запускаются.

Проверяется отсутствие операции на уровне маршрутов,
HTTP, прикладного сервиса и специализированного Registry-клиента.
"""

import importlib
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import FastAPI

from app.exception_handlers import register_exception_handlers
from app.libs.auth.schema import AuthConfig, DebugMode
from app.libs.nestorlog.context import clear_context
from app.libs.session_context import SessionContextMiddleware
from app.services.achievements.award_service import (
    AchievementAwardService,
    achievement_award_service,
)
from app.services.registry.award_client import (
    AwardRegistryClient,
    award_registry_client,
)


award_router_module = importlib.import_module(
    "app.routers.achievement_awards",
)
catalog_router_module = importlib.import_module(
    "app.routers.achievements",
)


class AwardCancellationAbsentTests(
    unittest.IsolatedAsyncioTestCase,
):
    """Убедиться, что backend больше не предоставляет отмену."""

    def setUp(self):
        """Подключить настоящие роутеры к независимому приложению."""

        clear_context()
        self.addCleanup(clear_context)

        self.project_id = uuid4()
        self.award_id = uuid4()

        self.app = FastAPI()
        self.app.state.auth_config = AuthConfig(
            debug_mode=DebugMode.PROD,
            permissions={},
            groups={},
        )
        self.app.add_middleware(SessionContextMiddleware)
        self.app.include_router(award_router_module.router)
        self.app.include_router(catalog_router_module.router)
        register_exception_handlers(self.app)

    def test_no_delete_route_for_awards(self):
        """Ни один маршрут выдач не должен принимать DELETE."""

        delete_routes = [
            route
            for route in self.app.routes
            if getattr(route, "path", "").startswith(
                "/achievement-awards"
            )
            and "DELETE" in (getattr(route, "methods", None) or set())
        ]

        self.assertEqual(delete_routes, [])

    def test_issue_history_and_template_delete_are_registered(self):
        """Удаление отмены не должно удалить действующие операции."""

        operations = {
            (method, route.path)
            for route in self.app.routes
            for method in (getattr(route, "methods", None) or set())
        }

        self.assertIn(
            ("POST", "/achievement-awards"),
            operations,
        )
        self.assertIn(
            ("GET", "/achievement-awards"),
            operations,
        )
        self.assertIn(
            ("DELETE", "/achievements/{achievement_id}"),
            operations,
        )

    async def test_delete_award_returns_404_without_registry_calls(self):
        """Удалённый endpoint возвращает 404 до вызовов Registry.

        Обе внешние границы Registry подменены на случай
        ошибочного возвращения бизнес-обработчика.
        """

        with (
            patch(
                "app.services.registry.award_client."
                "interact_with_registry",
                new_callable=AsyncMock,
            ) as award_interact,
            patch(
                "app.services.registry.achievement_client."
                "interact_with_registry",
                new_callable=AsyncMock,
            ) as achievement_interact,
        ):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app),
                base_url="http://testserver",
            ) as client:
                response = await client.delete(
                    f"/achievement-awards/{self.award_id}",
                    headers={
                        "Project-ID": str(self.project_id),
                    },
                )

        self.assertEqual(response.status_code, 404, response.text)
        award_interact.assert_not_called()
        award_interact.assert_not_awaited()
        achievement_interact.assert_not_called()
        achievement_interact.assert_not_awaited()

    def test_service_has_no_cancellation_method(self):
        """Отмена отсутствует не только в HTTP, но и в сервисе."""

        self.assertFalse(hasattr(AchievementAwardService, "delete"))
        self.assertFalse(hasattr(achievement_award_service, "delete"))

    def test_registry_client_has_no_cancellation_methods(self):
        """Клиент выдач не содержит оставшихся методов отмены."""

        for target in (AwardRegistryClient, award_registry_client):
            with self.subTest(target=type(target).__name__):
                self.assertFalse(hasattr(target, "get_by_id"))
                self.assertFalse(hasattr(target, "delete"))


if __name__ == "__main__":
    unittest.main()
