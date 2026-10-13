# Проверки контракта выдачи без записи в Registry.

import asyncio
import unittest
from datetime import datetime, timezone
from uuid import UUID, uuid4
from unittest.mock import AsyncMock, patch

from app.schemas.achievement_award import (
    AchievementAwardCreate,
    RegistryAwardResult,
    to_achievement_award,
)
from app.services.registry.award_client import AwardRegistryClient


class AwardContractTests(unittest.TestCase):
    def test_create_request_has_no_administrator_or_project_id(self):
        payload = AchievementAwardCreate(
            achievement_id=uuid4(),
            employee_id=uuid4(),
            reason="За помощь команде",
        )
        self.assertEqual(
            set(payload.model_dump()),
            {"achievement_id", "employee_id", "reason"},
        )

    def test_registry_result_converts_to_award(self):
        achievement_id = uuid4()
        employee_id = uuid4()
        admin_id = uuid4()
        issued_at = datetime.now(timezone.utc)
        result = RegistryAwardResult(
            id=uuid4(),
            project_id=uuid4(),
            object_type="boost_achievement_award",
            object_item=achievement_id,
            object_code=f"boost_award_{uuid4().hex}",
            created_date=issued_at,
            meta={"status": "active"},
            data={
                "employee_id": str(employee_id),
                "granted_by": str(admin_id),
                "reason": "За помощь команде",
            },
        )

        award = to_achievement_award(result)

        self.assertEqual(award.achievement_id, achievement_id)
        self.assertEqual(award.employee_id, employee_id)
        self.assertEqual(award.granted_by, admin_id)
        self.assertEqual(award.granted_at, issued_at)
        self.assertEqual(award.reason, "За помощь команде")

    def test_wrong_object_type_is_rejected(self):
        result = RegistryAwardResult(
            id=uuid4(),
            project_id=uuid4(),
            object_type="other_type",
            object_item=uuid4(),
            object_code="other",
            created_date=datetime.now(timezone.utc),
            data={"employee_id": str(uuid4()), "granted_by": str(uuid4())},
        )
        with self.assertRaises(ValueError):
            to_achievement_award(result)

    def test_registry_client_reads_results_with_project_filter(self):
        project_id = uuid4()
        achievement_id = uuid4()
        mock_request = object()
        client = AwardRegistryClient(base_url="https://registry.test/api")

        async def check():
            with patch(
                "app.services.registry.award_client.interact_with_registry",
                new_callable=AsyncMock,
                return_value=[],
            ) as registry:
                result = await client.list(
                    mock_request,
                    project_id=project_id,
                    achievement_id=achievement_id,
                )
                self.assertEqual(result, [])
                registry.assert_awaited_once()
                kwargs = registry.call_args.kwargs
                self.assertEqual(kwargs["registry_name"], "results")
                self.assertEqual(
                    kwargs["params"],
                    {
                        "project_id": str(project_id),
                        "object_type": "boost_achievement_award",
                        "object_item": str(achievement_id),
                    },
                )

        asyncio.run(check())


if __name__ == "__main__":
    unittest.main()
