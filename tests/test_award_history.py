"""Проверки истории выдач и формата данных Registry.

HTTP-проверки используют:
- отдельное тестовое FastAPI-приложение;
- настоящий роутер истории выдач;
- настоящий прикладной сервис;
- настоящий JWT с временной тестовой RSA-подписью.

Подменяется только внешнее чтение Registry.
Проверки JWT, прав и сервисного контекста не подменяются.

Production-приложение app.main.app не импортируется:
его состояние и lifespan не участвуют в этих тестах.

Для проверки полного пути через установленный при импорте
декоратор запускайте этот файл с AUTH_ENABLED=true.
"""

import asyncio
import importlib
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI

from app.config import settings
from app.exception_handlers import register_exception_handlers
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
)
from app.libs.auth.schema import (
    AccessLevel,
    AuthConfig,
    DebugMode,
)
from app.libs.nestorlog.context import clear_context
from app.libs.session_context import SessionContextMiddleware
from app.schemas.achievement_award import RegistryAwardResult
from app.services.registry.award_client import AwardRegistryClient


# Импортируем модуль роутера без импорта production-приложения.
# Это позволяет подключить настоящий HTTP-обработчик
# к независимому тестовому FastAPI-приложению.
router_module = importlib.import_module(
    "app.routers.achievement_awards",
)

# Используем тот же модуль сервиса, к которому обращается роутер.
# Подмена внешнего клиента будет действовать только внутри запроса.
award_service_module = importlib.import_module(
    "app.services.achievements.award_service",
)

HISTORY_PERMISSION = "view_achievement_awards"


