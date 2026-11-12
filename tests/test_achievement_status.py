"""Проверки бизнес-статусов ачивок.

Проверяются:
- обязательность статуса при создании;
- допустимые значения;
- частичное обновление и переходы;
- совместимость со старыми записями;
- запрет выдачи недоступных шаблонов;
- логическое удаление;
- HTTP-ошибки и описание OpenAPI.

POST и PATCH принимают только JSON.
Multipart отклоняется до вызова прикладного сервиса.

Registry, Corporation и Storage по сети не вызываются.
HTTP-тесты используют отдельное приложение с собственной
конфигурацией доступа, не меняя настройки рабочего приложения.
"""

import importlib
import json
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request
from pydantic import ValidationError

from app.exception_handlers import register_exception_handlers
from app.exceptions.main_exceptions import (
    FailedValidationException,
    NotFoundException,
)
from app.libs.auth.schema import AuthConfig, DebugMode
from app.libs.nestorlog.context import clear_context
from app.libs.session_context import SessionContextMiddleware
from app.openapi_docs import setup_openapi_docs
from app.schemas.achievement import (
    Achievement,
    AchievementCreateRequest,
    AchievementPatch,
    AchievementStatus,
)
from app.schemas.achievement_award import (
    AchievementAwardCreate,
    RegistryAwardResult,
)
from app.schemas.base.token_schemas import TokenInfo
from app.services.achievements.service import AchievementService


award_module = importlib.import_module(
    "app.services.achievements.award_service",
)
router_module = importlib.import_module(
    "app.routers.achievements",
)

STATUSES = tuple(item.value for item in AchievementStatus)


class AchievementStatusSchemaTests(unittest.TestCase):
    """Проверить входные схемы отдельно от сервисов и HTTP."""

    def test_create_accepts_every_business_status(self):
        """Каждый согласованный статус принимается без подстановки."""

        for status in STATUSES:
            with self.subTest(status=status):
                payload = AchievementCreateRequest(
                    name="Ачивка",
                    data={
                        "status": status,
                        "custom_attribute": {"keep": True},
                    },
                )

                self.assertEqual(payload.data["status"], status)
                self.assertEqual(
                    payload.data["custom_attribute"],
                    {"keep": True},
                )

    def test_create_requires_data_and_status(self):
        """Нельзя создать шаблон без явно указанного статуса."""

        invalid_payloads = (
            {},
            {"data": None},
            {"data": {}},
            {"data": {"description": "Без статуса"}},
        )

        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(ValidationError):
                    AchievementCreateRequest.model_validate(
                        {"name": "Ачивка", **payload},
                    )

    def test_invalid_statuses_are_rejected_on_create_and_patch(self):
        """Статус удаления и произвольные значения не принимаются."""

        invalid_statuses = (
            None,
            "",
            "inactive",
            "unknown",
            "ACTIVE",
            " active ",
            1,
            True,
            [],
            {},
        )

        for model in (AchievementCreateRequest, AchievementPatch):
            for status in invalid_statuses:
                with self.subTest(
                    model=model.__name__,
                    status=status,
                ):
                    with self.assertRaises(ValidationError):
                        model.model_validate(
                            {
                                "name": "Ачивка",
                                "data": {"status": status},
                            },
                        )

    def test_patch_does_not_require_status(self):
        """Обычное редактирование не требует повторять статус."""

        payloads = (
            {},
            {"name": "Новое имя"},
            {"data": {}},
            {"data": None},
            {"data": {"description": "Новое описание"}},
        )

        for payload in payloads:
            with self.subTest(payload=payload):
                AchievementPatch.model_validate(payload)

    def test_legacy_records_remain_readable(self):
        """Выходная схема не требует миграции старых записей."""

        for data in (
            None,
            {},
            {"description": "Старая запись"},
            {"status": None},
            {"status": "legacy-status"},
        ):
            with self.subTest(data=data):
                record = Achievement(
                    id=uuid4(),
                    project_id=uuid4(),
                    data=data,
                )

                self.assertEqual(record.data, data)

    def test_create_json_schema_describes_required_status(self):
        """OpenAPI-модель явно описывает обязательный data.status."""

        schema = AchievementCreateRequest.model_json_schema()
        data_schema = schema["properties"]["data"]

        self.assertIn("data", schema["required"])
        self.assertIn("status", data_schema["required"])
        self.assertEqual(
            data_schema["properties"]["status"]["enum"],
            list(STATUSES),
        )

    def test_patch_json_schema_does_not_require_status(self):
        """Для PATCH документация не делает status обязательным."""

        schema = AchievementPatch.model_json_schema()
        data_schema = schema["properties"]["data"]

        self.assertNotIn("data", schema.get("required", []))
        self.assertNotIn(
            "status",
            data_schema.get("required", []),
        )
        self.assertEqual(
            data_schema["properties"]["status"]["enum"],
            list(STATUSES),
        )


