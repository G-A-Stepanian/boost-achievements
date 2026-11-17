"""Проверки пагинации истории выдач.

Проверки Registry-клиента сохраняют внутренние limit/offset:
это транспортные параметры Registry, а не публичный API BOOST.

HTTP-проверки используют публичные page/per_page.
Без параметров запрашивается первая страница по 50 записей.

Используются настоящий роутер, сервис и тестовый JWT.
В HTTP-проверках подменяются методы Registry-клиента.
Production-приложение и его lifespan не запускаются.

Ключи создаются в памяти. Рабочий .env не изменяется.
"""

import importlib
import time
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from pydantic import ValidationError

from app.config import settings
from app.exception_handlers import register_exception_handlers
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
    RegistryTimeoutException,
)
from app.libs.auth.schema import AccessLevel, AuthConfig, DebugMode
from app.libs.nestorlog.context import clear_context
from app.libs.session_context import SessionContextMiddleware
from app.openapi_docs import setup_openapi_docs
from app.schemas.achievement import Achievement, AchievementList
from app.schemas.achievement_award import (
    RegistryAwardPage,
    RegistryAwardResult,
)
from app.services.base.utils import Method
from app.services.registry.award_client import AwardRegistryClient


award_router = importlib.import_module("app.routers.achievement_awards")
award_service = importlib.import_module(
    "app.services.achievements.award_service",
)
catalog_router = importlib.import_module("app.routers.achievements")

HISTORY_PERMISSION = "view_achievement_awards"


def make_registry_row(
    project_id,
    achievement_id,
    employee_id,
    user_id,
    created_date,
    *,
    award_id=None,
):
    """Создать независимую запись выдачи в формате Registry."""

    identifier = uuid4() if award_id is None else award_id

    return {
        "id": str(identifier),
        "project_id": str(project_id),
        "object_type": "boost_achievement_award",
        "object_item": str(achievement_id),
        "object_code": f"boost_award_{identifier.hex}",
        "created_date": created_date.isoformat(),
        "meta": {"status": "active"},
        "data": {
            "employee_id": str(employee_id),
            "granted_by": str(user_id),
            "reason": "Основание",
        },
    }


