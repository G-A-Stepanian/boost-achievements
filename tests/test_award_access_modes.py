import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.libs.auth.schema import AccessLevel, AuthConfig, DebugMode
from app.services.achievements.award_service import AchievementAwardService


class AwardAccessModesTests(unittest.TestCase):
    def check_access(self, permission, level, *, environment="local", mode=DebugMode.DEV, enabled=True):
        config = AuthConfig(debug_mode=mode, permissions={permission: level} if level else {})
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(auth_config=config)))
        with (
            patch("app.services.achievements.award_service.settings.AUTH_ENABLED", enabled),
            patch("app.services.achievements.award_service.settings.ENVIRONMENT", environment),
        ):
            return AchievementAwardService._access_configured(request, permission)

    def test_authorized_on_local_and_dev(self):
        for permission in ("issue_achievement_award", "view_achievement_awards"):
            for environment in ("local", "DEV"):
                self.assertTrue(self.check_access(permission, AccessLevel.AUTHORIZED, environment=environment))

    def test_authorized_denied_outside_dev(self):
        for permission in ("issue_achievement_award", "view_achievement_awards"):
            self.assertFalse(self.check_access(permission, AccessLevel.AUTHORIZED, environment="PROD"))
            self.assertFalse(self.check_access(permission, AccessLevel.AUTHORIZED, mode=DebugMode.PROD))
            self.assertFalse(self.check_access(permission, AccessLevel.AUTHORIZED, enabled=False))

    def test_granted_and_missing_rule(self):
        for permission in ("issue_achievement_award", "view_achievement_awards"):
            self.assertTrue(self.check_access(permission, AccessLevel.GRANTED, environment="PROD", mode=DebugMode.PROD))
            self.assertFalse(self.check_access(permission, None))
            self.assertFalse(self.check_access(permission, AccessLevel.OPEN))