class AchievementStatusServiceTests(
    unittest.IsolatedAsyncioTestCase,
):
    """Проверить реальные методы каталога с подменённым Registry."""

    def setUp(self):
        """Подготовить независимый контекст и внешние заглушки."""

        self.project_id = uuid4()
        self.account_id = uuid4()
        self.achievement_id = uuid4()

        self.request = Request(
            {
                "type": "http",
                "method": "PATCH",
                "path": "/achievements",
                "headers": [],
            },
        )

        self.registry = SimpleNamespace(
            create=AsyncMock(),
            get=AsyncMock(),
            patch=AsyncMock(),
        )
        self.service = AchievementService(self.registry)

        context_patch = patch.object(
            self.service,
            "_token_context",
            return_value=TokenInfo(
                project_id=self.project_id,
                account_id=self.account_id,
            ),
        )
        context_patch.start()
        self.addCleanup(context_patch.stop)

    def make_record(self, status="active"):
        """Создать исходную запись с дополнительными атрибутами."""

        return Achievement(
            id=self.achievement_id,
            project_id=self.project_id,
            account_id=self.account_id,
            name="Ачивка",
            data={
                "status": status,
                "description": "Сохранить описание",
                "image_url": "https://storage.invalid/image.png",
            },
            meta={
                "status": "active",
                "flags": 7,
                "custom_marker": "keep",
            },
        )

    async def test_create_passes_each_status_to_registry(self):
        """Сервис передаёт выбранный статус без изменения."""

        for status in STATUSES:
            with self.subTest(status=status):
                self.registry.create.reset_mock()
                record = self.make_record(status)
                self.registry.create.return_value = record

                payload = AchievementCreateRequest(
                    name="Ачивка",
                    data={"status": status},
                )

                result = await self.service.create(
                    self.request,
                    payload,
                )

                self.assertIs(result, record)
                self.registry.create.assert_awaited_once()

                sent = self.registry.create.await_args.args[1]

                self.assertEqual(
                    sent.data,
                    {"status": status},
                )
                self.assertEqual(
                    sent.project_id,
                    self.project_id,
                )
                self.assertEqual(
                    sent.account_id,
                    self.account_id,
                )

    async def test_internal_copy_cannot_bypass_create_validation(self):
        """Внутренний model_copy не обходит сервисную проверку."""

        payload = AchievementCreateRequest(
            name="Ачивка",
            data={"status": "active"},
        ).model_copy(
            update={"data": {"status": "inactive"}},
        )

        with self.assertRaises(ValidationError):
            await self.service.create(
                self.request,
                payload,
            )

        self.registry.create.assert_not_awaited()

    async def test_all_business_transitions_are_allowed(self):
        """Все пары исходного и нового бизнес-статусов разрешены."""

        for source in STATUSES:
            for target in STATUSES:
                with self.subTest(source=source, target=target):
                    self.registry.get.reset_mock()
                    self.registry.patch.reset_mock()

                    current = self.make_record(source)
                    original = dict(current.data)
                    expected = {
                        **original,
                        "status": target,
                    }

                    self.registry.get.return_value = current
                    self.registry.patch.return_value = current.model_copy(
                        update={"data": expected},
                    )

                    payload = AchievementPatch(
                        data={"status": target},
                    )
                    result = await self.service.patch(
                        self.request,
                        self.achievement_id,
                        payload,
                    )

                    sent = self.registry.patch.await_args.args[2]

                    self.assertEqual(sent.data, expected)
                    self.assertEqual(result.data, expected)
                    self.assertEqual(current.data, original)
                    self.assertEqual(
                        payload.data,
                        {"status": target},
                    )

    async def test_patch_without_status_preserves_existing_status(self):
        """Редактирование описания не меняет статус шаблона."""

        for status in STATUSES:
            with self.subTest(status=status):
                current = self.make_record(status)
                expected = {
                    **current.data,
                    "description": "Новое описание",
                }

                self.registry.get.return_value = current
                self.registry.patch.return_value = current.model_copy(
                    update={"data": expected},
                )

                await self.service.patch(
                    self.request,
                    self.achievement_id,
                    AchievementPatch(
                        data={"description": "Новое описание"},
                    ),
                )

                sent = self.registry.patch.await_args.args[2]

                self.assertEqual(sent.data, expected)
                self.assertEqual(
                    sent.data["status"],
                    status,
                )

    async def test_unrelated_patch_preserves_legacy_data(self):
        """PATCH не навязывает новый статус старой записи."""

        for legacy_data in (
            {"description": "Старая запись"},
            {"status": "legacy-status"},
            {"status": None},
        ):
            with self.subTest(data=legacy_data):
                current = self.make_record().model_copy(
                    update={"data": legacy_data},
                )
                self.registry.get.return_value = current
                self.registry.patch.return_value = current

                await self.service.patch(
                    self.request,
                    self.achievement_id,
                    AchievementPatch(
                        data={"image_url": "new-url"},
                    ),
                )

                sent = self.registry.patch.await_args.args[2]

                self.assertEqual(
                    sent.data,
                    {
                        **legacy_data,
                        "image_url": "new-url",
                    },
                )

    async def test_delete_changes_only_technical_status(self):
        """Удаление сохраняет бизнес-статус и прочие метаданные."""

        for status in STATUSES:
            with self.subTest(status=status):
                self.registry.patch.reset_mock()
                current = self.make_record(status)

                original_meta = current.meta.model_dump(
                    exclude_none=True,
                )
                expected_meta = {
                    **original_meta,
                    "status": "inactive",
                }

                self.registry.get.return_value = current
                self.registry.patch.return_value = current.model_copy(
                    update={"meta": expected_meta},
                )

                await self.service.delete(
                    self.request,
                    self.achievement_id,
                )

                self.registry.patch.assert_awaited_once()
                sent = self.registry.patch.await_args.args[2]

                self.assertEqual(
                    sent.model_dump(exclude_none=True),
                    {"meta": expected_meta},
                )
                self.assertEqual(
                    current.data["status"],
                    status,
                )

    async def test_deleted_record_cannot_be_read_or_edited(self):
        """Техническое удаление блокирует обычные GET и PATCH."""

        deleted = self.make_record().model_copy(
            update={"meta": {"status": "inactive"}},
        )
        self.registry.get.return_value = deleted

        with self.assertRaises(NotFoundException):
            await self.service.get(
                self.request,
                self.achievement_id,
            )

        with self.assertRaises(NotFoundException):
            await self.service.patch(
                self.request,
                self.achievement_id,
                AchievementPatch(
                    data={"status": "active"},
                ),
            )

        self.registry.patch.assert_not_awaited()


