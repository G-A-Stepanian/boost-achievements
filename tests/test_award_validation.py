# Проверки сотрудника и администратора без внешних запросов.

import asyncio
import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
from app.libs.auth.schema import AuthConfig, AccessLevel, DebugMode
from uuid import uuid4

from app.exceptions.main_exceptions import ForbiddenException, NotFoundException
from app.schemas.corporation import Employee, ProfileData
from app.services.achievements.award_service import AchievementAwardService


class AwardValidationTests(unittest.TestCase):
    def setUp(self):
        self.corporation = AsyncMock()
        self.service = AchievementAwardService(corporation=self.corporation)
        self.profile_id = uuid4()
        self.organization_id = uuid4()

    @staticmethod
    def auth_request(granted=True):
        permissions = {"issue_achievement_award": AccessLevel.GRANTED} if granted else {}
        return SimpleNamespace(
            app=SimpleNamespace(
                state=SimpleNamespace(
                    auth_config=AuthConfig(debug_mode=DebugMode.DEV, permissions=permissions)
                )
            )
        )

    def validate(self):
        return asyncio.run(
            self.service.validate_recipient(
                object(),
                profile_id=self.profile_id,
                organization_id=self.organization_id,
            )
        )

    def test_recipient_is_in_organization(self):
        self.corporation.get_employees_by_organization.return_value = [
            Employee(profile_data=ProfileData(profile_id=self.profile_id)),
        ]
        self.validate()
        self.corporation.get_employees_by_organization.assert_awaited_once()

    def test_recipient_not_found(self):
        self.corporation.get_employees_by_organization.return_value = [
            Employee(profile_data=ProfileData(profile_id=uuid4())),
        ]
        with self.assertRaises(NotFoundException):
            self.validate()

    def test_recipient_with_top_level_profile_id(self):
        self.corporation.get_employees_by_organization.return_value = [
            Employee(profile_id=self.profile_id),
        ]
        self.validate()

    def test_issuing_requires_authentication(self):
        with patch("app.services.achievements.award_service.settings.AUTH_ENABLED", False):
            with self.assertRaises(ForbiddenException):
                self.service.authorization_context(self.auth_request())

    def test_missing_permission_configuration_is_rejected(self):
        with (
            patch("app.services.achievements.award_service.settings.AUTH_ENABLED", True),

        ):
            with self.assertRaises(ForbiddenException):
                self.service.authorization_context(self.auth_request(granted=False))

    def test_missing_right_is_rejected(self):
        with patch("app.services.achievements.award_service.settings.AUTH_ENABLED", True):
            with self.assertRaises(ForbiddenException):
                self.service.authorization_context(self.auth_request(granted=False))

    def test_missing_administrator_id_is_rejected(self):
        with (
            patch("app.services.achievements.award_service.settings.AUTH_ENABLED", True),
            patch("app.services.achievements.award_service.token_info") as get_token,
        ):
            get_token.return_value.user_id = None
            with self.assertRaises(ForbiddenException):
                self.service.authorization_context(self.auth_request())

    def test_ambiguous_organization_is_rejected(self):
        with (
            patch("app.services.achievements.award_service.settings.AUTH_ENABLED", True),
            patch("app.services.achievements.award_service.token_info") as get_token,
        ):
            get_token.return_value.user_id = uuid4()
            get_token.return_value.permissions = {"award.issue"}
            get_token.return_value.organizations = [str(uuid4()), str(uuid4())]
            with self.assertRaises(ForbiddenException):
                self.service.authorization_context(self.auth_request())

    def test_authorization_context_returns_verified_ids(self):
        administrator_id = uuid4()
        with (
            patch("app.services.achievements.award_service.settings.AUTH_ENABLED", True),
            patch("app.services.achievements.award_service.token_info") as get_token,
        ):
            get_token.return_value.user_id = administrator_id
            get_token.return_value.permissions = {"award.issue"}
            get_token.return_value.organizations = [str(self.organization_id)]
            context, org = self.service.authorization_context(self.auth_request())
            self.assertEqual(context.user_id, administrator_id)
            self.assertEqual(org, self.organization_id)


if __name__ == "__main__":
    unittest.main()
