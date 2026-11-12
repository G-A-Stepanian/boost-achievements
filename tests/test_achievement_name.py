"""Регрессия Bug-006: обязательное непустое название ачивки.

Проверяются входные схемы, реальный сервис, HTTP-граница и OpenAPI.
Внешние Registry, Storage и Corporation не вызываются.
Авторизация рабочего приложения и файлы окружения не меняются.
"""

import importlib
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request
from pydantic import ValidationError

from app.exception_handlers import register_exception_handlers
from app.libs.auth.schema import AuthConfig, DebugMode
from app.libs.nestorlog.context import clear_context
from app.libs.session_context import SessionContextMiddleware
from app.openapi_docs import setup_openapi_docs
from app.schemas.achievement import (
    Achievement,
    AchievementCreate,
    AchievementCreateRequest,
    AchievementList,
    AchievementPatch,
)
from app.schemas.base.token_schemas import TokenInfo
from app.services.achievements.service import AchievementService


router_module = importlib.import_module("app.routers.achievements")

INVALID_NAMES = (None, "", " ", "\t\r\n", 1, 1.5, True, [], {})


class AchievementNameSchemaTests(unittest.TestCase):
    """Проверить правила имени без HTTP и внешних зависимостей."""

    def test_create_requires_name(self):
        """Одних object_code и data для создания недостаточно."""

        with self.assertRaises(ValidationError) as caught:
            AchievementCreateRequest.model_validate(
                {
                    "object_code": "bug-006",
                    "data": {"status": "active"},
                },
            )

        self.assertTrue(
            any(error["loc"] == ("name",) for error in caught.exception.errors()),
        )

    def test_create_rejects_invalid_names(self):
        """Не принимать null, пробелы и значения другого типа."""

        for value in INVALID_NAMES:
            with self.subTest(value=value):
                with self.assertRaises(ValidationError):
                    AchievementCreateRequest.model_validate(
                        {"name": value, "data": {"status": "active"}},
                    )

    def test_patch_rejects_explicit_invalid_names(self):
        """Явно переданное имя должно быть непустой строкой."""

        for value in INVALID_NAMES:
            with self.subTest(value=value):
                with self.assertRaises(ValidationError):
                    AchievementPatch.model_validate({"name": value})

    def test_valid_name_is_preserved_without_normalization(self):
        """Не менять регистр и пробелы вокруг непустого названия."""

        for name in ("Ачивка", "SVG", "  Новый тест  "):
            with self.subTest(name=name):
                created = AchievementCreateRequest(
                    name=name,
                    data={"status": "active", "custom": {"keep": True}},
                )
                updated = AchievementPatch(name=name)
                self.assertEqual(created.name, name)
                self.assertEqual(updated.name, name)
                self.assertEqual(created.data["custom"], {"keep": True})

    def test_patch_can_omit_name(self):
        """Отсутствующее поле не становится явным null."""

        for data in ({}, {"data": {"description": "Описание"}}):
            with self.subTest(data=data):
                payload = AchievementPatch.model_validate(data)
                self.assertNotIn("name", payload.model_fields_set)
                self.assertNotIn("name", payload.model_dump(exclude_unset=True))

    def test_internal_and_legacy_models_remain_compatible(self):
        """Не требовать название при разборе старой записи Registry."""

        for name_data in ({}, {"name": None}, {"name": ""}):
            with self.subTest(name_data=name_data):
                record = Achievement(
                    id=uuid4(),
                    project_id=uuid4(),
                    data={"description": "Старая запись"},
                    **name_data,
                )
                self.assertEqual(record.name, name_data.get("name"))

        internal = AchievementCreate(project_id=uuid4())
        self.assertIsNone(internal.name)

    def test_create_schema_requires_nonblank_string(self):
        """В OpenAPI name обязателен и не допускает null."""

        schema = AchievementCreateRequest.model_json_schema()
        field = schema["properties"]["name"]
        self.assertIn("name", schema["required"])
        self.assertEqual(field["type"], "string")
        self.assertEqual(field["minLength"], 1)
        self.assertEqual(field["pattern"], r"\S")
        self.assertNotIn("anyOf", field)

    def test_patch_schema_describes_optional_nonnull_name(self):
        """Необязательность поля не означает допустимость null."""

        schema = AchievementPatch.model_json_schema()
        field = schema["properties"]["name"]
        self.assertNotIn("name", schema.get("required", []))
        self.assertEqual(field["type"], "string")
        self.assertEqual(field["minLength"], 1)
        self.assertEqual(field["pattern"], r"\S")
        self.assertNotIn("anyOf", field)
        self.assertNotIn("default", field)