class AwardPaginationRegistryTests(unittest.IsolatedAsyncioTestCase):
    """Проверить внутренний запрос Registry и строгий разбор страницы."""

    def setUp(self):
        """Подготовить клиента и подменить только сетевой вызов."""

        self.project_id = uuid4()
        self.achievement_id = uuid4()
        self.employee_id = uuid4()
        self.user_id = uuid4()
        self.when = datetime(2026, 1, 2, tzinfo=timezone.utc)

        self.rows = [
            make_registry_row(
                self.project_id,
                self.achievement_id,
                self.employee_id,
                self.user_id,
                self.when - timedelta(days=index),
            )
            for index in range(2)
        ]

        self.client = AwardRegistryClient("https://registry.test/api")
        self.request = object()

        operation = patch(
            "app.services.registry.award_client.interact_with_registry",
            new_callable=AsyncMock,
        )
        self.interact = operation.start()
        self.addCleanup(operation.stop)

    async def fetch_page(self, payload, *, limit=2, offset=0):
        """Передать клиенту ответ Registry без сетевого соединения."""

        self.interact.return_value = payload

        return await self.client.list_page(
            self.request,
            project_id=self.project_id,
            achievement_id=self.achievement_id,
            employee_id=self.employee_id,
            limit=limit,
            offset=offset,
        )

    async def test_grouped_counts_include_zero_and_multiple_pages(self):
        other, empty = uuid4(), uuid4()
        rows = [
            make_registry_row(
                self.project_id,
                self.achievement_id if index < 50 else other,
                self.employee_id,
                self.user_id,
                self.when - timedelta(seconds=index),
            )
            for index in range(51)
        ]
        self.interact.side_effect = [
            {"count": 51, "results": rows[:50]},
            {"count": 51, "results": rows[50:]},
        ]
        counts = await self.client.get_award_counts(
            self.request, project_id=self.project_id,
            achievement_ids=[self.achievement_id, other, empty],
        )
        self.assertEqual(counts, {self.achievement_id: 50, other: 1, empty: 0})
        self.assertEqual(self.interact.await_count, 2)
        calls = self.interact.await_args_list
        self.assertEqual(
            calls[0].kwargs["params"]["object_item"],
            ",".join(map(str, [self.achievement_id, other, empty])),
        )
        self.assertEqual(calls[1].kwargs["params"]["offset"], 50)

    async def test_grouped_counts_reject_foreign_template(self):
        self.interact.return_value = {"count": 2, "results": self.rows}
        with self.assertRaises(IncorrectFormatInRegistryException):
            await self.client.get_award_counts(
                self.request, project_id=self.project_id,
                achievement_ids=[uuid4()],
            )

    async def test_grouped_counts_reject_changed_total_and_duplicates(self):
        other = uuid4()
        rows = [
            make_registry_row(
                self.project_id, self.achievement_id, self.employee_id,
                self.user_id, self.when - timedelta(seconds=index),
            )
            for index in range(51)
        ]
        for last in (
            {"count": 50, "results": []},
            {"count": 51, "results": [rows[49]]},
        ):
            with self.subTest(last=last):
                self.interact.side_effect = [
                    {"count": 51, "results": rows[:50]}, last,
                ]
                with self.assertRaises(IncorrectFormatInRegistryException):
                    await self.client.get_award_counts(
                        self.request, project_id=self.project_id,
                        achievement_ids=[self.achievement_id, other],
                    )

    async def test_large_history_uses_filtered_totals(self):
        other = uuid4()
        rows = [
            make_registry_row(
                self.project_id, self.achievement_id, self.employee_id,
                self.user_id, self.when - timedelta(seconds=index),
            )
            for index in range(50)
        ]
        def reply(**kwargs):
            params = kwargs["params"]
            if params["limit"] == 50:
                return {"count": 501, "results": rows}
            if params["object_item"] == str(self.achievement_id):
                return {"count": 501, "results": rows[:1]}
            return {"count": 0, "results": []}

        self.interact.side_effect = reply
        counts = await self.client.get_award_counts(
            self.request, project_id=self.project_id,
            achievement_ids=[self.achievement_id, other],
        )
        self.assertEqual(counts, {self.achievement_id: 501, other: 0})
        self.assertEqual(self.interact.await_count, 3)
        self.assertEqual(
            [call.kwargs["params"]["limit"] for call in self.interact.await_args_list],
            [50, 1, 1],
        )

    async def test_empty_group_does_not_call_registry(self):
        self.assertEqual(await self.client.get_award_counts(
            self.request, project_id=self.project_id, achievement_ids=[],
        ), {})
        self.interact.assert_not_awaited()

    async def test_legacy_list_keeps_formats_and_parameters(self):
        """Сохранить внутренний непостраничный метод клиента.

        Этот метод больше не выбирается HTTP-роутером истории.
        Его внутренний интерфейс данным этапом не удаляется.
        """

        for payload in (self.rows, {"results": self.rows}):
            with self.subTest(payload_type=type(payload).__name__):
                self.interact.reset_mock()
                self.interact.return_value = payload

                result = await self.client.list(
                    self.request,
                    project_id=self.project_id,
                    achievement_id=self.achievement_id,
                )

                self.assertEqual(len(result), 2)
                self.interact.assert_awaited_once()
                self.assertEqual(
                    self.interact.await_args.kwargs["params"],
                    {
                        "project_id": str(self.project_id),
                        "object_type": "boost_achievement_award",
                        "object_item": str(self.achievement_id),
                    },
                )

    async def test_page_sends_filters_ordering_and_pagination(self):
        """Передать фильтры, порядок и одну страницу в Registry."""

        page = await self.fetch_page(
            {
                "count": 3,
                "results": self.rows,
                "next": "https://registry.test/private/results/?offset=2",
                "previous": None,
            },
        )

        self.assertEqual(page.count, 3)
        self.assertEqual(len(page.results), 2)
        self.assertNotIn("next", page.model_dump())
        self.assertNotIn("previous", page.model_dump())

        self.interact.assert_awaited_once()
        arguments = self.interact.await_args.kwargs

        self.assertEqual(arguments["method"], Method.GET)
        self.assertEqual(arguments["registry_name"], "results")
        self.assertIs(arguments["active_records"], False)
        self.assertEqual(
            arguments["params"],
            {
                "project_id": str(self.project_id),
                "object_type": "boost_achievement_award",
                "object_item": str(self.achievement_id),
                "data": f"employee_id__exact={self.employee_id}",
                "ordering": "-created_date,-id",
                "limit": 2,
                "offset": 0,
            },
        )

    async def test_page_without_filters_omits_them(self):
        """Не добавлять отсутствующие фильтры в запрос Registry."""

        self.interact.return_value = {
            "count": 2,
            "results": self.rows,
        }

        await self.client.list_page(
            self.request,
            project_id=self.project_id,
            limit=2,
        )

        params = self.interact.await_args.kwargs["params"]

        self.assertNotIn("object_item", params)
        self.assertNotIn("data", params)
        self.assertEqual(params["offset"], 0)

    async def test_last_page_accepts_fewer_records(self):
        """Последняя страница содержит остаток общей выборки."""

        page = await self.fetch_page(
            {
                "count": 3,
                "results": [self.rows[1]],
            },
            offset=2,
        )

        self.assertEqual(page.count, 3)
        self.assertEqual(len(page.results), 1)
        self.assertEqual(
            self.interact.await_args.kwargs["params"]["offset"],
            2,
        )

    async def test_empty_pages_are_accepted_at_or_after_end(self):
        """Смещение на границе или за концом допускает пустую страницу."""

        for total, offset in ((0, 0), (2, 2), (2, 20)):
            with self.subTest(total=total, offset=offset):
                page = await self.fetch_page(
                    {
                        "count": total,
                        "results": [],
                    },
                    offset=offset,
                )

                self.assertEqual(page.count, total)
                self.assertEqual(page.results, [])

    async def test_invalid_envelopes_are_rejected(self):
        """Не подменять отсутствующее общее количество длиной массива."""

        cases = [
            None,
            self.rows,
            {"results": self.rows},
            {"count": 2},
            {"count": -1, "results": []},
            {"count": True, "results": []},
            {"count": "2", "results": self.rows},
            {"count": 2.0, "results": self.rows},
            {"count": 2, "results": "invalid"},
            {"count": 2, "results": [self.rows[0]]},
            {"count": 1, "results": self.rows},
            {
                "count": 3,
                "results": [*self.rows, self.rows[0]],
            },
        ]

        for payload in cases:
            with self.subTest(payload=payload):
                with self.assertRaises(IncorrectFormatInRegistryException):
                    await self.fetch_page(payload)

    async def test_foreign_or_mismatched_records_are_rejected(self):
        """Проверить проект, тип записи, шаблон и получателя."""

        changes = (
            {"project_id": str(uuid4())},
            {"object_type": "other"},
            {"object_item": str(uuid4())},
            {
                "data": {
                    **self.rows[0]["data"],
                    "employee_id": str(uuid4()),
                },
            },
            {
                "data": {
                    **self.rows[0]["data"],
                    "employee_id": "invalid",
                },
            },
        )

        for update in changes:
            with self.subTest(update=update):
                rows = deepcopy(self.rows)
                rows[0].update(update)

                with self.assertRaises(IncorrectFormatInRegistryException):
                    await self.fetch_page(
                        {
                            "count": 2,
                            "results": rows,
                        },
                    )

    async def test_duplicate_ids_are_rejected(self):
        """Не возвращать одну выдачу дважды внутри страницы."""

        with self.assertRaises(IncorrectFormatInRegistryException):
            await self.fetch_page(
                {
                    "count": 2,
                    "results": [self.rows[0], self.rows[0]],
                },
            )

    async def test_wrong_order_is_rejected_not_locally_sorted(self):
        """Не исправлять неверный состав страницы локальной сортировкой."""

        with self.assertRaises(IncorrectFormatInRegistryException):
            await self.fetch_page(
                {
                    "count": 2,
                    "results": list(reversed(self.rows)),
                },
            )

    async def test_equal_dates_use_descending_id(self):
        """При одинаковой дате вторым ключом является ID по убыванию."""

        rows = [
            make_registry_row(
                self.project_id,
                self.achievement_id,
                self.employee_id,
                self.user_id,
                self.when,
                award_id=UUID(int=value),
            )
            for value in (2, 1)
        ]

        page = await self.fetch_page(
            {
                "count": 2,
                "results": rows,
            },
        )

        self.assertEqual(
            [row.id.int for row in page.results],
            [2, 1],
        )

        with self.assertRaises(IncorrectFormatInRegistryException):
            await self.fetch_page(
                {
                    "count": 2,
                    "results": list(reversed(rows)),
                },
            )

    async def test_invalid_parameters_do_not_call_registry(self):
        """Проверять внутренние параметры до сетевого обращения."""

        cases = (
            (0, 0),
            (-1, 0),
            (True, 0),
            (1.5, 0),
            ("2", 0),
            (2, -1),
            (2, True),
            (2, 1.5),
            (2, "0"),
        )

        for limit, offset in cases:
            with self.subTest(limit=limit, offset=offset):
                with self.assertRaises(ValidationError):
                    await self.client.list_page(
                        self.request,
                        project_id=self.project_id,
                        limit=limit,
                        offset=offset,
                    )

                self.interact.assert_not_awaited()

    async def test_registry_timeout_is_not_suppressed(self):
        """Не превращать таймаут зависимости в пустую страницу."""

        self.interact.side_effect = RegistryTimeoutException()

        with self.assertRaises(RegistryTimeoutException):
            await self.client.list_page(
                self.request,
                project_id=self.project_id,
                limit=2,
            )


