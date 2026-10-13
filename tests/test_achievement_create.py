"""Проверяем создание ачивки через FastAPI без записи в Registry."""

import asyncio
import json
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import httpx

from app.config import settings
from app.main import app
from app.schemas.achievement import Achievement, AchievementCreate
from app.services.achievements.service import achievement_service


CATALOG_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "boost_achievements_catalog.json"
PROJECT_ID = UUID("2c03471b-7792-4f9a-aa8a-6811810959f0")
ACCOUNT_ID = UUID("03d8b795-d343-4d92-aabd-ae5a59b5cd78")


class AchievementCreateTests(unittest.TestCase):
    def test_create_first_step_through_fastapi(self):
        entries = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["achievements"]
        first_step = next(item for item in entries if item["name"] == "Первый шаг")

        payload = {
            "name": first_step["name"],
            "object_code": first_step["object_code"],
            "data": {"description": first_step["description"]},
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
            # Отвечаем вместо Registry, чтобы тест не создавал запись во внешнем сервисе.
            with (
                patch.object(settings, "ENVIRONMENT", "local"),
                patch.object(settings, "AUTH_ENABLED", False),
                patch.object(settings, "LOCAL_TEST_PROJECT_ID", PROJECT_ID),
                patch.object(settings, "LOCAL_TEST_ACCOUNT_ID", ACCOUNT_ID),
                patch.object(achievement_service.registry_client, "create", new_callable=AsyncMock) as create,
            ):
                create.return_value = created
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://testserver",
                ) as client:
                    response = await client.post("/achievements", json=payload)

                self.assertEqual(response.status_code, 201)
                self.assertEqual(response.json()["name"], "Первый шаг")
                create.assert_awaited_once()
                sent = create.call_args.args[1]
                self.assertIsInstance(sent, AchievementCreate)
                self.assertEqual(sent.project_id, PROJECT_ID)
                self.assertEqual(sent.account_id, ACCOUNT_ID)
                self.assertEqual(sent.name, payload["name"])
                self.assertEqual(sent.object_code, payload["object_code"])
                self.assertEqual(sent.data, payload["data"])
                self.assertIsNone(sent.user_id)

        asyncio.run(check_request())

    def test_invalid_payload_is_rejected_before_registry(self):
        async def check_request():
            with patch.object(achievement_service.registry_client, "create", new_callable=AsyncMock) as create:
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://testserver",
                ) as client:
                    response = await client.post("/achievements", json={"object_item": "not-a-uuid"})

                self.assertEqual(response.status_code, 400)
                create.assert_not_awaited()

        asyncio.run(check_request())


if __name__ == "__main__":
    unittest.main()