class AwardHistoryTests(unittest.TestCase):
    """Проверить HTTP-конверт, доступ, фильтры и сортировку истории.

    Временные настройки действуют только внутри каждого запроса.
    Конфигурация .env и production-файлы не изменяются.
    """

    @classmethod
    def setUpClass(cls):
        """Создать временную RSA-пару для настоящих тестовых JWT.

        Ключи создаются только в памяти и не записываются на диск.
        Они не связаны с ключами Центра пользователей или стенда.

        Один комплект используется в пределах этого набора,
        чтобы не генерировать RSA-ключ перед каждым тестом.
        """

        super().setUpClass()

        cls.private_key = rsa.generate_private_key(
            public_exponent=65537,
            key_size=2048,
        )

        cls.public_key = cls.private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("utf-8")

    def setUp(self):
        """Подготовить независимые данные и отдельное приложение."""

        clear_context()
        self.addCleanup(clear_context)

        self.project_id = uuid4()
        self.user_id = uuid4()
        self.achievement_id = uuid4()

        self.app = FastAPI()

        # Роутер журналирования ожидает контекст HTTP-сессии.
        # Middleware подключается только к тестовому приложению.
        self.app.add_middleware(SessionContextMiddleware)

        # Подключаем настоящий роутер, а не копию его обработчика.
        # При AUTH_ENABLED=true во время импорта сохраняется
        # настоящий декоратор проверки прав маршрута.
        self.app.include_router(router_module.router)

        # Используем те же обработчики ошибок, что и backend,
        # чтобы проверять реальные HTTP-коды и конверты.
        register_exception_handlers(self.app)

        # Начальное состояние закрыто для всех бизнес-операций.
        # Конкретная политика временно задаётся методом request.
        self.app.state.auth_config = AuthConfig(
            debug_mode=DebugMode.PROD,
            permissions={},
            groups={},
        )

    def make_token(self) -> str:
        """Сформировать настоящий JWT с правом просмотра истории.

        Project-ID в HTTP-запросе будет совпадать с project_id
        внутри подписанного токена.

        Имя сервиса берётся из текущих настроек, поскольку
        библиотека авторизации выбирает права именно по нему.
        """

        return jwt.encode(
            {
                "sub": {
                    "project_id": str(self.project_id),
                    "user_id": str(self.user_id),
                    "permissions": {
                        settings.SERVICE_NAME: [
                            HISTORY_PERMISSION,
                        ],
                    },
                },
                "exp": int(time.time()) + 300,
            },
            self.private_key,
            algorithm="RS256",
        )

    def request(
        self,
        *,
        enabled=True,
        granted=True,
        rows=None,
    ):
        """Вызвать историю с реальной авторизацией и сервисом.

        Аргументы:
            enabled:
                Значение AUTH_ENABLED для проверки сервисного
                требования включённой авторизации.

            granted:
                Наличие правила просмотра истории в политике.
                При False режим PROD должен запретить операцию.

            rows:
                Записи, которые вернёт подменённый Registry.
                При None возвращается пустой список.

        Возвращает:
            HTTP-ответ и AsyncMock внешнего чтения Registry.

        Важно:
            Изменение AUTH_ENABLED во время запроса не снимает
            уже установленный декоратор маршрута.

            Даже в отрицательном сценарии enabled=False
            передаётся корректный JWT. Это позволяет проверить
            именно требование сервиса, а не отсутствие токена.
        """

        config = AuthConfig(
            debug_mode=DebugMode.PROD,
            permissions=(
                {
                    HISTORY_PERMISSION: AccessLevel.GRANTED,
                }
                if granted
                else {}
            ),
            groups={},
        )

        token = self.make_token()

        async def run():
            """Выполнить запрос и восстановить временные настройки."""

            with (
                patch.multiple(
                    settings,
                    AUTH_ENABLED=enabled,
                    JWT_ALGORITHM="RS256",
                    ACCESS_TOKEN_PUBLIC_KEY=self.public_key,
                ),
                patch.object(
                    award_service_module.award_registry_client,
                    "list",
                    new_callable=AsyncMock,
                    return_value=[] if rows is None else rows,
                ) as registry,
                patch.object(
                    self.app.state,
                    "auth_config",
                    config,
                ),
            ):
                # ASGITransport вызывает приложение напрямую:
                # отдельный сервер и production-lifespan не нужны.
                #
                # Реальные запросы к Registry отсутствуют,
                # поскольку подменена внешняя операция list.
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(
                        app=self.app,
                    ),
                    base_url="http://testserver",
                ) as client:
                    response = await client.get(
                        "/achievement-awards",
                        headers={
                            "Project-ID": str(self.project_id),
                            "Authorization": f"Bearer {token}",
                        },
                        params={
                            "achievement_id": str(
                                self.achievement_id,
                            ),
                        },
                    )

                return response, registry

        return asyncio.run(run())

    def test_empty_history(self):
        """Вернуть пустой список и сохранить фильтры Registry."""

        response, registry = self.request()

        self.assertEqual(
            response.status_code,
            200,
            response.text,
        )
        self.assertEqual(
            response.json(),
            {
                "detail": {
                    "code": "OK",
                    "message": "История выдач ачивок получена",
                },
                "data": [],
                "info": {
                    "api_version": settings.VERSION,
                    "count": 0,
                },
            },
        )

        registry.assert_awaited_once()

        self.assertEqual(
            registry.await_args.kwargs["project_id"],
            self.project_id,
        )
        self.assertEqual(
            registry.await_args.kwargs["achievement_id"],
            self.achievement_id,
        )

        # Подтверждаем, что сервис получил Request именно
        # независимого приложения, созданного этим тестом.
        self.assertIs(
            registry.await_args.args[0].app,
            self.app,
        )

    def test_history_denied_without_auth(self):
        """Запретить историю при отключённой сервисной авторизации.

        JWT остаётся корректным: отказ не должен быть вызван
        отсутствием токена или неправильной подписью.
        """

        response, registry = self.request(
            enabled=False,
        )

        self.assertEqual(
            response.status_code,
            403,
            response.text,
        )
        registry.assert_not_awaited()

    def test_history_denied_without_granted_rule(self):
        """Запретить историю без правила доступа в PROD-политике.

        Право внутри JWT не должно автоматически заменять
        отсутствие разрешённой операции в политике сервиса.
        """

        response, registry = self.request(
            granted=False,
        )

        self.assertEqual(
            response.status_code,
            403,
            response.text,
        )
        registry.assert_not_awaited()

    def test_newest_issuance_first(self):
        """Вернуть новые выдачи раньше старых в стандартном конверте."""

        award_id = uuid4()

        base = {
            "project_id": self.project_id,
            "object_type": "boost_achievement_award",
            "object_item": self.achievement_id,
            "object_code": "award",
            "data": {
                "employee_id": str(uuid4()),
                "granted_by": str(self.user_id),
            },
        }

        old = RegistryAwardResult(
            id=uuid4(),
            created_date=datetime(
                2026,
                1,
                1,
                tzinfo=timezone.utc,
            ),
            **base,
        )
        new = RegistryAwardResult(
            id=award_id,
            created_date=datetime(
                2026,
                2,
                1,
                tzinfo=timezone.utc,
            ),
            **base,
        )

        # Registry возвращает сначала старую запись.
        # Требуемый порядок должен сформировать настоящий сервис.
        response, registry = self.request(
            rows=[old, new],
        )

        self.assertEqual(
            response.status_code,
            200,
            response.text,
        )

        body = response.json()

        self.assertEqual(
            set(body),
            {"detail", "data", "info"},
        )
        self.assertEqual(
            body["detail"]["code"],
            "OK",
        )
        self.assertEqual(
            body["info"]["count"],
            2,
        )
        self.assertEqual(
            body["info"]["api_version"],
            settings.VERSION,
        )
        self.assertEqual(
            len(body["data"]),
            2,
        )
        self.assertEqual(
            body["data"][0]["id"],
            str(award_id),
        )
        self.assertEqual(
            body["data"][1]["id"],
            str(old.id),
        )

        registry.assert_awaited_once()

        # Помимо порядка проверяем сохранение контекста
        # и фильтра исходного запроса к Registry.
        self.assertEqual(
            registry.await_args.kwargs["project_id"],
            self.project_id,
        )
        self.assertEqual(
            registry.await_args.kwargs["achievement_id"],
            self.achievement_id,
        )


