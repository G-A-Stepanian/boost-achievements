# История выдач: доступ и проверка данных Registry.

import asyncio
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx

from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
)
from app.libs.auth.schema import AccessLevel, AuthConfig, DebugMode
from app.main import app
from app.schemas.achievement_award import RegistryAwardResult
from app.schemas.base.token_schemas import TokenInfo
from app.services.registry.award_client import AwardRegistryClient


class AwardHistoryTests(unittest.TestCase):
    def setUp(self):
        self.project_id = uuid4()
        self.user_id = uuid4()
        self.achievement_id = uuid4()
        self.context = TokenInfo(project_id=self.project_id, user_id=self.user_id)

    def request(self, *, enabled=True, granted=True, rows=None):
        config = AuthConfig(
            debug_mode=DebugMode.PROD,
            permissions={"view_achievement_awards": AccessLevel.GRANTED}
            if granted else {},
        )

        async def run():
            with (
                patch("app.services.achievements.award_service.settings.AUTH_ENABLED", enabled),
                patch(
                    "app.services.achievements.award_service.token_info",
                    return_value=self.context,
                ),
                patch(
                    "app.services.achievements.award_service.award_registry_client.list",
                    new_callable=AsyncMock,
                    return_value=[] if rows is None else rows,
                ) as registry,
            ):
                app.state.auth_config = config
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://testserver",
                ) as client:
                    response = await client.get(
                        "/achievement-awards",
                        params={"achievement_id": str(self.achievement_id)},
                    )
                return response, registry

        return asyncio.run(run())

    def test_empty_history(self):
        response, registry = self.request()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"count": 0, "results": []})
        self.assertEqual(registry.await_args.kwargs["project_id"], self.project_id)
        self.assertEqual(registry.await_args.kwargs["achievement_id"], self.achievement_id)

    def test_history_denied_without_auth(self):
        response, registry = self.request(enabled=False)
        self.assertEqual(response.status_code, 403)
        registry.assert_not_awaited()

    def test_history_denied_without_granted_rule(self):
        response, registry = self.request(granted=False)
        self.assertEqual(response.status_code, 403)
        registry.assert_not_awaited()

    def test_newest_issuance_first(self):
        award_id = uuid4()
        base = {
            "project_id": self.project_id,
            "object_type": "boost_achievement_award",
            "object_item": self.achievement_id,
            "object_code": "award",
            "data": {"employee_id": str(uuid4()), "granted_by": str(self.user_id)},
        }
        old = RegistryAwardResult(
            id=uuid4(),
            created_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
            **base,
        )
        new = RegistryAwardResult(
            id=award_id,
            created_date=datetime(2026, 2, 1, tzinfo=timezone.utc),
            **base,
        )
        response, _ = self.request(rows=[old, new])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 2)
        self.assertEqual(response.json()["results"][0]["id"], str(award_id))


class AwardRegistryListTests(unittest.TestCase):
    def setUp(self):
        self.project_id = uuid4()
        self.client = AwardRegistryClient("https://registry.test/api")

    def run_list(self, payload):
        async def run():
            with patch(
                "app.services.registry.award_client.interact_with_registry",
                new_callable=AsyncMock,
                return_value=payload,
            ):
                return await self.client.list(object(), project_id=self.project_id)

        return asyncio.run(run())

    def test_empty_array_from_real_registry_format(self):
        self.assertEqual(self.run_list([]), [])

    def test_foreign_project_rejected(self):
        row = {
            "id": str(uuid4()),
            "project_id": str(uuid4()),
            "object_type": "boost_achievement_award",
            "object_item": str(uuid4()),
            "object_code": "award",
            "created_date": datetime.now(timezone.utc).isoformat(),
            "data": {"employee_id": str(uuid4()), "granted_by": str(uuid4())},
        }
        with self.assertRaises(IncorrectFormatInRegistryException):
            self.run_list([row])

    def test_invalid_response_rejected(self):
        with self.assertRaises(IncorrectFormatInRegistryException):
            self.run_list({"results": "invalid"})


if __name__ == "__main__":
    unittest.main()
