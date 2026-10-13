# Проверки прав доступа и ответа Registry.

import asyncio
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.exceptions.main_exceptions import ForbiddenException
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
)
from app.libs.auth.decorators import _check_access
from app.libs.auth.schema import AccessLevel, AuthConfig, DebugMode
from app.services.registry.award_client import AwardRegistryClient


class AwardRegistryResponseTests(unittest.TestCase):
    def setUp(self):
        self.project = uuid4()
        self.achievement = uuid4()
        self.employee = uuid4()
        self.admin = uuid4()
        self.registry = AwardRegistryClient("https://registry.test/api")

    def create(self, change=None):
        async def run():
            async def registry_post(**kwargs):
                payload = kwargs["data"]
                response = {
                    **payload,
                    "created_date": datetime.now(timezone.utc).isoformat(),
                    "meta": {"status": "active"},
                }
                if change:
                    change(response)
                return response

            with patch(
                "app.services.registry.award_client.interact_with_registry",
                new_callable=AsyncMock,
                side_effect=registry_post,
            ) as call:
                result = await self.registry.create(
                    object(),
                    project_id=self.project,
                    achievement_id=self.achievement,
                    employee_id=self.employee,
                    granted_by=self.admin,
                    reason="За первое задание",
                )
                return result, call

        return asyncio.run(run())

    def test_valid_response(self):
        award, call = self.create()
        self.assertEqual(award.project_id, self.project)
        self.assertEqual(award.object_item, self.achievement)
        self.assertEqual(award.data["employee_id"], str(self.employee))
        self.assertEqual(call.await_count, 1)

    def test_wrong_project_is_rejected(self):
        with self.assertRaises(IncorrectFormatInRegistryException):
            self.create(lambda r: r.update(project_id=str(uuid4())))

    def test_wrong_achievement_is_rejected(self):
        with self.assertRaises(IncorrectFormatInRegistryException):
            self.create(lambda r: r.update(object_item=str(uuid4())))

    def test_wrong_recipient_is_rejected(self):
        with self.assertRaises(IncorrectFormatInRegistryException):
            self.create(lambda r: r["data"].update(employee_id=str(uuid4())))

    def test_wrong_administrator_is_rejected(self):
        with self.assertRaises(IncorrectFormatInRegistryException):
            self.create(lambda r: r["data"].update(granted_by=str(uuid4())))

    def test_wrong_object_type_is_rejected(self):
        with self.assertRaises(IncorrectFormatInRegistryException):
            self.create(lambda r: r.update(object_type="other"))

    def test_wrong_object_code_is_rejected(self):
        with self.assertRaises(IncorrectFormatInRegistryException):
            self.create(lambda r: r.update(object_code="other"))

    def test_wrong_reason_is_rejected(self):
        with self.assertRaises(IncorrectFormatInRegistryException):
            self.create(lambda r: r["data"].update(reason="Другое"))

    def test_missing_data_is_rejected(self):
        with self.assertRaises(IncorrectFormatInRegistryException):
            self.create(lambda r: r.pop("data"))


class AwardPermissionTests(unittest.TestCase):
    def run_access(self, *, permissions=None, token="token", valid=True):
        config = AuthConfig(
            debug_mode=DebugMode.PROD,
            permissions={"issue_achievement_award": AccessLevel.GRANTED},
        )
        request = SimpleNamespace(
            app=SimpleNamespace(state=SimpleNamespace(auth_config=config)),
            headers={"project-id": "project"},
        )

        async def endpoint(request):
            return "success"

        async def run():
            with (
                patch(
                    "app.libs.auth.decorators.get_token_from_request",
                    return_value=token,
                ),
                patch(
                    "app.libs.auth.decorators.get_user_auth_info",
                    return_value=SimpleNamespace(
                        project_id="project",
                        user_permissions=set(permissions or []),
                        groups=set(),
                    ),
                ),
                patch(
                    "app.libs.auth.decorators.validate_token",
                    side_effect=None if valid else ValueError("Invalid signature"),
                ),
            ):
                return await _check_access(
                    endpoint, "issue_achievement_award", request
                )

        return asyncio.run(run())

    def test_permission_granted(self):
        self.assertEqual(
            self.run_access(permissions={"issue_achievement_award"}),
            "success",
        )

    def test_missing_permission_denied(self):
        with self.assertRaises(ForbiddenException):
            self.run_access()

    def test_missing_token_denied(self):
        with self.assertRaises(ForbiddenException):
            self.run_access(token=None)

    def test_invalid_signature_denied(self):
        with self.assertRaises(ValueError):
            self.run_access(
                permissions={"issue_achievement_award"},
                valid=False,
            )


if __name__ == "__main__":
    unittest.main()