class AwardRegistryListTests(unittest.TestCase):
    """Проверить разбор Registry независимо от HTTP-авторизации."""

    def setUp(self):
        """Подготовить клиент с адресом-заглушкой без сетевых вызовов."""

        self.project_id = uuid4()
        self.client = AwardRegistryClient(
            "https://registry.test/api",
        )

    def run_list(self, payload):
        """Передать клиенту заранее подготовленный ответ Registry.

        Настоящий разбор результата выполняется клиентом.
        Подменяется только функция внешнего взаимодействия.
        """

        async def run():
            """Вызвать клиент без подключения к внешнему сервису."""

            with patch(
                "app.services.registry.award_client."
                "interact_with_registry",
                new_callable=AsyncMock,
                return_value=payload,
            ):
                return await self.client.list(
                    object(),
                    project_id=self.project_id,
                )

        return asyncio.run(run())

    def test_empty_array_from_real_registry_format(self):
        """Принять пустой массив как корректную историю Registry."""

        self.assertEqual(
            self.run_list([]),
            [],
        )

    def test_foreign_project_rejected(self):
        """Не принимать запись, принадлежащую другому проекту."""

        row = {
            "id": str(uuid4()),
            "project_id": str(uuid4()),
            "object_type": "boost_achievement_award",
            "object_item": str(uuid4()),
            "object_code": "award",
            "created_date": datetime.now(
                timezone.utc,
            ).isoformat(),
            "data": {
                "employee_id": str(uuid4()),
                "granted_by": str(uuid4()),
            },
        }

        with self.assertRaises(
            IncorrectFormatInRegistryException,
        ):
            self.run_list([row])

    def test_invalid_response_rejected(self):
        """Отклонить строку вместо списка записей в results."""

        with self.assertRaises(
            IncorrectFormatInRegistryException,
        ):
            self.run_list(
                {"results": "invalid"},
            )


if __name__ == "__main__":
    unittest.main()
