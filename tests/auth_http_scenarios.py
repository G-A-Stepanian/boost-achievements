"""HTTP-сценарии авторизации удаления в отдельном процессе.

Используются настоящие декоратор авторизации, подпись JWT
и разбор пользовательских прав.

Обращения к Registry заменены AsyncMock:
тесты не читают и не изменяют внешние данные.
"""

import time
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.config import settings

# AUTH_ENABLED должен быть включён до импорта роутеров:
# выбор рабочего декоратора авторизации происходит при импорте.
# Родительский изолированный тест задаёт эту переменную окружения.
if not settings.AUTH_ENABLED:
    raise RuntimeError(
        "HTTP-сценарии необходимо запускать с AUTH_ENABLED=True"
    )

from app.main import app
from app.libs.auth.schema import AccessLevel, AuthConfig, DebugMode
from app.schemas.achievement import Achievement
from app.services.achievements.service import achievement_service


class DeleteAuthorizationHttpTests(unittest.IsolatedAsyncioTestCase):
    """Проверить разрешение удаления и отказы до вызова Registry."""

    @classmethod
    def setUpClass(cls):
        """Создать тестовые ключи только в оперативной памяти.

        Второй закрытый ключ нужен для проверки неправильной подписи.
        Ключи не сохраняются на диск и не относятся к рабочему стенду.
        """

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
        )

    def setUp(self):
        """Подготовить права, данные и безопасные подмены зависимостей."""

        self.project_id = uuid4()
        self.achievement_id = uuid4()
        self.user_id = uuid4()

        # Используем настоящий JWT-разбор с тестовым публичным ключом.
        # Все настройки восстанавливаются после каждого сценария.
        settings_patch = patch.multiple(
            settings,
            AUTH_ENABLED=True,
            ENVIRONMENT="local",
            SERVICE_NAME="boost-achievements",
            JWT_ALGORITHM="RS256",
            ACCESS_TOKEN_PUBLIC_KEY=self.public_key.decode("utf-8"),
        )
        settings_patch.start()
        self.addCleanup(settings_patch.stop)

        # Обработчик delete_achievement использует имя функции
        # как код права. Разрешение создания не заменяет удаление.
        config = AuthConfig(
            debug_mode=DebugMode.PROD,
            permissions={
                "delete_achievement": AccessLevel.GRANTED,
            },
            groups={},
        )

        # ASGITransport не запускает lifespan автоматически.
        # Проверяем авторизацию запроса, а не запуск приложения.
        state_patch = patch.object(
            app.state,
            "auth_config",
            config,
            create=True,
        )
        state_patch.start()
        self.addCleanup(state_patch.stop)

        self.current = Achievement(
            id=self.achievement_id,
            project_id=self.project_id,
            name="Тестовая ачивка",
            object_code="boost_http_auth_test",
            data={"status": "active"},
            meta={"status": "active"},
        )
        self.hidden = self.current.model_copy(
            update={
                "meta": self.current.meta.model_copy(
                    update={"status": "inactive"},
                ),
            },
        )

        # Подменяем только границу Registry.
        # Сервис удаления и проверка авторизации остаются настоящими.
        self.registry_get = AsyncMock(return_value=self.current)
        self.registry_patch = AsyncMock(return_value=self.hidden)

        for name, mock in (
            ("get", self.registry_get),
            ("patch", self.registry_patch),
        ):
            client_patch = patch.object(
                achievement_service.registry_client,
                name,
                mock,
            )
            client_patch.start()
            self.addCleanup(client_patch.stop)

    def make_token(
        self,
        *,
        permissions=None,
        project_id=None,
        key=None,
        expired=False,
    ):
        """Подписать JWT с управляемыми тестовыми параметрами.

        По умолчанию токен содержит правильное право удаления.
        В отрицательных сценариях меняется только проверяемое
        условие: право, сервис, подпись, проект либо срок действия.
        """

        if permissions is None:
            permissions = {
                "boost-achievements": ["delete_achievement"],
            }

        payload = {
            "sub": {
                "project_id": str(
                    self.project_id if project_id is None else project_id
                ),
                "user_id": str(self.user_id),
                "permissions": permissions,
            },
            "exp": int(time.time()) + (-60 if expired else 300),
        }

        return jwt.encode(
            payload,
            self.private_key if key is None else key,
            algorithm="RS256",
        )

    async def send_delete(self, *, token=None, header_project_id=None):
        """Отправить DELETE через ASGI без настоящего HTTP-сервера."""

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
            return await client.delete(
                f"/achievements/{self.achievement_id}",
                headers=headers,
            )

    def assert_denied_before_registry(self, response):
        """Проверить отказ без чтения и изменения внешних данных."""

        self.assertEqual(response.status_code, 403, response.text)
        self.registry_get.assert_not_awaited()
        self.registry_patch.assert_not_awaited()

    async def test_missing_token_denied_before_registry(self):
        """Отказать запросу без Bearer-токена."""

        response = await self.send_delete()
        self.assert_denied_before_registry(response)

    async def test_missing_permission_denied_before_registry(self):
        """Отказать пользователю без права удаления."""

        token = self.make_token(
            permissions={"boost-achievements": []},
        )
        response = await self.send_delete(token=token)
        self.assert_denied_before_registry(response)

    async def test_create_permission_does_not_allow_delete(self):
        """Не считать право создания разрешением на удаление."""

        token = self.make_token(
            permissions={
                "boost-achievements": ["create_achievement"],
            },
        )
        response = await self.send_delete(token=token)
        self.assert_denied_before_registry(response)

    async def test_permission_for_other_service_is_not_accepted(self):
        """Не принимать правильное право из другого сервиса."""

        token = self.make_token(
            permissions={
                "other-service": ["delete_achievement"],
            },
        )
        response = await self.send_delete(token=token)
        self.assert_denied_before_registry(response)

    async def test_service_name_is_case_sensitive(self):
        """Не принимать право при несовпадении регистра сервиса."""

        token = self.make_token(
            permissions={
                "Boost-Achievements": ["delete_achievement"],
            },
        )
        response = await self.send_delete(token=token)
        self.assert_denied_before_registry(response)

    async def test_header_project_mismatch_denied_before_registry(self):
        """Отказать при несовпадении проекта заголовка и JWT."""

        token = self.make_token()
        response = await self.send_delete(
            token=token,
            header_project_id=uuid4(),
        )
        self.assert_denied_before_registry(response)

    async def test_wrong_signature_denied_before_registry(self):
        """Отказать токену, подписанному посторонним ключом."""

        token = self.make_token(key=self.other_private_key)
        response = await self.send_delete(token=token)
        self.assert_denied_before_registry(response)

    async def test_expired_token_denied_before_registry(self):
        """Отказать просроченному токену с правильным правом."""

        token = self.make_token(expired=True)
        response = await self.send_delete(token=token)
        self.assert_denied_before_registry(response)

    async def test_valid_permission_allows_soft_delete(self):
        """Разрешить логическое удаление с правильным JWT и правом."""

        response = await self.send_delete(token=self.make_token())

        self.assertEqual(response.status_code, 204, response.text)
        self.assertEqual(response.content, b"")
        self.registry_get.assert_awaited_once()
        self.registry_patch.assert_awaited_once()

        # Удаление должно менять статус метаданных,
        # а не физически уничтожать запись Registry.
        args = self.registry_patch.call_args.args
        self.assertEqual(args[1], self.achievement_id)
        self.assertEqual(args[2].meta["status"], "inactive")


if __name__ == "__main__":
    unittest.main()
