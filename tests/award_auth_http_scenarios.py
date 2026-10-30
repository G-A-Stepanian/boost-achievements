"""HTTP-сценарии выдачи с настоящей проверкой JWT.

Запускаются в отдельном процессе с AUTH_ENABLED=true.

Внешние клиенты подменены. Проверки токена, контекста,
организации и получателя выполняет настоящий код приложения.

Успешный факт выдачи читается из data[0] стандартного конверта.
"""

import time
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.config import settings


if not settings.AUTH_ENABLED:
    raise RuntimeError(
        "HTTP-сценарии необходимо запускать с AUTH_ENABLED=True",
    )


from app.libs.auth.schema import AccessLevel, AuthConfig, DebugMode
from app.main import app
from app.schemas.achievement import Achievement
from app.schemas.achievement_award import RegistryAwardResult
from app.schemas.corporation import Employee
from app.services.achievements.award_service import (
    achievement_award_service,
)
from app.services.registry.achievement_client import (
    achievement_registry_client,
)
from app.services.registry.award_client import award_registry_client


class AwardAuthorizationHttpTests(unittest.IsolatedAsyncioTestCase):
    """Проверки HTTP → JWT → контекст → получатель → Registry."""

    @classmethod
    def setUpClass(cls):
        cls.private_key = rsa.generate_private_key(
            public_exponent=65537,
            key_size=2048,
        )
        cls.other_private_key = rsa.generate_private_key(
            public_exponent=65537,
            key_size=2048,
        )
        cls.public_key = cls.private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("utf-8")

    def setUp(self):
        self.project_id = uuid4()
        self.achievement_id = uuid4()
        self.employee_id = uuid4()
        self.admin_id = uuid4()
        self.organization_id = uuid4()
        self.reason = "За первое задание"

        self.start_patch(
            patch.multiple(
                settings,
                AUTH_ENABLED=True,
                ENVIRONMENT="local",
                SERVICE_NAME="boost-achievements",
                JWT_ALGORITHM="RS256",
                ACCESS_TOKEN_PUBLIC_KEY=self.public_key,
            ),
        )

        # Lifespan здесь не запускается: конфигурация задаётся явно,
        # сетевые клиенты подменены на границе прикладных клиентов.
        self.start_patch(
            patch.object(
                app.state,
                "auth_config",
                AuthConfig(
                    debug_mode=DebugMode.PROD,
                    permissions={
                        "issue_achievement_award": AccessLevel.GRANTED,
                    },
                    groups={},
                ),
                create=True,
            ),
        )

        self.achievement = Achievement(
            id=self.achievement_id,
            project_id=self.project_id,
            name="Тестовая ачивка",
            object_code="boost_award_http_test",
            data={"status": "active"},
            meta={"status": "active"},
        )

        self.registry_get = AsyncMock(
            return_value=self.achievement,
        )
        self.employees_get = AsyncMock(
            return_value=[
                Employee(
                    organization_id=self.organization_id,
                    profile_id=self.employee_id,
                ),
            ],
        )
        self.registry_create = AsyncMock(
            side_effect=self.make_registry_result,
        )

        self.start_patch(
            patch.object(
                achievement_registry_client,
                "get",
                self.registry_get,
            ),
        )
        self.start_patch(
            patch.object(
                achievement_award_service.corporation,
                "get_employees_by_organization",
                self.employees_get,
            ),
        )
        self.start_patch(
            patch.object(
                award_registry_client,
                "create",
                self.registry_create,
            ),
        )

    def start_patch(self, patcher):
        result = patcher.start()
        self.addCleanup(patcher.stop)
        return result

    @staticmethod
    async def make_registry_result(request, **kwargs):
        """Возвращает факт выдачи с данными полученного запроса."""

        award_id = uuid4()

        return RegistryAwardResult(
            id=award_id,
            project_id=kwargs["project_id"],
            object_type="boost_achievement_award",
            object_item=kwargs["achievement_id"],
            object_code=f"boost_award_{award_id.hex}",
            created_date=datetime.now(timezone.utc),
            meta={"status": "active"},
            data={
                "employee_id": str(kwargs["employee_id"]),
                "granted_by": str(kwargs["granted_by"]),
                "reason": kwargs["reason"],
            },
        )

    def make_token(
        self,
        *,
        permissions=None,
        organizations=None,
        key=None,
        expired=False,
    ):
        """Подписывает настоящий JWT тестовым приватным ключом."""

        if permissions is None:
            permissions = {
                "boost-achievements": ["issue_achievement_award"],
            }

        if organizations is None:
            organizations = [str(self.organization_id)]

        return jwt.encode(
            {
                "sub": {
                    "project_id": str(self.project_id),
                    "user_id": str(self.admin_id),
                    "permissions": permissions,
                    "organizations": organizations,
                },
                "exp": int(time.time()) + (-60 if expired else 300),
            },
            self.private_key if key is None else key,
            algorithm="RS256",
        )

    async def send_award(self, *, token=None, header_project_id=None):
        headers = {
            "Project-ID": str(
                self.project_id
                if header_project_id is None
                else header_project_id
            ),
        }

        if token is not None:
            headers["Authorization"] = f"Bearer {token}"

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            return await client.post(
                "/achievement-awards",
                headers=headers,
                json={
                    "achievement_id": str(self.achievement_id),
                    "employee_id": str(self.employee_id),
                    "reason": self.reason,
                },
            )

    def assert_denied_before_external_calls(self, response):
        """Отказ авторизации не должен запускать внешние операции."""

        self.assertEqual(response.status_code, 403, response.text)
        self.registry_get.assert_not_awaited()
        self.employees_get.assert_not_awaited()
        self.registry_create.assert_not_awaited()

    async def test_missing_token_is_denied(self):
        response = await self.send_award()
        self.assert_denied_before_external_calls(response)

    async def test_wrong_signature_is_denied(self):
        response = await self.send_award(
            token=self.make_token(key=self.other_private_key),
        )
        self.assert_denied_before_external_calls(response)

    async def test_expired_token_is_denied(self):
        response = await self.send_award(
            token=self.make_token(expired=True),
        )
        self.assert_denied_before_external_calls(response)

    async def test_missing_permission_is_denied(self):
        response = await self.send_award(
            token=self.make_token(
                permissions={"boost-achievements": []},
            ),
        )
        self.assert_denied_before_external_calls(response)

    async def test_project_mismatch_is_denied(self):
        response = await self.send_award(
            token=self.make_token(),
            header_project_id=uuid4(),
        )
        self.assert_denied_before_external_calls(response)

    async def test_empty_organizations_are_denied(self):
        response = await self.send_award(
            token=self.make_token(organizations=[]),
        )
        self.assert_denied_before_external_calls(response)

    async def test_multiple_organizations_are_denied(self):
        response = await self.send_award(
            token=self.make_token(
                organizations=[str(uuid4()), str(uuid4())],
            ),
        )
        self.assert_denied_before_external_calls(response)

    async def test_invalid_organization_uuid_is_denied(self):
        response = await self.send_award(
            token=self.make_token(
                organizations=["not-a-uuid"],
            ),
        )
        self.assert_denied_before_external_calls(response)

    async def test_foreign_employee_prevents_award_creation(self):
        self.employees_get.return_value = [
            Employee(
                organization_id=uuid4(),
                profile_id=self.employee_id,
            ),
        ]

        response = await self.send_award(
            token=self.make_token(),
        )

        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(
            response.json()["detail"]["code"],
            "EMPLOYEE_NOT_FOUND",
        )
        self.registry_get.assert_awaited_once()
        self.employees_get.assert_awaited_once()
        self.registry_create.assert_not_awaited()

    async def test_valid_token_creates_award_with_verified_identity(self):
        response = await self.send_award(
            token=self.make_token(),
        )

        self.assertEqual(response.status_code, 201, response.text)

        # Обновляется только чтение успешного HTTP-ответа.
        # Настоящие проверки JWT, контекста и получателя сохраняются.
        body = response.json()

        self.assertEqual(
            set(body),
            {"detail", "data", "info"},
        )
        self.assertEqual(body["detail"]["code"], "OK")
        self.assertTrue(body["detail"]["message"])
        self.assertIsInstance(body["data"], list)
        self.assertEqual(len(body["data"]), 1)
        self.assertEqual(
            body["info"]["api_version"],
            settings.VERSION,
        )

        payload = body["data"][0]

        self.assertEqual(
            payload["employee_id"],
            str(self.employee_id),
        )
        self.assertEqual(
            payload["granted_by"],
            str(self.admin_id),
        )
        self.assertEqual(
            payload["achievement_id"],
            str(self.achievement_id),
        )
        self.assertEqual(
            payload["reason"],
            self.reason,
        )

        self.registry_get.assert_awaited_once()
        self.assertEqual(
            self.registry_get.await_args.args[1],
            self.achievement_id,
        )

        self.employees_get.assert_awaited_once()
        self.assertEqual(
            self.employees_get.await_args.args[1],
            self.organization_id,
        )

        self.registry_create.assert_awaited_once()
        self.assertEqual(
            self.registry_create.await_args.kwargs,
            {
                "project_id": self.project_id,
                "achievement_id": self.achievement_id,
                "employee_id": self.employee_id,
                "granted_by": self.admin_id,
                "reason": self.reason,
            },
        )


if __name__ == "__main__":
    unittest.main()
