"""Проверки допустимых конфигураций операций с выдачами ачивок."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.libs.auth.schema import AccessLevel, AuthConfig, DebugMode
from app.services.achievements.award_service import AchievementAwardService


class AwardAccessModesTests(unittest.TestCase):
    PERMISSIONS = (
        "issue_achievement_award",
        "view_achievement_awards",
        "delete_achievement_award",
    )

    ENVIRONMENTS = (
        "local",
        "DEV",
        "test",
        "PROD",
    )

    MODES = (
        DebugMode.DEV,
        DebugMode.PROD,
    )

    def check_access(
        self,
        permission,
        level,
        *,
        environment="local",
        mode=DebugMode.DEV,
        enabled=True,
    ):
        config = AuthConfig(
            debug_mode=mode,
            permissions=(
                {permission: level}
                if level is not None
                else {}
            ),
            groups={},
        )
        request = SimpleNamespace(
            app=SimpleNamespace(
                state=SimpleNamespace(auth_config=config),
            ),
        )

        with (
            patch(
                "app.services.achievements.award_service.settings.AUTH_ENABLED",
                enabled,
            ),
            patch(
                "app.services.achievements.award_service.settings.ENVIRONMENT",
                environment,
            ),
        ):
            return AchievementAwardService._access_configured(
                request,
                permission,
            )

    def test_authorized_allowed_in_all_environments_and_modes(self):
        for permission in self.PERMISSIONS:
            for environment in self.ENVIRONMENTS:
                for mode in self.MODES:
                    with self.subTest(
                        permission=permission,
                        environment=environment,
                        mode=mode,
                    ):
                        self.assertTrue(
                            self.check_access(
                                permission,
                                AccessLevel.AUTHORIZED,
                                environment=environment,
                                mode=mode,
                            ),
                        )

    def test_granted_allowed_in_all_environments_and_modes(self):
        for permission in self.PERMISSIONS:
            for environment in self.ENVIRONMENTS:
                for mode in self.MODES:
                    with self.subTest(
                        permission=permission,
                        environment=environment,
                        mode=mode,
                    ):
                        self.assertTrue(
                            self.check_access(
                                permission,
                                AccessLevel.GRANTED,
                                environment=environment,
                                mode=mode,
                            ),
                        )

    def test_disabled_auth_denies_operations(self):
        for permission in self.PERMISSIONS:
            for level in (
                AccessLevel.AUTHORIZED,
                AccessLevel.GRANTED,
            ):
                for mode in self.MODES:
                    with self.subTest(
                        permission=permission,
                        level=level,
                        mode=mode,
                    ):
                        self.assertFalse(
                            self.check_access(
                                permission,
                                level,
                                environment="PROD",
                                mode=mode,
                                enabled=False,
                            ),
                        )

    def test_open_access_denies_operations(self):
        for permission in self.PERMISSIONS:
            for mode in self.MODES:
                with self.subTest(
                    permission=permission,
                    mode=mode,
                ):
                    self.assertFalse(
                        self.check_access(
                            permission,
                            AccessLevel.OPEN,
                            mode=mode,
                        ),
                    )

    def test_missing_rule_denies_operations(self):
        for permission in self.PERMISSIONS:
            for mode in self.MODES:
                with self.subTest(
                    permission=permission,
                    mode=mode,
                ):
                    self.assertFalse(
                        self.check_access(
                            permission,
                            None,
                            mode=mode,
                        ),
                    )

    def test_missing_auth_config_denies_operations(self):
        request = SimpleNamespace(
            app=SimpleNamespace(
                state=SimpleNamespace(),
            ),
        )

        with patch(
            "app.services.achievements.award_service.settings.AUTH_ENABLED",
            True,
        ):
            for permission in self.PERMISSIONS:
                with self.subTest(permission=permission):
                    self.assertFalse(
                        AchievementAwardService._access_configured(
                            request,
                            permission,
                        ),
                    )

    def test_none_auth_config_denies_operations(self):
        request = SimpleNamespace(
            app=SimpleNamespace(
                state=SimpleNamespace(auth_config=None),
            ),
        )

        with patch(
            "app.services.achievements.award_service.settings.AUTH_ENABLED",
            True,
        ):
            for permission in self.PERMISSIONS:
                with self.subTest(permission=permission):
                    self.assertFalse(
                        AchievementAwardService._access_configured(
                            request,
                            permission,
                        ),
                    )


if __name__ == "__main__":
    unittest.main()
