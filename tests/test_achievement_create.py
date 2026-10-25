"""Проверки создания ачивки через HTTP без записи в Registry.

Существующие проверки предметного запроса сохраняются.
Изменяется только извлечение созданного объекта из HTTP-конверта.
Запускать с AUTH_ENABLED=false.
"""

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


CATALOG_PATH = (
    Path(__file__).resolve().parents[1]
    / "fixtures"
    / "boost_achievements_catalog.json"
)
PROJECT_ID = UUID("2c03471b-7792-4f9a-aa8a-6811810959f0")
ACCOUNT_ID = UUID("03d8b795-d343-4d92-aabd-ae5a59b5cd78")


class AchievementCreateTests(unittest.TestCase):
    """Проверяет внешний ответ и реальный сервисный путь до Registry."""

    def test_create_first_step_through_fastapi(self):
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
            # Подменяем только Registry, сохраняя бизнес-метод create.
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
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://testserver",
                ) as client:
                    response = await client.post(
                        "/achievements",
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

                # Проверки запроса к Registry не ослабляются:
                # проект и аккаунт берутся из контекста сервиса,
                # а предметные поля сохраняют исходные значения.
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
        async def check_request():
            with patch.object(
                achievement_service.registry_client,
                "create",
                new_callable=AsyncMock,
            ) as create:
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://testserver",
                ) as client:
                    response = await client.post(
                        "/achievements",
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