class AchievementNameServiceTests(unittest.IsolatedAsyncioTestCase):
    """Проверить сервисную валидацию и частичное обновление."""

    def setUp(self):
        """Подготовить контекст и подменить только границу Registry."""

        self.project_id = uuid4()
        self.achievement_id = uuid4()
        self.request = Request(
            {"type": "http", "method": "PATCH", "path": "/", "headers": []},
        )
        self.record = Achievement(
            id=self.achievement_id,
            project_id=self.project_id,
            name="Исходное название",
            meta={"status": "active"},
            data={
                "status": "active",
                "description": "Старое описание",
                "image_url": "https://storage.invalid/icon.svg",
            },
        )
        self.registry = SimpleNamespace(
            create=AsyncMock(return_value=self.record),
            get=AsyncMock(return_value=self.record),
            patch=AsyncMock(return_value=self.record),
        )
        self.service = AchievementService(self.registry)
        context_patch = patch.object(
            self.service,
            "_token_context",
            return_value=TokenInfo(project_id=self.project_id),
        )
        context_patch.start()
        self.addCleanup(context_patch.stop)

    async def test_create_passes_name_to_registry(self):
        """Передать название в Registry без подстановок."""

        payload = AchievementCreateRequest(
            name="Новое название",
            data={"status": "active"},
        )
        await self.service.create(self.request, payload)
        self.registry.create.assert_awaited_once()
        sent = self.registry.create.await_args.args[1]
        self.assertEqual(sent.name, payload.name)
        self.assertEqual(sent.project_id, self.project_id)

    async def test_internal_copy_cannot_bypass_name_validation(self):
        """Повторно проверять имя после внутреннего model_copy."""

        valid = AchievementCreateRequest(
            name="Ачивка",
            data={"status": "active"},
        )
        for name in (None, "", " "):
            with self.subTest(name=name):
                self.registry.create.reset_mock()
                invalid = valid.model_copy(update={"name": name})
                with self.assertRaises(ValidationError):
                    await self.service.create(self.request, invalid)
                self.registry.create.assert_not_awaited()

    async def test_patch_without_name_preserves_name_and_image(self):
        """Изменить описание без повторной передачи name и image_url."""

        payload = AchievementPatch(data={"description": "Новое описание"})
        await self.service.patch(self.request, self.achievement_id, payload)
        self.registry.patch.assert_awaited_once()
        sent = self.registry.patch.await_args.args[2]
        updates = sent.model_dump(exclude_none=True)
        self.assertNotIn("name", updates)
        self.assertEqual(updates["data"]["description"], "Новое описание")
        self.assertEqual(updates["data"]["image_url"], self.record.data["image_url"])
        self.assertEqual(self.record.name, "Исходное название")
        self.assertNotIn("name", payload.model_fields_set)

    async def test_name_only_patch_does_not_replace_data(self):
        """При смене названия не очищать бизнес-атрибуты."""

        await self.service.patch(
            self.request,
            self.achievement_id,
            AchievementPatch(name="Новое название"),
        )
        sent = self.registry.patch.await_args.args[2]
        self.assertEqual(
            sent.model_dump(exclude_none=True),
            {"name": "Новое название"},
        )

    async def test_unrelated_patch_of_legacy_record_is_allowed(self):
        """Не требовать исправить старое имя при смене описания."""

        self.registry.get.return_value = self.record.model_copy(
            update={"name": None},
        )
        await self.service.patch(
            self.request,
            self.achievement_id,
            AchievementPatch(data={"description": "Новое описание"}),
        )
        self.registry.patch.assert_awaited_once()
        sent = self.registry.patch.await_args.args[2]
        self.assertNotIn("name", sent.model_dump(exclude_none=True))

    async def test_legacy_record_can_be_named(self):
        """Разрешить назначить имя ранее созданной безымянной записи."""

        self.registry.get.return_value = self.record.model_copy(
            update={"name": None},
        )
        await self.service.patch(
            self.request,
            self.achievement_id,
            AchievementPatch(name="Восстановленное название"),
        )
        sent = self.registry.patch.await_args.args[2]
        self.assertEqual(sent.name, "Восстановленное название")

    async def test_internal_patch_copy_with_null_is_rejected(self):
        """exclude_unset не должен скрывать явно переданный null."""

        invalid = AchievementPatch().model_copy(update={"name": None})
        with self.assertRaises(ValidationError):
            await self.service.patch(self.request, self.achievement_id, invalid)
        self.registry.get.assert_not_awaited()
        self.registry.patch.assert_not_awaited()