class AchievementAwardStatusTests(
    unittest.IsolatedAsyncioTestCase,
):
    """Проверить статус перед выдачей без внешних сетевых вызовов."""

    def setUp(self):
        """Подменить авторизацию и внешние границы выдачи."""

        self.project_id = uuid4()
        self.organization_id = uuid4()
        self.user_id = uuid4()
        self.employee_id = uuid4()
        self.achievement_id = uuid4()

        self.request = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/achievement-awards",
                "headers": [],
            },
        )

        self.service = award_module.AchievementAwardService()

        context_patch = patch.object(
            self.service,
            "authorization_context",
            return_value=(
                TokenInfo(
                    project_id=self.project_id,
                    user_id=self.user_id,
                ),
                self.organization_id,
            ),
        )
        context_patch.start()
        self.addCleanup(context_patch.stop)

        recipient_patch = patch.object(
            self.service,
            "validate_recipient",
            new_callable=AsyncMock,
        )
        self.recipient = recipient_patch.start()
        self.addCleanup(recipient_patch.stop)

        get_patch = patch.object(
            award_module.achievement_registry_client,
            "get",
            new_callable=AsyncMock,
        )
        self.get_achievement = get_patch.start()
        self.addCleanup(get_patch.stop)

        create_patch = patch.object(
            award_module.award_registry_client,
            "create",
            new_callable=AsyncMock,
        )
        self.create_award = create_patch.start()
        self.addCleanup(create_patch.stop)

        self.create_award.return_value = RegistryAwardResult(
            id=uuid4(),
            project_id=self.project_id,
            object_type="boost_achievement_award",
            object_item=self.achievement_id,
            object_code="test-award",
            created_date=datetime.now(timezone.utc),
            meta={"status": "active"},
            data={
                "employee_id": str(self.employee_id),
                "granted_by": str(self.user_id),
                "reason": "Основание",
            },
        )

        self.payload = AchievementAwardCreate(
            achievement_id=self.achievement_id,
            employee_id=self.employee_id,
            reason="Основание",
        )

    def make_record(self, data, meta=None):
        """Создать запись без ужесточения старых выходных данных."""

        return Achievement(
            id=self.achievement_id,
            project_id=self.project_id,
            data=data,
            meta=meta,
        )

    async def test_active_template_can_be_awarded(self):
        """Активный бизнес-статус допускает новую выдачу."""

        self.get_achievement.return_value = self.make_record(
            {"status": "active"},
            {"status": "active"},
        )

        result = await self.service.create(
            self.request,
            self.payload,
        )

        self.assertEqual(
            result.achievement_id,
            self.achievement_id,
        )
        self.recipient.assert_awaited_once_with(
            self.request,
            profile_id=self.employee_id,
            organization_id=self.organization_id,
        )
        self.create_award.assert_awaited_once_with(
            self.request,
            project_id=self.project_id,
            achievement_id=self.achievement_id,
            employee_id=self.employee_id,
            granted_by=self.user_id,
            reason="Основание",
        )

    async def test_non_active_business_states_are_rejected(self):
        """Черновики, архив и неизвестные состояния не выдаются."""

        for data in (
            None,
            {},
            {"status": None},
            {"status": "draft"},
            {"status": "archived"},
            {"status": "legacy-status"},
            {"status": "inactive"},
        ):
            with self.subTest(data=data):
                self.recipient.reset_mock()
                self.create_award.reset_mock()

                self.get_achievement.return_value = self.make_record(
                    data,
                    {"status": "active"},
                )

                with self.assertRaises(
                    FailedValidationException,
                ) as caught:
                    await self.service.create(
                        self.request,
                        self.payload,
                    )

                self.assertEqual(
                    caught.exception.detail["code"],
                    "ACHIEVEMENT_NOT_ACTIVE",
                )
                self.recipient.assert_not_awaited()
                self.create_award.assert_not_awaited()

    async def test_deleted_template_is_rejected_with_dict_metadata(self):
        """Словарь метаданных также должен блокировать выдачу."""

        record = self.make_record(
            {"status": "active"},
        )
        self.get_achievement.return_value = record.model_copy(
            update={"meta": {"status": "inactive"}},
        )

        with self.assertRaises(FailedValidationException):
            await self.service.create(
                self.request,
                self.payload,
            )

        self.recipient.assert_not_awaited()
        self.create_award.assert_not_awaited()

    async def test_missing_metadata_keeps_legacy_behavior(self):
        """Не добавлять новую обязательность meta старым записям."""

        self.get_achievement.return_value = self.make_record(
            {"status": "active"},
        )

        await self.service.create(
            self.request,
            self.payload,
        )

        self.create_award.assert_awaited_once()


