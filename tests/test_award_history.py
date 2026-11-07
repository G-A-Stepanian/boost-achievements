"""Проверки истории выдач и формата данных Registry.

HTTP-проверки используют настоящий роутер и сервис истории,
но заменяют чтение Registry тестовой реализацией.

Обязательный Project-ID передаётся во всех запросах:
его отсутствие не должно мешать проверке бизнес-логики.

Проверки клиента Registry выполняются отдельно от HTTP-конверта.
"""

import asyncio
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx

from app.config import settings
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
)
from app.libs.auth.schema import AccessLevel, AuthConfig, DebugMode
from app.main import app
from app.schemas.achievement_award import RegistryAwardResult
from app.schemas.base.token_schemas import TokenInfo
from app.services.registry.award_client import AwardRegistryClient


class AwardHistoryTests(unittest.TestCase):
    """Проверить конверт истории, доступ и сортировку выдач.

    Эти тесты проверяют сервисный контекст с подменой token_info.
    Полная проверка настоящих JWT выполняется отдельными
    изолированными HTTP-сценариями авторизации.
    """

    def setUp(self):
        """Подготовить независимые идентификаторы для каждого теста."""

        self.project_id = uuid4()
        self.user_id = uuid4()
        self.achievement_id = uuid4()

        self.context = TokenInfo(
            project_id=self.project_id,
            user_id=self.user_id,
        )

    def request(self, *, enabled=True, granted=True, rows=None):
        """Вызвать историю с настоящим сервисом и подменой Registry.

        Аргументы:
            enabled:
                Значение AUTH_ENABLED для проверки требований сервиса.
            granted:
                Наличие правила доступа к истории в конфигурации.
            rows:
                Записи, которые должен вернуть тестовый Registry.

        Возвращает:
            HTTP-ответ и AsyncMock чтения Registry для проверки
            количества вызовов и переданных фильтров.
        """

        config = AuthConfig(
            debug_mode=DebugMode.PROD,
            permissions={
                "view_achievement_awards": AccessLevel.GRANTED,
            }
            if granted
            else {},
        )

        async def run():
            """Выполнить запрос и восстановить настройки после него."""

            with (
                patch(
                    "app.services.achievements.award_service."
                    "settings.AUTH_ENABLED",
                    enabled,
                ),
                patch(
                    "app.services.achievements.award_service.token_info",
                    return_value=self.context,
                ),
                patch(
                    "app.services.achievements.award_service."
                    "award_registry_client.list",
                    new_callable=AsyncMock,
                    return_value=[] if rows is None else rows,
                ) as registry,
                patch.object(
                    app.state,
                    "auth_config",
                    config,
                    create=True,
                ),
            ):
                # ASGITransport не запускает lifespan автоматически.
                # Конфигурация прав устанавливается только на время
                # запроса и не загрязняет состояние следующих тестов.
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://testserver",
                ) as client:
                    response = await client.get(
                        "/achievement-awards",
                        headers={
                            "Project-ID": str(self.project_id),
                        },
                        params={
                            "achievement_id": str(self.achievement_id),
                        },
                    )

                return response, registry

        return asyncio.run(run())

    def test_empty_history(self):
        """Вернуть пустой массив и сохранить фильтры Registry."""

        response, registry = self.request()

        self.assertEqual(response.status_code, 200, response.text)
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

    def test_history_denied_without_auth(self):
        """Запретить историю без включённого режима авторизации."""

        response, registry = self.request(enabled=False)

        self.assertEqual(response.status_code, 403, response.text)
        registry.assert_not_awaited()

    def test_history_denied_without_granted_rule(self):
        """Запретить историю без необходимого правила доступа."""

        response, registry = self.request(granted=False)

        self.assertEqual(response.status_code, 403, response.text)
        registry.assert_not_awaited()

    def test_newest_issuance_first(self):
        """Вернуть новые выдачи раньше старых с правильным конвертом."""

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

        # Передаём записи в обратном порядке, чтобы проверить
        # сортировку сервиса, а не порядок тестовых данных.
        response, registry = self.request(rows=[old, new])

        self.assertEqual(response.status_code, 200, response.text)

        body = response.json()

        self.assertEqual(
            set(body),
            {"detail", "data", "info"},
        )
        self.assertEqual(body["detail"]["code"], "OK")
        self.assertEqual(body["info"]["count"], 2)
        self.assertEqual(
            body["info"]["api_version"],
            settings.VERSION,
        )
        self.assertEqual(len(body["data"]), 2)
        self.assertEqual(
            body["data"][0]["id"],
            str(award_id),
        )
        self.assertEqual(
            body["data"][1]["id"],
            str(old.id),
        )
        registry.assert_awaited_once()


class AwardRegistryListTests(unittest.TestCase):
    """Проверить разбор ответа Registry независимо от HTTP-роутера."""

    def setUp(self):
        """Подготовить проект и клиент без сетевых обращений."""

        self.project_id = uuid4()
        self.client = AwardRegistryClient(
            "https://registry.test/api",
        )

    def run_list(self, payload):
        """Передать клиенту заранее подготовленный ответ Registry.

        Подмена выполняется на границе interact_with_registry:
        настоящий внешний сервис не вызывается.
        """

        async def run():
            """Вызвать настоящий разбор результата клиента."""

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
        """Принять пустой массив как корректный ответ Registry."""

        self.assertEqual(self.run_list([]), [])

    def test_foreign_project_rejected(self):
        """Не принимать запись, принадлежащую другому проекту."""

        row = {
            "id": str(uuid4()),
            "project_id": str(uuid4()),
            "object_type": "boost_achievement_award",
            "object_item": str(uuid4()),
            "object_code": "award",
            "created_date": datetime.now(timezone.utc).isoformat(),
            "data": {
                "employee_id": str(uuid4()),
                "granted_by": str(uuid4()),
            },
        }

        with self.assertRaises(IncorrectFormatInRegistryException):
            self.run_list([row])

    def test_invalid_response_rejected(self):
        """Отклонить объект вместо ожидаемого массива записей."""

        with self.assertRaises(IncorrectFormatInRegistryException):
            self.run_list({"results": "invalid"})


if __name__ == "__main__":
    unittest.main()