class AchievementNameHTTPTests(unittest.IsolatedAsyncioTestCase):
    """Проверить настоящий роутер и сервис без внешних запросов."""

    def setUp(self):
        """Использовать отдельное приложение и тестовый контекст."""

        clear_context()
        self.addCleanup(clear_context)
        self.project_id = uuid4()
        self.achievement_id = uuid4()
        self.record = Achievement(
            id=self.achievement_id,
            project_id=self.project_id,
            name="Ачивка",
            meta={"status": "active"},
            data={"status": "active"},
        )
        self.registry = SimpleNamespace(
            create=AsyncMock(return_value=self.record),
            get=AsyncMock(return_value=self.record),
            patch=AsyncMock(return_value=self.record),
            list=AsyncMock(
                return_value=AchievementList(count=1, results=[self.record]),
            ),
        )
        for operation in (
            patch.object(
                router_module.achievement_service,
                "registry_client",
                self.registry,
            ),
            patch.object(
                router_module.achievement_service,
                "_token_context",
                return_value=TokenInfo(project_id=self.project_id),
            ),
        ):
            operation.start()
            self.addCleanup(operation.stop)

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

    async def send(self, method, path, payload=None):
        """Вызвать ASGI напрямую без production-lifespan."""

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://test",
        ) as client:
            kwargs = {"headers": {"Project-ID": str(self.project_id)}}
            if payload is not None:
                kwargs["json"] = payload
            return await client.request(method, path, **kwargs)

    def assert_bad_request(self, response):
        """Сохранить безопасный стандартный конверт ошибки."""

        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(
            response.json(),
            {
                "detail": {
                    "code": "BAD_REQUEST",
                    "message": "Ошибка форматного контроля входных данных",
                },
            },
        )

    async def test_create_without_name_is_rejected_before_registry(self):
        """Воспроизведение Bug-006 теперь должно завершаться HTTP 400."""

        response = await self.send(
            "POST",
            "/achievements",
            {"object_code": "bug-006", "data": {"status": "active"}},
        )
        self.assert_bad_request(response)
        self.registry.create.assert_not_awaited()

    async def test_invalid_create_names_are_rejected_before_registry(self):
        """Проверить каждое неверное имя при корректном data.status."""

        for name in INVALID_NAMES:
            with self.subTest(name=name):
                response = await self.send(
                    "POST",
                    "/achievements",
                    {"name": name, "data": {"status": "active"}},
                )
                self.assert_bad_request(response)
                self.registry.create.assert_not_awaited()

    async def test_invalid_patch_names_are_rejected_before_registry(self):
        """Неверное имя отклоняется до чтения и записи Registry."""

        for name in INVALID_NAMES:
            with self.subTest(name=name):
                response = await self.send(
                    "PATCH",
                    f"/achievements/{self.achievement_id}",
                    {"name": name},
                )
                self.assert_bad_request(response)
                self.registry.get.assert_not_awaited()
                self.registry.patch.assert_not_awaited()

    async def test_valid_create_without_image_returns_201(self):
        """Имя обязательно, но изображение остаётся необязательным."""

        response = await self.send(
            "POST",
            "/achievements",
            {"name": "Ачивка", "data": {"status": "active"}},
        )
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(set(body), {"detail", "data", "info"})
        self.assertEqual(body["detail"]["code"], "OK")
        self.assertEqual(len(body["data"]), 1)
        self.assertEqual(body["data"][0]["name"], "Ачивка")
        self.registry.create.assert_awaited_once()

    async def test_patch_without_name_reaches_real_service(self):
        """Проверить цепочку PATCH, включая повторную валидацию."""

        response = await self.send(
            "PATCH",
            f"/achievements/{self.achievement_id}",
            {"data": {"description": "Новое описание"}},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.registry.patch.assert_awaited_once()
        sent = self.registry.patch.await_args.args[2]
        self.assertNotIn("name", sent.model_dump(exclude_none=True))

    async def test_legacy_record_remains_readable_in_card_and_catalog(self):
        """Выходные DTO и GET не требуют миграции старых записей."""

        legacy = self.record.model_copy(update={"name": None})
        self.registry.get.return_value = legacy
        self.registry.list.return_value = AchievementList(
            count=1,
            results=[legacy],
        )
        for path in (
            f"/achievements/{self.achievement_id}",
            "/achievements",
        ):
            with self.subTest(path=path):
                response = await self.send("GET", path)
                self.assertEqual(response.status_code, 200, response.text)
                body = response.json()
                self.assertEqual(len(body["data"]), 1)
                self.assertEqual(body["data"][0]["id"], str(self.achievement_id))
                self.assertIsNone(body["data"][0].get("name"))

    def test_openapi_describes_name_without_changing_media_type(self):
        """Генератор OpenAPI должен использовать изменённые модели."""

        document = self.app.openapi()
        models = document["components"]["schemas"]
        create = models["AchievementCreateRequest"]
        update = models["AchievementPatch"]
        self.assertIn("name", create["required"])
        self.assertNotIn("name", update.get("required", []))
        for model in (create, update):
            self.assertEqual(model["properties"]["name"]["type"], "string")
            self.assertNotIn("anyOf", model["properties"]["name"])
        for path, method in (
            ("/achievements", "post"),
            ("/achievements/{achievement_id}", "patch"),
        ):
            operation = document["paths"][path][method]
            self.assertEqual(
                set(operation["requestBody"]["content"]),
                {"application/json"},
            )
            self.assertIn({"BearerAuth": []}, operation["security"])


if __name__ == "__main__":
    unittest.main()
