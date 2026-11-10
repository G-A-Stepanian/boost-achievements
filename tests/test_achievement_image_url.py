"""Проверки сохранения готовой ссылки изображения.

Используется настоящий AchievementService.
Контекст авторизации и граница Registry заменяются тестовыми объектами.

Проверяется:
- передача готовой ссылки при создании;
- создание без изображения;
- замена ссылки без потери остальных бизнес-атрибутов;
- отсутствие изменения data при PATCH только названия;
- сохранение ссылки при изменении других бизнес-полей;
- отсутствие очистки данных при передаче пустого data;
- запрет изменения чужой или удалённой ачивки.

Файловое хранилище и внешние HTTP-сервисы не вызываются.
Проверки относятся к логике сервиса и аргументам Registry-клиента,
а не к фактическому сохранению в работающем внешнем Registry.
"""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

from starlette.requests import Request

from app.exceptions.main_exceptions import NotFoundException
from app.schemas.achievement import (
    Achievement,
    AchievementCreate,
    AchievementCreateRequest,
    AchievementPatch,
)
from app.schemas.base.token_schemas import TokenInfo
from app.services.achievements.service import AchievementService


class AchievementImageUrlTests(unittest.IsolatedAsyncioTestCase):
    """Проверить создание и обновление с готовым image_url."""

    def setUp(self) -> None:
        """Подготовить независимые данные и подмену контекста."""

        self.project_id = uuid4()
        self.account_id = uuid4()
        self.achievement_id = uuid4()

        self.old_image_url = (
            "https://storage.example.invalid/old-achievement.png"
        )
        self.new_image_url = (
            "https://storage.example.invalid/new-achievement.png"
        )

        self.request = Request(
            {
                "type": "http",
                "method": "POST",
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

    def make_achievement(
        self,
        *,
        project_id: UUID | None = None,
        hidden: bool = False,
    ) -> Achievement:
        """Создать запись со старой ссылкой и бизнес-атрибутами."""

        return Achievement(
            id=self.achievement_id,
            project_id=(
                self.project_id
                if project_id is None
                else project_id
            ),
            account_id=self.account_id,
            object_code="first-task-completed",
            name="Первый шаг",
            meta={
                "status": "inactive" if hidden else "active",
            },
            data={
                "status": "active",
                "description": "За выполнение первого задания",
                "criterion": "Выполнить первое задание",
                "image_url": self.old_image_url,
            },
        )

    async def test_create_passes_image_url_to_registry(self):
        """Передать ссылку, статус и остальные данные без изменений."""

        payload = AchievementCreateRequest(
            object_code="first-task-completed",
            name="Первый шаг",
            data={
                "description": "За выполнение первого задания",
                "image_url": self.new_image_url,
                "status": "active",
            },
        )
        created = Achievement(
            id=self.achievement_id,
            project_id=self.project_id,
            account_id=self.account_id,
            object_code=payload.object_code,
            name=payload.name,
            data=dict(payload.data),
        )
        self.registry.create.return_value = created

        result = await self.service.create(
            self.request,
            payload,
        )

        self.registry.create.assert_awaited_once()
        call = self.registry.create.await_args

        self.assertEqual(call.kwargs, {})
        self.assertEqual(len(call.args), 2)

        actual_request, registry_payload = call.args

        self.assertIs(actual_request, self.request)
        self.assertIsInstance(
            registry_payload,
            AchievementCreate,
        )
        self.assertEqual(
            registry_payload.project_id,
            self.project_id,
        )
        self.assertEqual(
            registry_payload.account_id,
            self.account_id,
        )
        self.assertEqual(
            registry_payload.name,
            payload.name,
        )
        self.assertEqual(
            registry_payload.object_code,
            payload.object_code,
        )
        self.assertEqual(
            registry_payload.data,
            payload.data,
        )
        self.assertEqual(
            registry_payload.data["image_url"],
            self.new_image_url,
        )
        self.assertNotIn(
            "image_file_id",
            registry_payload.data,
        )

        self.assertIs(result, created)
        self.registry.get.assert_not_awaited()
        self.registry.patch.assert_not_awaited()

    async def test_patch_replaces_url_and_preserves_other_data(self):
        """Заменить URL без потери статуса, описания и критерия."""

        current = self.make_achievement()
        original_data = dict(current.data)

        payload = AchievementPatch(
            data={"image_url": self.new_image_url},
        )
        expected_data = {
            **original_data,
            "image_url": self.new_image_url,
        }
        updated = current.model_copy(
            update={"data": expected_data},
        )

        self.registry.get.return_value = current
        self.registry.patch.return_value = updated

        result = await self.service.patch(
            self.request,
            self.achievement_id,
            payload,
        )

        self.registry.get.assert_awaited_once_with(
            self.request,
            self.achievement_id,
        )
        self.registry.patch.assert_awaited_once()

        call = self.registry.patch.await_args

        self.assertEqual(call.kwargs, {})
        self.assertEqual(len(call.args), 3)

        actual_request, actual_id, registry_payload = call.args

        self.assertIs(actual_request, self.request)
        self.assertEqual(actual_id, self.achievement_id)
        self.assertIsInstance(
            registry_payload,
            AchievementPatch,
        )
        self.assertEqual(
            registry_payload.model_dump(exclude_none=True),
            {"data": expected_data},
        )
        self.assertNotIn(
            "image_file_id",
            registry_payload.data,
        )
        self.assertEqual(
            current.data,
            original_data,
        )
        self.assertEqual(
            payload.data,
            {"image_url": self.new_image_url},
        )
        self.assertIs(result, updated)
        self.registry.create.assert_not_awaited()

    async def test_patch_name_only_does_not_overwrite_image_data(self):
        """При изменении названия не отправлять очистку data.

        Если входной PATCH не содержит data, сервис не должен
        добавлять data=None или заменять бизнес-атрибуты пустым
        словарём в передаваемом Registry изменении.
        """

        current = self.make_achievement()
        original_data = dict(current.data)

        payload = AchievementPatch(
            name="Обновлённое название",
        )
        updated = current.model_copy(
            update={"name": payload.name},
        )

        self.registry.get.return_value = current
        self.registry.patch.return_value = updated

        result = await self.service.patch(
            self.request,
            self.achievement_id,
            payload,
        )

        self.registry.get.assert_awaited_once_with(
            self.request,
            self.achievement_id,
        )
        self.registry.patch.assert_awaited_once()

        call = self.registry.patch.await_args

        self.assertEqual(call.kwargs, {})
        self.assertEqual(len(call.args), 3)

        actual_request, actual_id, registry_payload = call.args

        self.assertIs(actual_request, self.request)
        self.assertEqual(actual_id, self.achievement_id)
        self.assertIsInstance(
            registry_payload,
            AchievementPatch,
        )
        self.assertEqual(
            registry_payload.model_dump(exclude_none=True),
            {"name": "Обновлённое название"},
        )
        self.assertIsNone(registry_payload.data)

        self.assertEqual(current.data, original_data)
        self.assertEqual(
            current.data["image_url"],
            self.old_image_url,
        )
        self.assertIsNone(payload.data)
        self.assertIs(result, updated)
        self.registry.create.assert_not_awaited()

    async def test_patch_other_data_preserves_existing_image_url(self):
        """Изменить описание, сохранив ссылку и остальные поля."""

        current = self.make_achievement()
        original_data = dict(current.data)

        payload = AchievementPatch(
            data={
                "description": "Обновлённое описание",
            },
        )
        expected_data = {
            **original_data,
            "description": "Обновлённое описание",
        }
        updated = current.model_copy(
            update={"data": expected_data},
        )

        self.registry.get.return_value = current
        self.registry.patch.return_value = updated

        result = await self.service.patch(
            self.request,
            self.achievement_id,
            payload,
        )

        self.registry.get.assert_awaited_once_with(
            self.request,
            self.achievement_id,
        )
        self.registry.patch.assert_awaited_once()

        registry_payload = self.registry.patch.await_args.args[2]

        self.assertIsInstance(
            registry_payload,
            AchievementPatch,
        )
        self.assertEqual(
            registry_payload.model_dump(exclude_none=True),
            {"data": expected_data},
        )
        self.assertEqual(
            registry_payload.data["image_url"],
            self.old_image_url,
        )
        self.assertEqual(
            registry_payload.data["status"],
            original_data["status"],
        )
        self.assertEqual(
            registry_payload.data["criterion"],
            original_data["criterion"],
        )

        self.assertEqual(current.data, original_data)
        self.assertEqual(
            payload.data,
            {"description": "Обновлённое описание"},
        )
        self.assertIs(result, updated)
        self.registry.create.assert_not_awaited()

    async def test_patch_empty_data_preserves_existing_image_url(self):
        """Пустой словарь data не очищает сохранённые атрибуты.

        Существующий контракт использует объединение словарей.
        Поэтому data={} не является командой удалить изображение
        или остальные бизнес-данные.
        """

        current = self.make_achievement()
        original_data = dict(current.data)

        payload = AchievementPatch(data={})

        self.registry.get.return_value = current
        self.registry.patch.return_value = current

        result = await self.service.patch(
            self.request,
            self.achievement_id,
            payload,
        )

        self.registry.get.assert_awaited_once_with(
            self.request,
            self.achievement_id,
        )
        self.registry.patch.assert_awaited_once()

        registry_payload = self.registry.patch.await_args.args[2]

        self.assertIsInstance(
            registry_payload,
            AchievementPatch,
        )
        self.assertEqual(
            registry_payload.model_dump(exclude_none=True),
            {"data": original_data},
        )
        self.assertEqual(
            registry_payload.data["image_url"],
            self.old_image_url,
        )
        self.assertEqual(current.data, original_data)
        self.assertEqual(payload.data, {})
        self.assertIs(result, current)
        self.registry.create.assert_not_awaited()

    async def test_create_without_image_is_supported(self):
        """Обязательный статус не делает изображение обязательным."""

        payload = AchievementCreateRequest(
            object_code="achievement-without-image",
            name="Без изображения",
            data={
                "description": "Ачивка без изображения",
                "status": "active",
            },
        )
        created = Achievement(
            id=self.achievement_id,
            project_id=self.project_id,
            account_id=self.account_id,
            object_code=payload.object_code,
            name=payload.name,
            data=dict(payload.data),
        )
        self.registry.create.return_value = created

        result = await self.service.create(
            self.request,
            payload,
        )

        self.registry.create.assert_awaited_once()
        call = self.registry.create.await_args

        self.assertEqual(len(call.args), 2)

        registry_payload = call.args[1]

        self.assertIsInstance(
            registry_payload,
            AchievementCreate,
        )
        self.assertEqual(
            registry_payload.data,
            payload.data,
        )
        self.assertNotIn(
            "image_url",
            registry_payload.data,
        )
        self.assertNotIn(
            "image_file_id",
            registry_payload.data,
        )

        self.assertIs(result, created)
        self.registry.get.assert_not_awaited()
        self.registry.patch.assert_not_awaited()

    async def test_patch_rejects_achievement_from_another_project(self):
        """Чужой проект отклоняется до записи изменений."""

        self.registry.get.return_value = self.make_achievement(
            project_id=uuid4(),
        )
        payload = AchievementPatch(
            data={"image_url": self.new_image_url},
        )

        with self.assertRaises(NotFoundException):
            await self.service.patch(
                self.request,
                self.achievement_id,
                payload,
            )

        self.registry.get.assert_awaited_once_with(
            self.request,
            self.achievement_id,
        )
        self.registry.patch.assert_not_awaited()
        self.registry.create.assert_not_awaited()

    async def test_patch_rejects_hidden_achievement(self):
        """Технически удалённая запись не редактируется."""

        self.registry.get.return_value = self.make_achievement(
            hidden=True,
        )
        payload = AchievementPatch(
            data={"image_url": self.new_image_url},
        )

        with self.assertRaises(NotFoundException):
            await self.service.patch(
                self.request,
                self.achievement_id,
                payload,
            )

        self.registry.get.assert_awaited_once_with(
            self.request,
            self.achievement_id,
        )
        self.registry.patch.assert_not_awaited()
        self.registry.create.assert_not_awaited()

    def test_attach_image_method_is_absent(self):
        """Отдельный устаревший attach_image не возвращается."""

        self.assertFalse(
            hasattr(AchievementService, "attach_image"),
        )
        self.assertFalse(
            hasattr(self.service, "attach_image"),
        )


if __name__ == "__main__":
    unittest.main()
