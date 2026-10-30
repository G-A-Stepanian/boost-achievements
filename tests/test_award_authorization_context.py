"""Дополнительные проверки контекста выдачи и авторизации.

Покрывают сценарии, которых нет в test_award_validation.py:
отсутствие организаций, некорректный UUID организации
и несовпадение проекта токена с заголовком Project-ID.
"""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.exceptions.main_exceptions import ForbiddenException
from app.libs.auth.decorators import _check_access
from app.libs.auth.schema import AccessLevel, AuthConfig, DebugMode
from app.services.achievements.award_service import (
    AchievementAwardService,
)


class AwardAuthorizationContextTests(unittest.TestCase):
    """Проверяет контекст выдавшего перед созданием выдачи."""

    def setUp(self):
        self.corporation = AsyncMock()
        self.service = AchievementAwardService(
            corporation=self.corporation,
        )
        self.organization_id = uuid4()

    def make_request(self, granted: bool = True):
        permissions = (
            {"issue_achievement_award": AccessLevel.GRANTED}
            if granted
            else {}
        )

        return SimpleNamespace(
            app=SimpleNamespace(
                state=SimpleNamespace(
                    auth_config=AuthConfig(
                        debug_mode=DebugMode.DEV,
                        permissions=permissions,
                    ),
                ),
            ),
        )

    def run_authorization_context(self, organizations):
        """Запускает authorization_context с подменённым JWT-контекстом."""

        with (
            patch(
                "app.services.achievements.award_service."
                "settings.AUTH_ENABLED",
                True,
            ),
            patch(
                "app.services.achievements.award_service.token_info"
            ) as get_token,
        ):
            get_token.return_value.user_id = uuid4()
            get_token.return_value.organizations = organizations

            return self.service.authorization_context(
                self.make_request(),
            )

    def test_missing_organizations_is_rejected(self):
        """JWT без организаций не позволяет определить организацию выдачи."""

        with self.assertRaises(ForbiddenException):
            self.run_authorization_context([])

    def test_invalid_organization_uuid_is_rejected(self):
        """Некорректный UUID организации в JWT отклоняется."""

        with self.assertRaises(ForbiddenException):
            self.run_authorization_context(
                ["not-a-uuid"],
            )

    def test_single_valid_organization_is_accepted(self):
        """Одна корректная организация определяет контекст выдачи."""

        context, organization_id = self.run_authorization_context(
            [str(self.organization_id)],
        )

        self.assertIsNotNone(context.user_id)
        self.assertEqual(
            organization_id,
            self.organization_id,
        )


class AwardProjectMismatchTests(unittest.TestCase):
    """Проверяет отказ при несовпадении проекта токена и заголовка."""

    def run_access(self, *, token_project: str, header_project: str):
        config = AuthConfig(
            debug_mode=DebugMode.PROD,
            permissions={
                "issue_achievement_award": AccessLevel.GRANTED,
            },
        )

        request = SimpleNamespace(
            app=SimpleNamespace(
                state=SimpleNamespace(auth_config=config),
            ),
            headers={"project-id": header_project},
        )

        async def endpoint(request):
            return "success"

        async def run():
            with (
                patch(
                    "app.libs.auth.decorators.get_token_from_request",
                    return_value="token",
                ),
                patch(
                    "app.libs.auth.decorators.get_user_auth_info",
                    return_value=SimpleNamespace(
                        project_id=token_project,
                        user_permissions={
                            "issue_achievement_award",
                        },
                        groups=set(),
                    ),
                ),
                patch(
                    "app.libs.auth.decorators.validate_token",
                    return_value=None,
                ),
            ):
                return await _check_access(
                    endpoint,
                    "issue_achievement_award",
                    request,
                )

        return asyncio.run(run())

    def test_project_mismatch_is_rejected(self):
        """Токен другого проекта не может выдавать ачивки."""

        with self.assertRaises(ForbiddenException):
            self.run_access(
                token_project=str(uuid4()),
                header_project=str(uuid4()),
            )

    def test_matching_project_is_allowed(self):
        """Совпадающий проект проходит проверку декоратора."""

        project_id = str(uuid4())

        result = self.run_access(
            token_project=project_id,
            header_project=project_id,
        )

        self.assertEqual(result, "success")


if __name__ == "__main__":
    unittest.main()
