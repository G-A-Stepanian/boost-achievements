"""Проверки опциональной пагинации истории выдач.

Существующий режим без limit/offset проверяется отдельно от нового.
HTTP-тесты используют настоящий роутер, сервис и тестовый JWT.
Подменяются только обращения клиента истории к Registry.

Production-приложение и его lifespan не запускаются.
Ключи создаются в памяти, рабочий .env не изменяется.
"""

import importlib
import time
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urljoin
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
from app.schemas.achievement_award import RegistryAwardPage, RegistryAwardResult
from app.services.base.utils import Method
from app.services.registry.award_client import AwardRegistryClient


award_router = importlib.import_module("app.routers.achievement_awards")
award_service = importlib.import_module("app.services.achievements.award_service")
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
    """Создать независимую запись Registry для теста."""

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
    """Проверить запрос Registry и строгий разбор новой страницы."""

    def setUp(self):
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
        """Передать клиенту заданный ответ без сетевого запроса."""

        self.interact.return_value = payload
        return await self.client.list_page(
            self.request,
            project_id=self.project_id,
            achievement_id=self.achievement_id,
            employee_id=self.employee_id,
            limit=limit,
            offset=offset,
        )

    async def test_legacy_list_keeps_formats_and_parameters(self):
        """Старый list не получает размер страницы или новый фильтр."""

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
        """Передать фильтры и получить ровно одну страницу Registry."""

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

        self.interact.return_value = {"count": 2, "results": self.rows}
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
        """Последняя страница содержит остаток от общей выборки."""

        page = await self.fetch_page(
            {"count": 3, "results": [self.rows[1]]},
            offset=2,
        )
        self.assertEqual(page.count, 3)
        self.assertEqual(len(page.results), 1)
        self.assertEqual(
            self.interact.await_args.kwargs["params"]["offset"],
            2,
        )

    async def test_empty_pages_are_accepted_at_or_after_end(self):
        """Смещение за концом не превращать в ошибку формата."""

        for total, offset in ((0, 0), (2, 2), (2, 20)):
            with self.subTest(total=total, offset=offset):
                page = await self.fetch_page(
                    {"count": total, "results": []},
                    offset=offset,
                )
                self.assertEqual(page.count, total)
                self.assertEqual(page.results, [])

    async def test_invalid_envelopes_are_rejected(self):
        """Не подменять отсутствующий total длиной полученного массива."""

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
            {"count": 3, "results": [*self.rows, self.rows[0]]},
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
                    await self.fetch_page({"count": 2, "results": rows})

    async def test_duplicate_ids_are_rejected(self):
        """Не возвращать повтор одной выдачи внутри страницы."""

        with self.assertRaises(IncorrectFormatInRegistryException):
            await self.fetch_page(
                {"count": 2, "results": [self.rows[0], self.rows[0]]},
            )

    async def test_wrong_order_is_rejected_not_locally_sorted(self):
        """Неверный порядок Registry нельзя исправлять после пагинации."""

        with self.assertRaises(IncorrectFormatInRegistryException):
            await self.fetch_page(
                {"count": 2, "results": list(reversed(self.rows))},
            )

    async def test_equal_dates_use_descending_id(self):
        """При одинаковой дате вторым ключом является уникальный ID."""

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
        page = await self.fetch_page({"count": 2, "results": rows})
        self.assertEqual([row.id.int for row in page.results], [2, 1])
        with self.assertRaises(IncorrectFormatInRegistryException):
            await self.fetch_page(
                {"count": 2, "results": list(reversed(rows))},
            )

    async def test_invalid_parameters_do_not_call_registry(self):
        """Внутренние вызовы также проверяют параметры страницы."""

        for limit, offset in (
            (0, 0),
            (-1, 0),
            (True, 0),
            (1.5, 0),
            ("2", 0),
            (2, -1),
            (2, True),
            (2, 1.5),
            (2, "0"),
        ):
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
        """Ошибка зависимости не превращается в пустую страницу."""

        self.interact.side_effect = RegistryTimeoutException()
        with self.assertRaises(RegistryTimeoutException):
            await self.client.list_page(
                self.request,
                project_id=self.project_id,
                limit=2,
            )


