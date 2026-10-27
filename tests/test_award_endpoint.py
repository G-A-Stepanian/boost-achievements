"""Проверки API выдачи и удаления без обращения к Registry.

В этом файле тестируется HTTP-слой удаления.
Права и JWT-проверка подменяются точечно, чтобы тестировать
именно endpoint и его интеграцию с service-layer.
"""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx

from app.libs.auth.schema import AccessLevel, AuthConfig, DebugMode
from app.main import app
from app.schemas.base.token_schemas import TokenInfo
from app.config import settings


class AwardDeleteEndpointTests(unittest.TestCase):
    """Тесты HTTP endpoint удаления выдачи ачивки."""

    def setUp(self):
        self.project_id = uuid4()
        self.admin_id = uuid4()
        self.organization_id = uuid4()
        self.award_id = uuid4()

        self.context = TokenInfo(
            project_id=self.project_id,
            user_id=self.admin_id,
            permissions={"award.delete"},
            organizations=[str(self.organization_id)],
        )

    def test_delete_award_success(self):
        """Проверяет успешное удаление выдачи ачивки."""
        enabled_patch = patch.object(settings, "AUTH_ENABLED", True)
        enabled_patch.start()
        self.addCleanup(enabled_patch.stop)

        auth_patch = patch.dict(
            app.state._state,
            {
                "auth_config": AuthConfig(
                    debug_mode=DebugMode.DEV,
                    permissions={
                        "delete_achievement_award": AccessLevel.AUTHORIZED,
                    },
                    groups={},
                ),
            },
        )
        auth_patch.start()
        self.addCleanup(auth_patch.stop)


        async def scenario():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
            ) as client:
                with patch(
                    "app.libs.auth.decorators.get_token_from_request",
                    return_value="test-token",
                ), patch(
                    "app.libs.auth.decorators.get_user_auth_info",
                    return_value=SimpleNamespace(
                        project_id=self.project_id,
                        permissions={"award.delete"},
                        groups=set(),
                    ),
                ), patch(
                    "app.libs.auth.decorators.validate_token",
                    return_value=None,
                ), patch(
                    "app.services.achievements.award_service.token_info",
                    return_value=self.context,
                ), patch(
                    "app.services.achievements.award_service.award_registry_client.get_by_id",
                    new=AsyncMock(
                        return_value=type(
                            "Award",
                            (),
                            {
                                "project_id": self.project_id,
                                "object_type": "boost_achievement_award",
                            },
                        )(),
                    ),
                ), patch(
                    "app.services.achievements.award_service.award_registry_client.delete",
                    new=AsyncMock(return_value=None),
                ) as delete_mock:
                    response = await client.delete(
                        f"/achievement-awards/{self.award_id}",
                        headers={
                            "Authorization": "Bearer test-token",
                            "project-id": str(self.project_id),
                        },
                    )

                self.assertEqual(response.status_code, 200)

                body = response.json()
                self.assertEqual(body["detail"]["code"], "OK")
                self.assertEqual(
                    body["detail"]["message"],
                    "Выдача ачивки удалена",
                )
                self.assertEqual(body["data"], [])
                delete_mock.assert_awaited_once()

        asyncio.run(scenario())
