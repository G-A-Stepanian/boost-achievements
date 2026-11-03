"""Изолированные проверки работы с готовой ссылкой на изображение.

Новый сценарий:
1. Клиент самостоятельно загружает файл в файловое хранилище.
2. Полученную ссылку передаёт в data.image_url.
3. Сервис ачивок сохраняет ссылку через клиент Registry.

В этом файле проверяются реальные методы AchievementService.
Контекст авторизации и клиент Registry подменяются тестовыми
объектами. HTTP-запросы к внешним сервисам не выполняются.

Проверки не заменяют интеграционный тест с реальным Registry
и не подтверждают доступность изображения по ссылке.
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
    """Проверки создания и обновления ачивки с готовым URL.

    IsolatedAsyncioTestCase запускает каждый асинхронный тест
    в отдельном цикле событий.

    Для каждого теста создаётся собственный экземпляр сервиса
    с отдельными AsyncMock-методами клиента Registry.
    Общий экземпляр сервиса приложения не изменяется.
    """

    def setUp(self) -> None:
        """Подготовить независимые данные и зависимости теста.

        Метод вызывается unittest перед каждым тестом.
        Подмена _token_context относится только к созданному
        экземпляру сервиса и снимается через addCleanup.
        """
        self.project_id = uuid4()
        self.account_id = uuid4()
        self.achievement_id = uuid4()

        # Адреса используются только как строковые данные.
        # Никаких запросов по этим ссылкам тесты не отправляют.
        self.old_image_url = (
            "https://storage.example.invalid/old-achievement.png"
        )
        self.new_image_url = (
            "https://storage.example.invalid/new-achievement.png"
        )

        # Минимальный HTTP-контекст без токена:
        # получение контекста авторизации подменяется ниже.
        self.request = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/achievements",
                "headers": [],
            }
        )

        # SimpleNamespace не создаёт дополнительные методы клиента
        # автоматически. Доступны только явно перечисленные операции.
        self.registry = SimpleNamespace(
            create=AsyncMock(),
            get=AsyncMock(),
            patch=AsyncMock(),
        )

        self.service = AchievementService(
            registry_client=self.registry,
        )

        # patch.object используется как управляемая подмена,
        # а не как декоратор. Реальную реализацию auth не меняем.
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
        """Создать запись Registry для сценариев обновления.

        Аргументы:
            project_id:
                Проект записи. По умолчанию используется текущий
                тестовый проект; другой UUID проверяет отказ доступа.
            hidden:
                Если True, запись получает технический статус
                inactive и недоступна обычному обновлению.

        Возвращает:
            Ачивку со старой ссылкой и дополнительными полями data.
            Эти поля позволяют проверить сохранение данных при PATCH.
        """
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
        """Создание передаёт ссылку и остальные поля в Registry.

        Проверяем аргумент реального вызова клиента, а не только
        заранее настроенное возвращаемое значение AsyncMock.
        Идентификаторы проекта и аккаунта берутся из контекста.
        """
        payload = AchievementCreateRequest(
            object_code="first-task-completed",
            name="Первый шаг",
            data={
                "description": "За выполнение первого задания",
                "image_url": self.new_image_url,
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
        self.assertIsInstance(registry_payload, AchievementCreate)
        self.assertEqual(
            registry_payload.project_id,
            self.project_id,
        )
        self.assertEqual(
            registry_payload.account_id,
            self.account_id,
        )
        self.assertEqual(registry_payload.name, payload.name)
        self.assertEqual(
            registry_payload.object_code,
            payload.object_code,
        )
        self.assertEqual(registry_payload.data, payload.data)
        self.assertEqual(
            registry_payload.data["image_url"],
            self.new_image_url,
        )

        # Сервис не должен самостоятельно добавлять идентификатор
        # файла при сохранении переданной ссылки.
        self.assertNotIn(
            "image_file_id",
            registry_payload.data,
        )

        self.assertIs(result, created)
        self.registry.get.assert_not_awaited()
        self.registry.patch.assert_not_awaited()

    async def test_patch_replaces_url_and_preserves_other_data(self):
        """PATCH заменяет ссылку без потери остальных полей data.

        Проверяем тело, переданное клиенту Registry, и отсутствие
        изменений в исходной записи и входном payload.
        """
        current = self.make_achievement()
        original_data = dict(current.data)

        payload = AchievementPatch(
            data={
                "image_url": self.new_image_url,
            }
        )

        expected_data = {
            **original_data,
            "image_url": self.new_image_url,
        }

        updated = current.model_copy(
            update={"data": expected_data}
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
        self.assertIsInstance(registry_payload, AchievementPatch)

        # Сравниваем всё переданное обновление, а не только URL.
        self.assertEqual(
            registry_payload.model_dump(exclude_none=True),
            {"data": expected_data},
        )
        self.assertNotIn(
            "image_file_id",
            registry_payload.data,
        )

        # Объединение должно создавать новый словарь,
        # не изменяя прочитанную запись и данные клиента.
        self.assertEqual(current.data, original_data)
        self.assertEqual(
            payload.data,
            {"image_url": self.new_image_url},
        )

        self.assertIs(result, updated)
        self.registry.create.assert_not_awaited()

    async def test_create_without_image_is_supported(self):
        """Создание без image_url не требует файловых данных.

        Изображение не становится обязательным из-за перехода
        от загрузки файлов к передаче готовой ссылки.
        """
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

        self.assertIsInstance(registry_payload, AchievementCreate)
        self.assertEqual(registry_payload.data, payload.data)
        self.assertNotIn("image_url", registry_payload.data)
        self.assertNotIn("image_file_id", registry_payload.data)

        self.assertIs(result, created)
        self.registry.get.assert_not_awaited()
        self.registry.patch.assert_not_awaited()

    async def test_patch_rejects_achievement_from_another_project(self):
        """Чужая ачивка отклоняется до обновления Registry."""
        self.registry.get.return_value = self.make_achievement(
            project_id=uuid4(),
        )

        payload = AchievementPatch(
            data={"image_url": self.new_image_url}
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
        """Скрытая ачивка отклоняется до обновления Registry.

        Используется технический статус meta.status = inactive,
        а не бизнес-статус внутри data.
        """
        self.registry.get.return_value = self.make_achievement(
            hidden=True,
        )

        payload = AchievementPatch(
            data={"image_url": self.new_image_url}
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
        """Публичный метод отдельного прикрепления удалён.

        Проверяем класс и экземпляр, чтобы случайное возвращение
        старого метода было обнаружено регрессионным тестом.
        """
        self.assertFalse(
            hasattr(AchievementService, "attach_image")
        )
        self.assertFalse(
            hasattr(self.service, "attach_image")
        )


if __name__ == "__main__":
    # Стандартная точка входа unittest; pytest не требуется.
    unittest.main()