class AwardPaginationHTTPTests(unittest.IsolatedAsyncioTestCase):
    """Проверить HTTP-контракт, сервис, JWT и права доступа."""

    @classmethod
    def setUpClass(cls):
        """Подготовить временный ключ для подписи тестового JWT."""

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
        """Создать приложение и независимые подмены методов клиента."""

        clear_context()
        self.addCleanup(clear_context)

        self.project_id = uuid4()
        self.achievement_id = uuid4()
        self.employee_id = uuid4()
        self.user_id = uuid4()
        self.when = datetime(2026, 1, 2, tzinfo=timezone.utc)

        self.rows = [
            make_registry_row(
                self.project_id,
                self.achievement_id,
                self.employee_id,
                self.user_id,
                self.when - timedelta(days=index),
            )
            for index in range(2)
        ]
        self.records = [
            RegistryAwardResult.model_validate(row)
            for row in self.rows
        ]

        self.app = FastAPI()
        self.app.state.auth_config = AuthConfig(
            debug_mode=DebugMode.PROD,
            permissions={
                HISTORY_PERMISSION: AccessLevel.AUTHORIZED,
                "get_achievements": AccessLevel.AUTHORIZED,
            },
            groups={},
        )
        self.app.add_middleware(SessionContextMiddleware)
        self.app.include_router(award_router.router)
        self.app.include_router(catalog_router.router)

        register_exception_handlers(self.app)
        setup_openapi_docs(self.app)

        settings_patch = patch.multiple(
            settings,
            AUTH_ENABLED=True,
            JWT_ALGORITHM="RS256",
            ACCESS_TOKEN_PUBLIC_KEY=self.public_key,
        )
        settings_patch.start()
        self.addCleanup(settings_patch.stop)

        # Старый метод остаётся под наблюдением:
        # HTTP-роутер не должен обращаться к нему ни в одном режиме.
        legacy_patch = patch.object(
            award_service.award_registry_client,
            "list",
            new_callable=AsyncMock,
            return_value=self.records,
        )
        self.legacy = legacy_patch.start()
        self.addCleanup(legacy_patch.stop)

        # Базовый ответ согласован с первой страницей по умолчанию:
        # всего две записи и обе находятся на странице.
        page_patch = patch.object(
            award_service.award_registry_client,
            "list_page",
            new_callable=AsyncMock,
            return_value=RegistryAwardPage(
                count=2,
                results=self.records,
            ),
        )
        self.page = page_patch.start()
        self.addCleanup(page_patch.stop)

    def make_token(self):
        """Подписать настоящий JWT временным тестовым ключом."""

        return jwt.encode(
            {
                "sub": {
                    "project_id": str(self.project_id),
                    "user_id": str(self.user_id),
                    "permissions": {
                        settings.SERVICE_NAME: [
                            HISTORY_PERMISSION,
                            "get_achievements",
                        ],
                    },
                },
                "exp": int(time.time()) + 300,
            },
            self.private_key,
            algorithm="RS256",
        )

    async def get(self, params=None, *, path="/achievement-awards"):
        """Вызвать приложение напрямую без production-lifespan."""

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://test",
        ) as client:
            return await client.get(
                path,
                params=params,
                headers={
                    "Project-ID": str(self.project_id),
                    "Authorization": f"Bearer {self.make_token()}",
                    "X-Session-ID": str(uuid4()),
                },
            )

    def assert_ok(self, response):
        """Проверить успешный стандартный конверт."""

        self.assertEqual(response.status_code, 200, response.text)

        body = response.json()
        self.assertEqual(set(body), {"detail", "data", "info"})
        self.assertEqual(body["detail"]["code"], "OK")
        self.assertIsInstance(body["data"], list)

        return body

    def assert_info(self, body, *, count, total, page, page_size):
        """Проверить точный состав info без ссылок страниц."""

        self.assertEqual(
            body["info"],
            {
                "api_version": settings.VERSION,
                "count": count,
                "total": total,
                "page": page,
                "page_size": page_size,
            },
        )

    def assert_no_registry(self):
        """Проверить отсутствие обращений к обоим методам клиента."""

        self.legacy.assert_not_awaited()
        self.page.assert_not_awaited()

    async def test_default_request_uses_first_page(self):
        """Без параметров использовать list_page с размером 50."""

        body = self.assert_ok(await self.get())

        self.assert_info(
            body,
            count=2,
            total=2,
            page=1,
            page_size=50,
        )
        self.assertEqual(len(body["data"]), 2)

        self.page.assert_awaited_once()
        self.assertEqual(
            self.page.await_args.kwargs,
            {
                "project_id": self.project_id,
                "limit": 50,
                "offset": 0,
                "achievement_id": None,
                "employee_id": None,
            },
        )
        self.legacy.assert_not_awaited()

    async def test_filters_are_forwarded_without_legacy_list(self):
        """Передать оба фильтра постраничному методу клиента."""

        body = self.assert_ok(
            await self.get(
                {
                    "achievement_id": str(self.achievement_id),
                    "employee_id": str(self.employee_id),
                },
            ),
        )

        self.assert_info(
            body,
            count=2,
            total=2,
            page=1,
            page_size=50,
        )
        self.assertEqual(
            [item["id"] for item in body["data"]],
            [row["id"] for row in self.rows],
        )

        self.page.assert_awaited_once()
        self.assertEqual(
            self.page.await_args.kwargs,
            {
                "project_id": self.project_id,
                "limit": 50,
                "offset": 0,
                "achievement_id": self.achievement_id,
                "employee_id": self.employee_id,
            },
        )
        self.legacy.assert_not_awaited()

    async def test_per_page_only_uses_first_page(self):
        """Размер без номера страницы означает page=1."""

        self.page.return_value = RegistryAwardPage(
            count=5,
            results=self.records,
        )

        body = self.assert_ok(await self.get({"per_page": 2}))

        self.assert_info(
            body,
            count=2,
            total=5,
            page=1,
            page_size=2,
        )
        self.page.assert_awaited_once()
        self.assertEqual(
            self.page.await_args.kwargs,
            {
                "project_id": self.project_id,
                "limit": 2,
                "offset": 0,
                "achievement_id": None,
                "employee_id": None,
            },
        )
        self.legacy.assert_not_awaited()

    async def test_middle_page_preserves_both_filters(self):
        """Для второй страницы вычислить offset=2 и сохранить фильтры."""

        self.page.return_value = RegistryAwardPage(
            count=5,
            results=self.records,
        )

        body = self.assert_ok(
            await self.get(
                {
                    "page": 2,
                    "per_page": 2,
                    "achievement_id": str(self.achievement_id),
                    "employee_id": str(self.employee_id),
                },
            ),
        )

        self.assert_info(
            body,
            count=2,
            total=5,
            page=2,
            page_size=2,
        )
        self.assertEqual(
            self.page.await_args.kwargs,
            {
                "project_id": self.project_id,
                "limit": 2,
                "offset": 2,
                "achievement_id": self.achievement_id,
                "employee_id": self.employee_id,
            },
        )
        self.legacy.assert_not_awaited()

    async def test_last_page_keeps_requested_page_size(self):
        """Не заменять page_size фактическим остатком последней страницы."""

        self.page.return_value = RegistryAwardPage(
            count=5,
            results=[self.records[1]],
        )

        body = self.assert_ok(
            await self.get(
                {
                    "page": 3,
                    "per_page": 2,
                },
            ),
        )

        self.assert_info(
            body,
            count=1,
            total=5,
            page=3,
            page_size=2,
        )
        self.assertEqual(len(body["data"]), 1)
        self.assertEqual(
            self.page.await_args.kwargs["offset"],
            4,
        )

    async def test_page_after_end_returns_empty_data_and_total(self):
        """За концом выборки сохранить total и запрошенный номер страницы."""

        self.page.return_value = RegistryAwardPage(
            count=5,
            results=[],
        )

        body = self.assert_ok(
            await self.get(
                {
                    "page": 6,
                    "per_page": 2,
                },
            ),
        )

        self.assertEqual(body["data"], [])
        self.assert_info(
            body,
            count=0,
            total=5,
            page=6,
            page_size=2,
        )
        self.assertEqual(
            self.page.await_args.kwargs["offset"],
            10,
        )

    async def test_empty_first_page_has_complete_info(self):
        """Сохранить успешный ответ и метаданные полностью пустой выборки."""

        self.page.return_value = RegistryAwardPage(
            count=0,
            results=[],
        )

        body = self.assert_ok(await self.get({"per_page": 2}))

        self.assertEqual(body["data"], [])
        self.assert_info(
            body,
            count=0,
            total=0,
            page=1,
            page_size=2,
        )

    async def test_invalid_queries_are_rejected_before_registry(self):
        """Отклонить неверные значения и прежние публичные параметры."""

        cases = (
            {"page": 0},
            {"page": -1},
            {"page": "bad"},
            {"page": ""},
            {"page": "null"},
            {"page": "1.5"},
            {"per_page": 0},
            {"per_page": -1},
            {"per_page": "bad"},
            {"per_page": ""},
            {"per_page": "null"},
            {"per_page": "1.5"},
            {"limit": 2},
            {"offset": 0},
            {"limit": "", "offset": ""},
            {"limit": 2, "offset": 2},
            {"page": 2, "per_page": 2, "limit": 2},
            {"page": 2, "per_page": 2, "offset": 2},
        )

        for params in cases:
            with self.subTest(params=params):
                response = await self.get(params)

                self.assertEqual(
                    response.status_code,
                    400,
                    response.text,
                )
                self.assertEqual(
                    set(response.json()),
                    {"detail"},
                )
                self.assertEqual(
                    response.json()["detail"]["code"],
                    "BAD_REQUEST",
                )
                self.assert_no_registry()

    async def test_two_pages_have_distinct_award_ids(self):
        """Сохранить идентификаторы выдач при переходе между страницами."""

        third = RegistryAwardResult.model_validate(
            make_registry_row(
                self.project_id,
                self.achievement_id,
                self.employee_id,
                self.user_id,
                self.when - timedelta(days=2),
            ),
        )

        self.page.side_effect = [
            RegistryAwardPage(
                count=3,
                results=self.records,
            ),
            RegistryAwardPage(
                count=3,
                results=[third],
            ),
        ]

        first = self.assert_ok(
            await self.get(
                {
                    "page": 1,
                    "per_page": 2,
                },
            ),
        )
        second = self.assert_ok(
            await self.get(
                {
                    "page": 2,
                    "per_page": 2,
                },
            ),
        )

        identifiers = [
            item["id"]
            for body in (first, second)
            for item in body["data"]
        ]

        self.assertEqual(len(identifiers), 3)
        self.assertEqual(len(set(identifiers)), 3)
        self.assertEqual(
            identifiers,
            [str(record.id) for record in [*self.records, third]],
        )
        self.assert_info(
            first,
            count=2,
            total=3,
            page=1,
            page_size=2,
        )
        self.assert_info(
            second,
            count=1,
            total=3,
            page=2,
            page_size=2,
        )
        self.assertEqual(self.page.await_count, 2)
        self.assertEqual(
            [
                call.kwargs["offset"]
                for call in self.page.await_args_list
            ],
            [0, 2],
        )
        self.legacy.assert_not_awaited()

    async def test_authorized_and_granted_modes_allow_valid_queries(self):
        """Сохранить допустимые режимы доступа с корректной пагинацией."""

        for level in (AccessLevel.AUTHORIZED, AccessLevel.GRANTED):
            for params in (None, {"page": 1, "per_page": 2}):
                with self.subTest(level=level, params=params):
                    self.app.state.auth_config.permissions[
                        HISTORY_PERMISSION
                    ] = level

                    self.legacy.reset_mock()
                    self.page.reset_mock()

                    body = self.assert_ok(await self.get(params))

                    self.assert_info(
                        body,
                        count=2,
                        total=2,
                        page=1,
                        page_size=50 if params is None else 2,
                    )
                    self.page.assert_awaited_once()
                    self.legacy.assert_not_awaited()

    async def test_missing_open_and_blocked_rules_are_denied(self):
        """Сохранить запрет истории без допустимого правила доступа.

        Запросы валидны по формату, поэтому проверяется именно
        доступ, а не приоритет ошибки некорректной пагинации.
        """

        for level in (None, AccessLevel.OPEN, AccessLevel.BLOCKED):
            permissions = (
                {}
                if level is None
                else {HISTORY_PERMISSION: level}
            )

            self.app.state.auth_config = AuthConfig(
                debug_mode=DebugMode.PROD,
                permissions=permissions,
                groups={},
            )

            for params in (None, {"page": 1, "per_page": 2}):
                with self.subTest(level=level, params=params):
                    response = await self.get(params)

                    self.assertEqual(
                        response.status_code,
                        403,
                        response.text,
                    )
                    self.assert_no_registry()

    async def test_disabled_auth_is_denied_for_valid_queries(self):
        """Сохранить сервисный запрет истории при AUTH_ENABLED=false."""

        with patch.object(settings, "AUTH_ENABLED", False):
            for params in (None, {"page": 1, "per_page": 2}):
                with self.subTest(params=params):
                    response = await self.get(params)

                    self.assertEqual(
                        response.status_code,
                        403,
                        response.text,
                    )
                    self.assert_no_registry()

    async def test_dependency_errors_are_not_empty_successes(self):
        """Проверить ошибки фактически используемого list_page.

        Как запрос без параметров, так и явная страница
        обращаются к одному постраничному методу клиента.
        """

        cases = (
            (IncorrectFormatInRegistryException, 424),
            (RegistryTimeoutException, 504),
        )

        for error_type, expected_status in cases:
            for params in (None, {"page": 1, "per_page": 2}):
                with self.subTest(
                    error=error_type.__name__,
                    params=params,
                ):
                    self.page.reset_mock()
                    self.page.side_effect = error_type()

                    response = await self.get(params)

                    self.assertEqual(
                        response.status_code,
                        expected_status,
                        response.text,
                    )
                    self.assertEqual(
                        set(response.json()),
                        {"detail"},
                    )
                    self.assertEqual(
                        response.json()["detail"]["code"],
                        "REGISTRY_ERROR",
                    )
                    self.page.assert_awaited_once()
                    self.legacy.assert_not_awaited()

        self.page.side_effect = None

    async def test_catalog_uses_page_parameters_for_fifty_and_hundred(self):
        """Передать размеры 50 и 100 через новый публичный контракт.

        Здесь проверяется HTTP-преобразование и сохранение фильтров.
        Реальный предел Registry этим тестом не устанавливается.
        """

        records = [
            Achievement(
                id=uuid4(),
                project_id=self.project_id,
                name=f"Ачивка {index}",
                data={"status": "active"},
            )
            for index in range(2)
        ]

        with patch.object(
            catalog_router.achievement_service,
            "list",
            new_callable=AsyncMock,
            return_value=AchievementList(
                count=2,
                results=records,
            ),
        ) as catalog:
            for size in (50, 100):
                with self.subTest(per_page=size):
                    catalog.reset_mock()

                    body = self.assert_ok(
                        await self.get(
                            {
                                "page": 1,
                                "per_page": size,
                                "search": "Ачивка",
                                "ordering": "-created_date",
                                "object_code": "example",
                            },
                            path="/achievements",
                        ),
                    )

                    self.assert_info(
                        body,
                        count=2,
                        total=2,
                        page=1,
                        page_size=size,
                    )
                    catalog.assert_awaited_once()
                    self.assertEqual(
                        catalog.await_args.kwargs,
                        {
                            "limit": size,
                            "offset": 0,
                            "search": "Ачивка",
                            "ordering": "-created_date",
                            "object_code": "example",
                            "status": None,
                        },
                    )

        self.assert_no_registry()

    def test_openapi_describes_page_parameters_without_links(self):
        """Проверить параметры и схему info действующего GET истории."""

        schema = self.app.openapi()
        operation = schema["paths"]["/achievement-awards"]["get"]

        params = {
            item["name"]: item
            for item in operation["parameters"]
            if item["in"] == "query"
        }

        self.assertIn("page", params)
        self.assertIn("per_page", params)
        self.assertNotIn("limit", params)
        self.assertNotIn("offset", params)
        self.assertIn("achievement_id", params)
        self.assertIn("employee_id", params)

        for name, default in (("page", 1), ("per_page", 50)):
            with self.subTest(parameter=name):
                self.assertFalse(params[name].get("required", False))
                self.assertEqual(
                    params[name]["schema"]["type"],
                    "integer",
                )
                self.assertEqual(
                    params[name]["schema"]["minimum"],
                    1,
                )
                self.assertEqual(
                    params[name]["schema"]["default"],
                    default,
                )

        response_schema = operation["responses"]["200"]["content"][
            "application/json"
        ]["schema"]

        schemas = schema["components"]["schemas"]
        response_name = response_schema["$ref"].rsplit("/", 1)[1]
        info_schema = schemas[response_name]["properties"]["info"]

        self.assertEqual(
            info_schema["$ref"],
            "#/components/schemas/PaginationResponseInfo",
        )

        pagination_info = schemas["PaginationResponseInfo"]

        self.assertEqual(
            set(pagination_info["properties"]),
            {"api_version", "count", "total", "page", "page_size"},
        )
        self.assertEqual(
            set(pagination_info["required"]),
            {"count", "total", "page", "page_size"},
        )
        self.assertIs(
            pagination_info["additionalProperties"],
            False,
        )


if __name__ == "__main__":
    unittest.main()