class AchievementStatusHTTPTests(
    unittest.IsolatedAsyncioTestCase,
):
    """Проверить HTTP-границу и OpenAPI без внешнего сервера."""

    def setUp(self):
        """Создать отдельное приложение с собственной политикой.

        DEV относится только к этому тестовому приложению.
        Глобальные настройки авторизации не переключаются.

        Проверки настоящих JWT и прав доступа остаются
        в специализированных наборах авторизации.
        """

        clear_context()
        self.addCleanup(clear_context)

        self.project_id = uuid4()
        self.achievement_id = uuid4()

        self.app = FastAPI()
        self.app.state.auth_config = AuthConfig(
            debug_mode=DebugMode.DEV,
            permissions={},
            groups={},
        )

        self.app.add_middleware(SessionContextMiddleware)
        self.app.include_router(router_module.router)

        register_exception_handlers(self.app)
        setup_openapi_docs(self.app)

    async def send(self, method, path, payload):
        """Отправить JSON непосредственно в ASGI-приложение."""

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://test",
        ) as client:
            return await client.request(
                method,
                path,
                headers={
                    "Project-ID": str(self.project_id),
                },
                json=payload,
            )

    async def test_invalid_create_is_rejected_before_service(self):
        """Некорректный статус не запускает бизнес-операцию."""

        for payload in (
            {},
            {"data": {}},
            {"data": {"status": None}},
            {"data": {"status": "inactive"}},
            {"data": {"status": "unknown"}},
        ):
            with self.subTest(payload=payload):
                with patch.object(
                    router_module.achievement_service,
                    "create",
                    new_callable=AsyncMock,
                ) as operation:
                    response = await self.send(
                        "POST",
                        "/achievements",
                        {"name": "Ачивка", **payload},
                    )

                self.assertEqual(
                    response.status_code,
                    400,
                    response.text,
                )
                self.assertEqual(
                    response.json()["detail"]["code"],
                    "BAD_REQUEST",
                )
                operation.assert_not_called()
                operation.assert_not_awaited()

    async def test_invalid_patch_is_rejected_before_service(self):
        """PATCH с явно неверным статусом отклоняется."""

        with patch.object(
            router_module.achievement_service,
            "patch",
            new_callable=AsyncMock,
        ) as operation:
            response = await self.send(
                "PATCH",
                f"/achievements/{self.achievement_id}",
                {"data": {"status": None}},
            )

        self.assertEqual(
            response.status_code,
            400,
            response.text,
        )
        self.assertEqual(
            response.json()["detail"]["code"],
            "BAD_REQUEST",
        )
        operation.assert_not_called()
        operation.assert_not_awaited()

    async def test_multipart_is_rejected_before_service(self):
        """Отклонить multipart независимо от вложенного статуса.

        Даже корректный active не делает файловую форму допустимой.
        Проверка статуса multipart-payload больше не выполняется:
        этот формат целиком исключён из контракта POST и PATCH.
        """

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://test",
        ) as client:
            for method in ("POST", "PATCH"):
                for status in ("active", "inactive"):
                    with self.subTest(
                        method=method,
                        status=status,
                    ):
                        path = (
                            "/achievements"
                            if method == "POST"
                            else f"/achievements/{self.achievement_id}"
                        )

                        with (
                            patch.object(
                                router_module.achievement_service,
                                "create",
                                new_callable=AsyncMock,
                            ) as create_operation,
                            patch.object(
                                router_module.achievement_service,
                                "patch",
                                new_callable=AsyncMock,
                            ) as patch_operation,
                        ):
                            response = await client.request(
                                method,
                                path,
                                headers={
                                    "Project-ID": str(self.project_id),
                                },
                                data={
                                    "payload": json.dumps(
                                        {"data": {"status": status}},
                                    ),
                                },
                                files={
                                    "file": (
                                        "image.png",
                                        b"not-processed",
                                        "image/png",
                                    ),
                                },
                            )

                        self.assertEqual(
                            response.status_code,
                            415,
                            response.text,
                        )
                        body = response.json()

                        self.assertEqual(
                            set(body),
                            {"detail"},
                        )
                        self.assertEqual(
                            body["detail"]["code"],
                            "UNSUPPORTED_MEDIA_TYPE",
                        )

                        create_operation.assert_not_called()
                        create_operation.assert_not_awaited()
                        patch_operation.assert_not_called()
                        patch_operation.assert_not_awaited()

    def test_openapi_keeps_json_and_status_rules(self):
        """Документация сохраняет JSON и правила бизнес-статусов."""

        schema = self.app.openapi()
        models = schema["components"]["schemas"]

        create_data = models["AchievementCreateRequest"]["properties"][
            "data"
        ]
        patch_data = models["AchievementPatch"]["properties"]["data"]

        self.assertIn(
            "status",
            create_data["required"],
        )
        self.assertNotIn(
            "status",
            patch_data.get("required", []),
        )

        self.assertEqual(
            create_data["properties"]["status"]["enum"],
            list(STATUSES),
        )
        self.assertEqual(
            patch_data["properties"]["status"]["enum"],
            list(STATUSES),
        )

        for path, method in (
            ("/achievements", "post"),
            ("/achievements/{achievement_id}", "patch"),
        ):
            with self.subTest(path=path, method=method):
                operation = schema["paths"][path][method]

                self.assertEqual(
                    set(operation["requestBody"]["content"]),
                    {"application/json"},
                )
                self.assertIn(
                    {"BearerAuth": []},
                    operation["security"],
                )


if __name__ == "__main__":
    unittest.main()
