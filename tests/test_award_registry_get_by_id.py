"""Проверки optional-чтения факта выдачи.

Проверяется:
- None сохраняется только как результат отсутствия;
- остальные исключения не подавляются;
- предметная схема ответа проверяется.
"""

import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
    RegistryInteractionException,
    RegistryTimeoutException,
    RegistryUnavailableException,
)
from app.schemas.achievement_award import RegistryAwardResult
from app.services.base.utils import Method
from app.services.registry.award_client import AwardRegistryClient


class AwardRegistryGetByIdTests(
    unittest.IsolatedAsyncioTestCase,
):
    """Проверить результат и проброс ошибок optional-метода."""

    def setUp(self):
        """Создать независимый клиент и идентификаторы."""

        self.award_id = uuid4()
        self.project_id = uuid4()
        self.request = object()
        self.client = AwardRegistryClient(
            "https://registry.test/api",
        )

    def make_result(self):
        """Сформировать корректный ответ одиночного Result."""

        return {
            "id": str(self.award_id),
            "project_id": str(self.project_id),
            "object_type": "boost_achievement_award",
            "object_item": str(uuid4()),
            "object_code": "test-award",
            "created_date": datetime.now(timezone.utc).isoformat(),
            "meta": {"status": "active"},
            "data": {
                "employee_id": str(uuid4()),
                "granted_by": str(uuid4()),
            },
        }

    async def test_optional_not_found_returns_none(self):
        """Клиент явно запрашивает optional-семантику GET."""

        with patch(
            "app.services.registry.award_client."
            "interact_with_registry",
            new_callable=AsyncMock,
            return_value=None,
        ) as interact:
            result = await self.client.get_by_id(
                self.request,
                award_id=self.award_id,
            )

        self.assertIsNone(result)
        interact.assert_awaited_once()

        kwargs = interact.await_args.kwargs

        self.assertEqual(kwargs["method"], Method.GET)
        self.assertEqual(
            kwargs["registry_name"],
            f"result/{self.award_id}",
        )
        self.assertIs(kwargs["raise_not_found"], False)
        self.assertIs(kwargs["active_records"], False)

    async def test_valid_result_is_validated(self):
        """Корректный ответ преобразуется в предметную модель."""

        with patch(
            "app.services.registry.award_client."
            "interact_with_registry",
            new_callable=AsyncMock,
            return_value=self.make_result(),
        ):
            result = await self.client.get_by_id(
                self.request,
                award_id=self.award_id,
            )

        self.assertIsInstance(result, RegistryAwardResult)
        self.assertEqual(result.id, self.award_id)
        self.assertEqual(result.project_id, self.project_id)

    async def test_invalid_result_is_not_none(self):
        """Ошибка предметной схемы не становится отсутствием."""

        with patch(
            "app.services.registry.award_client."
            "interact_with_registry",
            new_callable=AsyncMock,
            return_value={"unexpected": "body"},
        ):
            with self.assertRaises(
                IncorrectFormatInRegistryException,
            ):
                await self.client.get_by_id(
                    self.request,
                    award_id=self.award_id,
                )

    async def test_errors_are_propagated_without_replacement(self):
        """Ошибки зависимости и программные ошибки не подавляются."""

        errors = (
            RegistryInteractionException(upstream_status=401),
            RegistryInteractionException(upstream_status=500),
            RegistryUnavailableException(),
            RegistryTimeoutException(),
            IncorrectFormatInRegistryException(),
            RuntimeError("private-marker"),
        )

        for source in errors:
            with self.subTest(source=type(source).__name__):
                with patch(
                    "app.services.registry.award_client."
                    "interact_with_registry",
                    new_callable=AsyncMock,
                    side_effect=source,
                ) as interact:
                    with self.assertRaises(type(source)) as caught:
                        await self.client.get_by_id(
                            self.request,
                            award_id=self.award_id,
                        )

                self.assertIs(caught.exception, source)
                interact.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
