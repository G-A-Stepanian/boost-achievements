import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.exceptions.main_exceptions import ForbiddenException
from app.libs.auth.decorators import _check_access
from app.libs.auth.schema import AuthConfig, AccessLevel, DebugMode


class AuthDenialCodeTests(unittest.IsolatedAsyncioTestCase):
    async def test_denied_rule_reports_code_only_on_test(self):
        async def handler(request):
            return "ok"

        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
            auth_config=AuthConfig(debug_mode=DebugMode.PROD, permissions={})
        )), headers={})
        with patch("app.libs.auth.decorators.settings.ENVIRONMENT", "DEV"):
            with self.assertRaises(ForbiddenException) as context:
                await _check_access(handler, "get_achievements", request)
        self.assertEqual(context.exception.detail["code"], "AUTH_RULE_DENIED")

        with patch("app.libs.auth.decorators.settings.ENVIRONMENT", "PROD"):
            with self.assertRaises(ForbiddenException) as context:
                await _check_access(handler, "get_achievements", request)
        self.assertEqual(context.exception.detail["code"], "FORBIDDEN")

    async def test_project_mismatch_reports_safe_code(self):
        async def handler(request):
            return "ok"

        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
            auth_config=AuthConfig(debug_mode=DebugMode.DEV,
                permissions={"get_achievements": AccessLevel.AUTHORIZED})
        )), headers={"project-id": "expected"})
        with (
            patch("app.libs.auth.decorators.settings.ENVIRONMENT", "DEV"),
            patch("app.libs.auth.decorators.get_token_from_request", return_value="token"),
            patch("app.libs.auth.decorators.get_user_auth_info", return_value=SimpleNamespace(project_id="other")),
            self.assertRaises(ForbiddenException) as context,
        ):
            await _check_access(handler, "get_achievements", request)
        self.assertEqual(context.exception.detail["code"], "AUTH_PROJECT_MISMATCH")