class AwardPaginationHTTPTests(unittest.IsolatedAsyncioTestCase):
    """Проверить HTTP, реальный сервис, JWT и обратную совместимость."""

    @classmethod
    def setUpClass(cls):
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

        legacy_patch = patch.object(
            award_service.award_registry_client,
            "list",
            new_callable=AsyncMock,
            return_value=self.records,
        )
        self.legacy = legacy_patch.start()
        self.addCleanup(legacy_patch.stop)

        page_patch = patch.object(
            award_service.award_registry_client,
            "list_page",
            new_callable=AsyncMock,
            return_value=RegistryAwardPage(
                count=5,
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
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(set(body), {"detail", "data", "info"})
        self.assertEqual(body["detail"]["code"], "OK")
        return body

    def assert_no_registry(self):
        self.legacy.assert_not_awaited()
        self.page.assert_not_awaited()

    def assert_link(self, link, *, offset, filters=None):
        """Ссылка должна оставаться на том же публичном endpoint."""

        self.assertTrue(link.startswith("?"))
        expected = {
            "limit": ["2"],
            "offset": [str(offset)],
        }
        if filters:
            expected.update({
                key: [value]
                for key, value in filters.items()
            })
        self.assertEqual(parse_qs(link[1:]), expected)
        resolved = urljoin(
            "https://frontend.test/api/boost/achievement-awards",
            link,
        )
        self.assertTrue(
            resolved.startswith(
                "https://frontend.test/api/boost/achievement-awards?",
            ),
        )

    async def test_legacy_response_has_exact_previous_info(self):
        """Без параметров страницы нет новых полей или вызова list_page."""

        body = self.assert_ok(await self.get())
        self.assertEqual(
            body["info"],
            {"api_version": settings.VERSION, "count": 2},
        )
        self.assertEqual(len(body["data"]), 2)
        self.legacy.assert_awaited_once()
        self.assertEqual(
            self.legacy.await_args.kwargs,
            {
                "project_id": self.project_id,
                "achievement_id": None,
            },
        )
        self.page.assert_not_awaited()

    async def test_legacy_filters_and_sorting_are_preserved(self):
        """Старый сервис по-прежнему фильтрует получателя и сортирует."""

        other = deepcopy(self.rows[0])
        other["id"] = str(uuid4())
        other["data"]["employee_id"] = str(uuid4())
        self.legacy.return_value = [
            self.records[1],
            RegistryAwardResult.model_validate(other),
            self.records[0],
        ]
        body = self.assert_ok(await self.get({
            "achievement_id": str(self.achievement_id),
            "employee_id": str(self.employee_id),
        }))
        self.assertEqual(
            [item["id"] for item in body["data"]],
            [row["id"] for row in self.rows],
        )
        self.assertEqual(
            set(body["info"]),
            {"api_version", "count"},
        )
        self.assertEqual(body["info"]["count"], 2)
        self.assertEqual(
            self.legacy.await_args.kwargs,
            {
                "project_id": self.project_id,
                "achievement_id": self.achievement_id,
            },
        )
        self.page.assert_not_awaited()

    async def test_limit_only_enables_page_with_zero_offset(self):
        """Размер страницы должен быть задан явно."""

        body = self.assert_ok(await self.get({"limit": 2}))
        self.assertEqual(body["info"]["count"], 2)
        self.assertEqual(body["info"]["total"], 5)
        self.assertNotIn("previous", body["info"])
        self.assert_link(body["info"]["next"], offset=2)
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

    async def test_middle_page_links_preserve_both_filters(self):
        """В обеих ссылках сохраняются проверенные фильтры."""

        filters = {
            "achievement_id": str(self.achievement_id),
            "employee_id": str(self.employee_id),
        }
        body = self.assert_ok(await self.get({
            **filters,
            "limit": 2,
            "offset": 2,
        }))
        self.assert_link(
            body["info"]["next"],
            offset=4,
            filters=filters,
        )
        self.assert_link(
            body["info"]["previous"],
            offset=0,
            filters=filters,
        )
        arguments = self.page.await_args.kwargs
        self.assertEqual(
            arguments["achievement_id"],
            self.achievement_id,
        )
        self.assertEqual(
            arguments["employee_id"],
            self.employee_id,
        )
        self.assertEqual(arguments["offset"], 2)
        self.legacy.assert_not_awaited()

    async def test_last_page_omits_next(self):
        self.page.return_value = RegistryAwardPage(
            count=5,
            results=[self.records[1]],
        )
        body = self.assert_ok(
            await self.get({"limit": 2, "offset": 4}),
        )
        self.assertEqual(body["info"]["count"], 1)
        self.assertEqual(body["info"]["total"], 5)
        self.assertNotIn("next", body["info"])
        self.assert_link(body["info"]["previous"], offset=2)

    async def test_offset_after_end_returns_empty_page_and_total(self):
        self.page.return_value = RegistryAwardPage(
            count=5,
            results=[],
        )
        body = self.assert_ok(
            await self.get({"limit": 2, "offset": 10}),
        )
        self.assertEqual(body["data"], [])
        self.assertEqual(body["info"]["count"], 0)
        self.assertEqual(body["info"]["total"], 5)
        self.assertNotIn("next", body["info"])
        self.assert_link(body["info"]["previous"], offset=8)

    async def test_empty_first_page_omits_both_links(self):
        self.page.return_value = RegistryAwardPage(
            count=0,
            results=[],
        )
        body = self.assert_ok(await self.get({"limit": 2}))
        self.assertEqual(body["data"], [])
        self.assertEqual(
            body["info"],
            {
                "api_version": settings.VERSION,
                "count": 0,
                "total": 0,
            },
        )

    async def test_invalid_queries_are_rejected_before_registry(self):
        """Включая offset=0 без limit и пустые значения параметров."""

        cases = (
            {"offset": 0},
            {"offset": 20},
            {"offset": -1},
            {"limit": 0},
            {"limit": -1},
            {"limit": "bad"},
            {"limit": ""},
            {"limit": "null"},
            {"limit": 2, "offset": -1},
            {"limit": 2, "offset": "bad"},
            {"limit": 2, "offset": ""},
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
        """ID выдач не заменяются ID шаблона при передаче страниц."""

        third = RegistryAwardResult.model_validate(make_registry_row(
            self.project_id,
            self.achievement_id,
            self.employee_id,
            self.user_id,
            self.when - timedelta(days=2),
        ))
        self.page.side_effect = [
            RegistryAwardPage(count=3, results=self.records),
            RegistryAwardPage(count=3, results=[third]),
        ]
        first = self.assert_ok(
            await self.get({"limit": 2, "offset": 0}),
        )
        second = self.assert_ok(
            await self.get({"limit": 2, "offset": 2}),
        )
        ids = [
            item["id"]
            for body in (first, second)
            for item in body["data"]
        ]
        self.assertEqual(len(ids), 3)
        self.assertEqual(len(set(ids)), 3)
        self.assertEqual(first["info"]["total"], 3)
        self.assertEqual(second["info"]["total"], 3)
        self.assertEqual(self.page.await_count, 2)
        self.legacy.assert_not_awaited()

    async def test_authorized_and_granted_modes_work_in_both_paths(self):
        """Новый режим не меняет допустимые уровни доступа истории."""

        for level in (AccessLevel.AUTHORIZED, AccessLevel.GRANTED):
            with self.subTest(level=level):
                self.app.state.auth_config.permissions[
                    HISTORY_PERMISSION
                ] = level
                self.legacy.reset_mock()
                self.page.reset_mock()
                self.assert_ok(await self.get())
                self.assert_ok(await self.get({"limit": 2}))
                self.legacy.assert_awaited_once()
                self.page.assert_awaited_once()

    async def test_missing_open_and_blocked_rules_are_denied(self):
        """Прикладной сервис не разрешает историю без допустимого правила."""

        for level in (
            None,
            AccessLevel.OPEN,
            AccessLevel.BLOCKED,
        ):
            with self.subTest(level=level):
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
                for params in (None, {"limit": 2}):
                    response = await self.get(params)
                    self.assertEqual(
                        response.status_code,
                        403,
                        response.text,
                    )
                    self.assert_no_registry()

    async def test_disabled_auth_is_denied_in_both_paths(self):
        """Сохранить сервисный запрет истории при AUTH_ENABLED=false."""

        with patch.object(settings, "AUTH_ENABLED", False):
            for params in (None, {"limit": 2}):
                response = await self.get(params)
                self.assertEqual(
                    response.status_code,
                    403,
                    response.text,
                )
                self.assert_no_registry()

    async def test_dependency_errors_are_not_empty_successes(self):
        """Сохранить категории ошибок Registry в обоих режимах."""

        for error_type, expected_status in (
            (IncorrectFormatInRegistryException, 424),
            (RegistryTimeoutException, 504),
        ):
            for params, operation in (
                (None, self.legacy),
                ({"limit": 2}, self.page),
            ):
                with self.subTest(
                    error=error_type.__name__,
                    params=params,
                ):
                    operation.side_effect = error_type()
                    response = await self.get(params)
                    operation.side_effect = None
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

    async def test_catalog_keeps_current_frontend_parameters(self):
        """Не менять уже используемые запросы каталога на 50 и 100 записей."""

        record = Achievement(
            id=self.achievement_id,
            project_id=self.project_id,
            name="Ачивка",
            data={"status": "active"},
        )
        with patch.object(
            catalog_router.achievement_service,
            "list",
            new_callable=AsyncMock,
            return_value=AchievementList(
                count=1,
                results=[record],
            ),
        ) as operation:
            for params in (
                {"limit": 50, "offset": 0},
                {"limit": 100},
            ):
                with self.subTest(params=params):
                    operation.reset_mock()
                    body = self.assert_ok(
                        await self.get(
                            params,
                            path="/achievements",
                        ),
                    )
                    self.assertEqual(
                        body["info"],
                        {
                            "api_version": settings.VERSION,
                            "count": 1,
                            "total": 1,
                        },
                    )
                    operation.assert_awaited_once()
                    self.assertEqual(
                        operation.await_args.kwargs,
                        {
                            "limit": params["limit"],
                            "offset": params.get("offset"),
                            "search": None,
                            "ordering": None,
                            "object_code": None,
                        },
                    )
        self.assert_no_registry()

    def test_openapi_describes_optional_parameters_and_links(self):
        """Проверить структуру пагинации без зависимости от пояснений."""

        schema = self.app.openapi()
        operation = schema["paths"]["/achievement-awards"]["get"]

        self.assertEqual(operation.get("summary", ""), "")
        self.assertEqual(operation.get("description", ""), "")

        parameters = {
            parameter["name"]: parameter
            for parameter in operation["parameters"]
            if parameter["in"] == "query"
        }

        self.assertEqual(
            set(parameters),
            {"achievement_id", "employee_id", "limit", "offset"},
        )

        for name, minimum in (("limit", 1), ("offset", 0)):
            with self.subTest(parameter=name):
                parameter = parameters[name]
                self.assertIs(parameter.get("required", False), False)
                parameter_schema = parameter["schema"]
                self.assertIsNone(parameter_schema.get("default"))

                variants = parameter_schema.get("anyOf", [parameter_schema])
                integer_variants = [
                    item
                    for item in variants
                    if item.get("type") == "integer"
                ]

                self.assertEqual(len(integer_variants), 1)
                self.assertEqual(integer_variants[0]["minimum"], minimum)
                self.assertTrue(
                    any(item.get("type") == "null" for item in variants)
                )

        for name in ("achievement_id", "employee_id"):
            with self.subTest(filter=name):
                parameter = parameters[name]
                self.assertIs(parameter.get("required", False), False)
                variants = parameter["schema"].get(
                    "anyOf",
                    [parameter["schema"]],
                )
                self.assertTrue(
                    any(
                        item.get("type") == "string"
                        and item.get("format") == "uuid"
                        for item in variants
                    )
                )

        response_schema = operation["responses"]["200"]["content"][
            "application/json"
        ]["schema"]

        self.assertEqual(
            response_schema,
            {"$ref": "#/components/schemas/AchievementAwardsResponse"},
        )

        models = schema["components"]["schemas"]
        envelope = models["AchievementAwardsResponse"]
        self.assertEqual(
            set(envelope["properties"]),
            {"detail", "data", "info"},
        )
        self.assertTrue(
            {"detail", "data", "info"}.issubset(envelope["required"])
        )
        self.assertEqual(envelope["properties"]["data"]["type"], "array")
        self.assertEqual(
            envelope["properties"]["data"]["items"],
            {"$ref": "#/components/schemas/AchievementAward"},
        )
        self.assertEqual(
            envelope["properties"]["info"],
            {"$ref": "#/components/schemas/ResponseInfo"},
        )

        info = models["ResponseInfo"]["properties"]

        for name in ("count", "total"):
            self.assertEqual(info[name]["type"], "integer")

        for name in ("next", "previous"):
            with self.subTest(link=name):
                self.assertEqual(
                    {item["type"] for item in info[name]["anyOf"]},
                    {"string", "null"},
                )
                self.assertIsNone(info[name].get("default"))

        self.assertIn(
            {"BearerAuth": []},
            operation.get("security", []),
        )


if __name__ == "__main__":
    unittest.main()
