"""Проверки клиента Registry для каталога достижений."""

import asyncio
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
)
from app.schemas.achievement import (
    Achievement,
    AchievementCreate,
    AchievementList,
    AchievementPatch,
)
from app.services.base.utils import Method
from app.services.registry.achievement_client import (
    AchievementRegistryClient,
)


class AchievementRegistryClientTests(unittest.TestCase):
    """Проверки преобразования ответов Registry."""

    def setUp(self):
        self.project_id = uuid4()
        self.achievement_id = uuid4()
        self.request = object()
        self.client = AchievementRegistryClient(
            base_url="https://registry.test/api",
        )

        self.achievement_payload = {
            "id": str(self.achievement_id),
            "project_id": str(self.project_id),
            "object_code": "boost_first_step",
            "name": "Первый шаг",
            "data": {
                "status": "active",
            },
            "meta": {
                "status": "active",
            },
        }

    def test_list_accepts_registry_envelope(self):
        """Стандартный конверт Registry преобразуется в AchievementList."""

        async def check():
            registry_response = {
                "count": 1,
                "next": None,
                "previous": None,
                "results": [self.achievement_payload],
            }

            with patch(
                "app.services.registry.achievement_client."
                "interact_with_registry",
                new_callable=AsyncMock,
                return_value=registry_response,
            ) as interact:
                result = await self.client.list(
                    self.request,
                    project_id=self.project_id,
                    limit=10,
                    offset=20,
                )

            self.assertIsInstance(result, AchievementList)
            self.assertEqual(result.count, 1)
            self.assertEqual(
                result.results[0].id,
                self.achievement_id,
            )

            kwargs = interact.await_args.kwargs
            self.assertEqual(kwargs["registry_name"], "achievements")
            self.assertEqual(
                kwargs["params"]["project_id"],
                str(self.project_id),
            )
            self.assertEqual(kwargs["params"]["meta_status"], "active")
            self.assertEqual(kwargs["params"]["limit"], 10)
            self.assertEqual(kwargs["params"]["offset"], 20)

        asyncio.run(check())

    def test_list_accepts_plain_array(self):
        """Массив объектов также поддерживается для совместимости."""

        async def check():
            with patch(
                "app.services.registry.achievement_client."
                "interact_with_registry",
                new_callable=AsyncMock,
                return_value=[self.achievement_payload],
            ) as interact:
                result = await self.client.list(
                    self.request,
                    project_id=self.project_id,
                )

            self.assertIsInstance(result, AchievementList)
            self.assertEqual(result.count, 1)
            self.assertEqual(
                result.results[0].id,
                self.achievement_id,
            )
            interact.assert_awaited_once()

        asyncio.run(check())

    def test_invalid_list_response_is_rejected(self):
        """Некорректный список Registry не должен возвращаться как успех."""

        async def check():
            with patch(
                "app.services.registry.achievement_client."
                "interact_with_registry",
                new_callable=AsyncMock,
                return_value={"results": "invalid"},
            ):
                with self.assertRaises(
                    IncorrectFormatInRegistryException,
                ):
                    await self.client.list(
                        self.request,
                        project_id=self.project_id,
                    )

        asyncio.run(check())

    def test_get_validates_achievement(self):
        """Ответ get преобразуется в Achievement."""

        async def check():
            with patch(
                "app.services.registry.achievement_client."
                "interact_with_registry",
                new_callable=AsyncMock,
                return_value=self.achievement_payload,
            ) as interact:
                result = await self.client.get(
                    self.request,
                    self.achievement_id,
                )

            self.assertIsInstance(result, Achievement)
            self.assertEqual(result.id, self.achievement_id)

            kwargs = interact.await_args.kwargs
            self.assertEqual(kwargs["registry_name"], "achievement")
            self.assertEqual(kwargs["_id"], self.achievement_id)

        asyncio.run(check())

    def test_get_invalid_response_is_rejected(self):
        """Некорректный ответ get преобразуется в ошибку Registry."""

        async def check():
            with patch(
                "app.services.registry.achievement_client."
                "interact_with_registry",
                new_callable=AsyncMock,
                return_value={"unexpected": "response"},
            ):
                with self.assertRaises(
                    IncorrectFormatInRegistryException,
                ):
                    await self.client.get(
                        self.request,
                        self.achievement_id,
                    )

        asyncio.run(check())

    def test_create_sends_payload_and_validates_response(self):
        """create передаёт данные без None-полей и валидирует ответ."""

        async def check():
            payload = AchievementCreate(
                project_id=self.project_id,
                name="Первый шаг",
                object_code="boost_first_step",
                data={"description": "Описание"},
            )

            with patch(
                "app.services.registry.achievement_client."
                "interact_with_registry",
                new_callable=AsyncMock,
                return_value=self.achievement_payload,
            ) as interact:
                result = await self.client.create(
                    self.request,
                    payload,
                )

            self.assertIsInstance(result, Achievement)

            kwargs = interact.await_args.kwargs
            self.assertEqual(kwargs["method"], Method.POST)
            self.assertEqual(kwargs["registry_name"], "achievement")
            self.assertEqual(
                kwargs["data"],
                payload.model_dump(exclude_none=True),
            )

        asyncio.run(check())

    def test_patch_sends_payload_and_validates_response(self):
        """patch передаёт изменения и валидирует ответ Registry."""

        async def check():
            payload = AchievementPatch(
                name="Обновлённая ачивка",
            )

            with patch(
                "app.services.registry.achievement_client."
                "interact_with_registry",
                new_callable=AsyncMock,
                return_value=self.achievement_payload,
            ) as interact:
                result = await self.client.patch(
                    self.request,
                    self.achievement_id,
                    payload,
                )

            self.assertIsInstance(result, Achievement)

            kwargs = interact.await_args.kwargs
            self.assertEqual(kwargs["method"], Method.PATCH)
            self.assertEqual(kwargs["registry_name"], "achievement")
            self.assertEqual(kwargs["_id"], self.achievement_id)
            self.assertEqual(
                kwargs["data"],
                payload.model_dump(exclude_none=True),
            )

        asyncio.run(check())


if __name__ == "__main__":
    unittest.main()
