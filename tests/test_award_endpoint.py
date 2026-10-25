"""Проверки API выдачи без обращения к Registry.

Бизнес-проверки сохраняются. Успешный результат читается
из первого элемента data стандартного конверта.
"""

import asyncio
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx

from app.config import settings
from app.libs.auth.schema import AccessLevel, AuthConfig, DebugMode
from app.main import app
from app.schemas.achievement import Achievement, AchievementMeta
from app.schemas.achievement_award import RegistryAwardResult
from app.schemas.base.token_schemas import TokenInfo


class AwardEndpointTests(unittest.TestCase):
    def setUp(self):
        self.project_id = uuid4()
        self.achievement_id = uuid4()
        self.employee_id = uuid4()
        self.admin_id = uuid4()
        self.organization_id = uuid4()

        self.context = TokenInfo(
            project_id=self.project_id,
            user_id=self.admin_id,
            permissions={"award.issue"},
            organizations=[str(self.organization_id)],
        )

        self.achievement = Achievement(
            id=self.achievement_id,
            project_id=self.project_id,
            name="Первый шаг",
            data={"status": "active"},
            meta=AchievementMeta(status="active"),
        )

    def request(self, achievement=None, context=None):
        """Запускает настоящий сервис с подменёнными зависимостями."""

        created = RegistryAwardResult(
            id=uuid4(),
            project_id=self.project_id,
            object_type="boost_achievement_award",
            object_item=self.achievement_id,
            object_code=f"boost_award_{uuid4().hex}",
            created_date=datetime.now(timezone.utc),
            meta={"status": "active"},
            data={
                "employee_id": str(self.employee_id),
                "granted_by": str(self.admin_id),
                "reason": "За первое задание",
            },
        )

        async def run():
            with (
                patch(
                    "app.services.achievements.award_service."
                    "settings.AUTH_ENABLED",
                    True,
                ),
                patch(
                    "app.services.achievements.award_service.token_info",
                    return_value=context or self.context,
                ),
                patch(
                    "app.services.achievements.award_service."
                    "achievement_registry_client.get",
                    new_callable=AsyncMock,
                    return_value=achievement or self.achievement,
                ) as get,
                patch(
                    "app.services.achievements.award_service."
                    "achievement_award_service.validate_recipient",
                    new_callable=AsyncMock,
                ) as recipient,
                patch(
                    "app.services.achievements.award_service."
                    "award_registry_client.create",
                    new_callable=AsyncMock,
                    return_value=created,
                ) as create,
            ):
                app.state.auth_config = AuthConfig(
                    debug_mode=DebugMode.PROD,
                    permissions={
                        "issue_achievement_award": AccessLevel.GRANTED,
                    },
                )

                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://testserver",
                ) as client:
                    response = await client.post(
                        "/achievement-awards",
                        json={
                            "achievement_id": str(self.achievement_id),
                            "employee_id": str(self.employee_id),
                            "reason": "За первое задание",
                        },
                    )

                return response, get, recipient, create

        return asyncio.run(run())

    def test_success_passes_verified_identity_to_registry(self):
        response, get, recipient, create = self.request()

        self.assertEqual(response.status_code, 201, response.text)

        # Проверяем новый внешний конверт, сохраняя прежние
        # проверки идентичности получателя и администратора.
        body = response.json()

        self.assertEqual(
            set(body),
            {"detail", "data", "info"},
        )
        self.assertEqual(body["detail"]["code"], "OK")
        self.assertTrue(body["detail"]["message"])
        self.assertIsInstance(body["data"], list)
        self.assertEqual(len(body["data"]), 1)
        self.assertEqual(
            body["info"]["api_version"],
            settings.VERSION,
        )

        data = body["data"][0]

        self.assertEqual(
            data["employee_id"],
            str(self.employee_id),
        )
        self.assertEqual(
            data["granted_by"],
            str(self.admin_id),
        )
        self.assertEqual(
            data["achievement_id"],
            str(self.achievement_id),
        )

        recipient.assert_awaited_once()
        self.assertEqual(
            recipient.await_args.kwargs["organization_id"],
            self.organization_id,
        )

        get.assert_awaited_once()
        create.assert_awaited_once()

        self.assertEqual(
            create.await_args.kwargs["project_id"],
            self.project_id,
        )
        self.assertEqual(
            create.await_args.kwargs["granted_by"],
            self.admin_id,
        )

    def test_other_project_never_creates_award(self):
        achievement = self.achievement.model_copy(
            update={"project_id": uuid4()},
        )

        response, _, recipient, create = self.request(
            achievement=achievement,
        )

        self.assertEqual(response.status_code, 404)
        recipient.assert_not_awaited()
        create.assert_not_awaited()

    def test_draft_never_creates_award(self):
        achievement = self.achievement.model_copy(
            update={"data": {"status": "draft"}},
        )

        response, _, recipient, create = self.request(
            achievement=achievement,
        )

        self.assertEqual(response.status_code, 422)
        recipient.assert_not_awaited()
        create.assert_not_awaited()

    def test_inactive_achievement_never_creates_award(self):
        """Техническое удаление запрещает выдачу активной ачивки."""

        achievement = self.achievement.model_copy(
            update={"meta": AchievementMeta(status="inactive")},
        )

        # Бизнес-статус намеренно остаётся active:
        # проверяем запрет по техническому статусу Registry.
        self.assertEqual(achievement.data["status"], "active")

        response, get, recipient, create = self.request(
            achievement=achievement,
        )

        self.assertEqual(response.status_code, 422)
        get.assert_awaited_once()
        recipient.assert_not_awaited()
        create.assert_not_awaited()

    def test_missing_identity_never_creates_award(self):
        context = self.context.model_copy(
            update={"user_id": None},
        )

        response, get, recipient, create = self.request(
            context=context,
        )

        self.assertEqual(response.status_code, 403)
        get.assert_not_awaited()
        recipient.assert_not_awaited()
        create.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
