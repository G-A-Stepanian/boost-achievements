"""Проверки клиента Registry для фактов выдачи ачивок."""

import asyncio
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
)
from app.schemas.achievement_award import RegistryAwardResult
from app.services.base.utils import Method
from app.services.registry.award_client import AwardRegistryClient


class AwardRegistryClientTests(unittest.TestCase):
    """Проверки создания и чтения фактов выдачи."""

    def setUp(self):
        self.project_id = uuid4()
        self.achievement_id = uuid4()
        self.employee_id = uuid4()
        self.admin_id = uuid4()
        self.request = object()

        self.client = AwardRegistryClient(
            base_url="https://registry.test/api",
        )

    def make_award_payload(
        self,
        *,
        award_id=None,
        project_id=None,
        achievement_id=None,
        employee_id=None,
        granted_by=None,
        reason="Заслуга",
    ) -> dict:
        award_id = award_id or uuid4()

        return {
            "id": str(award_id),
            "project_id": str(project_id or self.project_id),
            "object_type": "boost_achievement_award",
            "object_item": str(
                achievement_id or self.achievement_id,
            ),
            "object_code": f"boost_award_{award_id.hex}",
            "created_date": datetime.now(
                timezone.utc,
            ).isoformat(),
            "meta": {
                "status": "active",
            },
            "data": {
                "employee_id": str(employee_id or self.employee_id),
                "granted_by": str(granted_by or self.admin_id),
                "reason": reason,
            },
        }

    def test_create_sends_expected_payload(self):
        """create отправляет все обязательные поля факта выдачи."""

        async def check():
            with patch(
                "app.services.registry.award_client."
                "interact_with_registry",
                new_callable=AsyncMock,
            ) as interact:
                interact.side_effect = None

                def registry_response(**kwargs):
                    payload = kwargs["data"]
                    return {
                        **payload,
                        "created_date": datetime.now(
                            timezone.utc,
                        ).isoformat(),
                        "meta": {
                            "status": "active",
                        },
                    }

                interact.side_effect = registry_response

                result = await self.client.create(
                    self.request,
                    project_id=self.project_id,
                    achievement_id=self.achievement_id,
                    employee_id=self.employee_id,
                    granted_by=self.admin_id,
                    reason="Заслуга",
                )

            self.assertIsInstance(result, RegistryAwardResult)
            self.assertEqual(result.project_id, self.project_id)
            self.assertEqual(
                result.object_item,
                self.achievement_id,
            )
            self.assertEqual(
                result.data["employee_id"],
                str(self.employee_id),
            )
            self.assertEqual(
                result.data["granted_by"],
                str(self.admin_id),
            )
            self.assertEqual(result.data["reason"], "Заслуга")

            kwargs = interact.await_args.kwargs
            self.assertEqual(kwargs["method"], Method.POST)
            self.assertEqual(kwargs["registry_name"], "result")

            payload = kwargs["data"]
            self.assertEqual(
                payload["project_id"],
                str(self.project_id),
            )
            self.assertEqual(
                payload["object_item"],
                str(self.achievement_id),
            )
            self.assertEqual(
                payload["data"]["employee_id"],
                str(self.employee_id),
            )
            self.assertEqual(
                payload["data"]["granted_by"],
                str(self.admin_id),
            )
            self.assertEqual(payload["data"]["reason"], "Заслуга")

        asyncio.run(check())

    def test_create_rejects_response_with_wrong_project(self):
        """Ответ с чужим проектом не должен считаться успешным."""

        async def check():
            response = self.make_award_payload(
                project_id=uuid4(),
            )

            with patch(
                "app.services.registry.award_client."
                "interact_with_registry",
                new_callable=AsyncMock,
                return_value=response,
            ):
                with self.assertRaises(
                    IncorrectFormatInRegistryException,
                ):
                    await self.client.create(
                        self.request,
                        project_id=self.project_id,
                        achievement_id=self.achievement_id,
                        employee_id=self.employee_id,
                        granted_by=self.admin_id,
                    )

        asyncio.run(check())

    def test_create_rejects_response_with_wrong_recipient(self):
        """Ответ с другим получателем не должен считаться успешным."""

        async def check():
            response = self.make_award_payload(
                employee_id=uuid4(),
            )

            with patch(
                "app.services.registry.award_client."
                "interact_with_registry",
                new_callable=AsyncMock,
                return_value=response,
            ):
                with self.assertRaises(
                    IncorrectFormatInRegistryException,
                ):
                    await self.client.create(
                        self.request,
                        project_id=self.project_id,
                        achievement_id=self.achievement_id,
                        employee_id=self.employee_id,
                        granted_by=self.admin_id,
                    )

        asyncio.run(check())

    def test_create_rejects_invalid_response(self):
        """Некорректный ответ Registry преобразуется в ошибку формата."""

        async def check():
            with patch(
                "app.services.registry.award_client."
                "interact_with_registry",
                new_callable=AsyncMock,
                return_value={"unexpected": "response"},
            ):
                with self.assertRaises(
                    IncorrectFormatInRegistryException,
                ):
                    await self.client.create(
                        self.request,
                        project_id=self.project_id,
                        achievement_id=self.achievement_id,
                        employee_id=self.employee_id,
                        granted_by=self.admin_id,
                    )

        asyncio.run(check())

    def test_list_sends_filters_and_validates_rows(self):
        """list передаёт фильтры и проверяет каждую запись."""

        async def check():
            response = [
                self.make_award_payload(),
            ]

            with patch(
                "app.services.registry.award_client."
                "interact_with_registry",
                new_callable=AsyncMock,
                return_value=response,
            ) as interact:
                results = await self.client.list(
                    self.request,
                    project_id=self.project_id,
                    achievement_id=self.achievement_id,
                )

            self.assertEqual(len(results), 1)
            self.assertEqual(
                results[0].object_item,
                self.achievement_id,
            )

            kwargs = interact.await_args.kwargs
            self.assertEqual(kwargs["method"], Method.GET)
            self.assertEqual(kwargs["registry_name"], "results")
            self.assertEqual(
                kwargs["params"],
                {
                    "project_id": str(self.project_id),
                    "object_type": "boost_achievement_award",
                    "object_item": str(self.achievement_id),
                },
            )

        asyncio.run(check())

    def test_list_rejects_foreign_project(self):
        """Запись другого проекта не должна попадать в историю."""

        async def check():
            response = [
                self.make_award_payload(
                    project_id=uuid4(),
                ),
            ]

            with patch(
                "app.services.registry.award_client."
                "interact_with_registry",
                new_callable=AsyncMock,
                return_value=response,
            ):
                with self.assertRaises(
                    IncorrectFormatInRegistryException,
                ):
                    await self.client.list(
                        self.request,
                        project_id=self.project_id,
                    )

        asyncio.run(check())

    def test_list_rejects_wrong_achievement(self):
        """Запись другой ачивки не должна попадать в фильтрованную историю."""

        async def check():
            response = [
                self.make_award_payload(
                    achievement_id=uuid4(),
                ),
            ]

            with patch(
                "app.services.registry.award_client."
                "interact_with_registry",
                new_callable=AsyncMock,
                return_value=response,
            ):
                with self.assertRaises(
                    IncorrectFormatInRegistryException,
                ):
                    await self.client.list(
                        self.request,
                        project_id=self.project_id,
                        achievement_id=self.achievement_id,
                    )

        asyncio.run(check())

    def test_list_rejects_invalid_response(self):
        """Некорректный формат списка отклоняется."""

        async def check():
            with patch(
                "app.services.registry.award_client."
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


if __name__ == "__main__":
    unittest.main()
