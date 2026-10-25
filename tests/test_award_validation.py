"""
Проверки получателя и контекста выдавшего без внешних запросов.

Тесты не используют реальный JWT и не записывают данные в Registry.
Corporation и необходимые внешние зависимости подменяются mock-объектами.
"""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.exceptions.main_exceptions import (
    ForbiddenException,
    NotFoundException,
)
from app.libs.auth.schema import AccessLevel, AuthConfig, DebugMode
from app.schemas.corporation import Employee, ProfileData
from app.services.achievements.award_service import AchievementAwardService


class AwardValidationTests(unittest.TestCase):
    """Проверяет получателя, организацию и контекст выдачи."""

    def setUp(self):
        """Создаёт изолированный сервис и новые идентификаторы для теста."""
        self.corporation = AsyncMock()
        self.service = AchievementAwardService(
            corporation=self.corporation
        )
        self.profile_id = uuid4()
        self.organization_id = uuid4()

    @staticmethod
    def auth_request(granted=True):
        """
        Создаёт минимальный запрос с конфигурацией доступа.

        Это не проверенный JWT и не полный HTTP-запрос.
        Объект нужен для отдельных тестов authorization_context().
        """
        permissions = (
            {"issue_achievement_award": AccessLevel.GRANTED}
            if granted
            else {}
        )

        return SimpleNamespace(
            app=SimpleNamespace(
                state=SimpleNamespace(
                    auth_config=AuthConfig(
                        debug_mode=DebugMode.DEV,
                        permissions=permissions,
                    )
                )
            )
        )

    def validate(self):
        """Запускает проверку получателя с подменённым Corporation."""
        return asyncio.run(
            self.service.validate_recipient(
                object(),
                profile_id=self.profile_id,
                organization_id=self.organization_id,
            )
        )

    def test_recipient_is_in_organization(self):
        """
        Сохраняет совместимость с ответом без organization_id.

        Профиль находится во вложенном profile_data, а принадлежность
        организации определяется фильтром запроса Corporation.
        """
        self.corporation.get_employees_by_organization.return_value = [
            Employee(
                profile_data=ProfileData(
                    profile_id=self.profile_id
                )
            ),
        ]

        self.validate()

        self.corporation.get_employees_by_organization.assert_awaited_once()

    def test_recipient_not_found(self):
        """Чужой профиль не подтверждает запрошенного получателя."""
        self.corporation.get_employees_by_organization.return_value = [
            Employee(
                profile_data=ProfileData(
                    profile_id=uuid4()
                )
            ),
        ]

        with self.assertRaises(NotFoundException):
            self.validate()

    def test_recipient_with_top_level_profile_id(self):
        """Профиль может быть указан только на верхнем уровне записи."""
        self.corporation.get_employees_by_organization.return_value = [
            Employee(profile_id=self.profile_id),
        ]

        self.validate()

    def test_issuing_requires_authentication(self):
        """При отключённой авторизации выдача остаётся запрещённой."""
        with patch(
            "app.services.achievements.award_service.settings.AUTH_ENABLED",
            False,
        ):
            with self.assertRaises(ForbiddenException):
                self.service.authorization_context(
                    self.auth_request()
                )

    def test_missing_permission_configuration_is_rejected(self):
        """Отсутствие правила выдачи в конфигурации запрещает операцию."""
        with patch(
            "app.services.achievements.award_service.settings.AUTH_ENABLED",
            True,
        ):
            with self.assertRaises(ForbiddenException):
                self.service.authorization_context(
                    self.auth_request(granted=False)
                )

    def test_missing_right_is_rejected(self):
        """
        Сохраняет существующую проверку отсутствующего правила.

        Несмотря на историческое имя теста, здесь проверяется
        конфигурация операции, а не пользовательские права JWT.
        Проверки прав декоратора находятся в test_award_security.py.
        """
        with patch(
            "app.services.achievements.award_service.settings.AUTH_ENABLED",
            True,
        ):
            with self.assertRaises(ForbiddenException):
                self.service.authorization_context(
                    self.auth_request(granted=False)
                )

    def test_missing_administrator_id_is_rejected(self):
        """Выдача запрещена, если контекст не содержит user_id."""
        with (
            patch(
                "app.services.achievements.award_service.settings.AUTH_ENABLED",
                True,
            ),
            patch(
                "app.services.achievements.award_service.token_info"
            ) as get_token,
        ):
            get_token.return_value.user_id = None

            with self.assertRaises(ForbiddenException):
                self.service.authorization_context(
                    self.auth_request()
                )

    def test_ambiguous_organization_is_rejected(self):
        """Существующее правило запрещает контекст с двумя организациями."""
        with (
            patch(
                "app.services.achievements.award_service.settings.AUTH_ENABLED",
                True,
            ),
            patch(
                "app.services.achievements.award_service.token_info"
            ) as get_token,
        ):
            get_token.return_value.user_id = uuid4()

            # Значение сохранено из существующего теста.
            # Этот метод сервиса не проверяет пользовательское разрешение:
            # такую проверку отдельно выполняет декоратор маршрута.
            get_token.return_value.permissions = {"award.issue"}
            get_token.return_value.organizations = [
                str(uuid4()),
                str(uuid4()),
            ]

            with self.assertRaises(ForbiddenException):
                self.service.authorization_context(
                    self.auth_request()
                )

    def test_authorization_context_returns_verified_ids(self):
        """Сервис возвращает личность и единственную организацию контекста."""
        administrator_id = uuid4()

        with (
            patch(
                "app.services.achievements.award_service.settings.AUTH_ENABLED",
                True,
            ),
            patch(
                "app.services.achievements.award_service.token_info"
            ) as get_token,
        ):
            get_token.return_value.user_id = administrator_id

            # Контекст подменён только для проверки бизнес-метода.
            # Настоящая проверка JWT в этом тесте не выполняется.
            get_token.return_value.permissions = {"award.issue"}
            get_token.return_value.organizations = [
                str(self.organization_id)
            ]

            context, organization_id = (
                self.service.authorization_context(
                    self.auth_request()
                )
            )

            self.assertEqual(
                context.user_id,
                administrator_id,
            )
            self.assertEqual(
                organization_id,
                self.organization_id,
            )

    def test_recipient_with_matching_organization_is_accepted(self):
        """Нужный профиль в явно указанной текущей организации разрешён."""
        self.corporation.get_employees_by_organization.return_value = [
            Employee(
                organization_id=self.organization_id,
                profile_id=self.profile_id,
                profile_data=ProfileData(
                    profile_id=self.profile_id
                ),
            ),
        ]

        # Оба идентификатора профиля согласованы, организация совпадает.
        self.validate()

        # Дополнительно проверяем организацию исходящего запроса.
        call = self.corporation.get_employees_by_organization
        call.assert_awaited_once()

        self.assertEqual(
            call.await_args.args[1],
            self.organization_id,
        )

    def test_recipient_from_other_organization_is_rejected(self):
        """Совпадения профиля недостаточно при явно чужой организации."""
        self.corporation.get_employees_by_organization.return_value = [
            Employee(
                organization_id=uuid4(),
                profile_id=self.profile_id,
            ),
        ]

        with self.assertRaises(NotFoundException):
            self.validate()

    def test_conflicting_profile_identifiers_are_rejected(self):
        """Проверяет оба варианта противоречия идентификаторов профиля."""
        profile_pairs = (
            (self.profile_id, uuid4()),
            (uuid4(), self.profile_id),
        )

        for top_level_id, nested_id in profile_pairs:
            with self.subTest(
                top_level_id=top_level_id,
                nested_id=nested_id,
            ):
                self.corporation.get_employees_by_organization.return_value = [
                    Employee(
                        organization_id=self.organization_id,
                        profile_id=top_level_id,
                        profile_data=ProfileData(
                            profile_id=nested_id
                        ),
                    ),
                ]

                # Совпадение одного поля не делает противоречивую
                # запись надёжным подтверждением получателя.
                with self.assertRaises(NotFoundException):
                    self.validate()

    def test_valid_record_after_invalid_record_is_accepted(self):
        """После неподходящей записи можно найти корректную запись."""
        self.corporation.get_employees_by_organization.return_value = [
            Employee(
                organization_id=uuid4(),
                profile_id=self.profile_id,
            ),
            Employee(
                organization_id=self.organization_id,
                profile_id=self.profile_id,
            ),
        ]

        # Первая запись относится к чужой организации.
        # Вторая подтверждает получателя, поэтому отказа быть не должно.
        self.validate()

    def test_wrong_organization_prevents_registry_creation(self):
        """Чужая организация блокирует создание факта выдачи в Registry."""
        achievement_id = uuid4()
        project_id = uuid4()
        administrator_id = uuid4()

        # Минимальные объекты позволяют проверить порядок бизнес-операций.
        # Валидацию схемы HTTP-запроса этот тест не заменяет.
        payload = SimpleNamespace(
            achievement_id=achievement_id,
            employee_id=self.profile_id,
            reason="Проверка запрета выдачи чужому сотруднику",
        )
        context = SimpleNamespace(
            project_id=project_id,
            user_id=administrator_id,
        )
        achievement = SimpleNamespace(
            project_id=project_id,
            data={"status": "active"},
            meta=SimpleNamespace(status="active"),
        )

        # Контекст и ачивка корректны. Отказ должен возникнуть именно
        # из-за явно чужой организации у совпавшего профиля.
        self.corporation.get_employees_by_organization.return_value = [
            Employee(
                organization_id=uuid4(),
                profile_id=self.profile_id,
            ),
        ]

        async def check():
            """Проверяет отказ до вызова клиента создания выдачи."""
            with (
                patch.object(
                    self.service,
                    "authorization_context",
                    return_value=(
                        context,
                        self.organization_id,
                    ),
                ),
                patch(
                    "app.services.achievements.award_service."
                    "achievement_registry_client.get",
                    new_callable=AsyncMock,
                    return_value=achievement,
                ) as get_achievement,
                patch(
                    "app.services.achievements.award_service."
                    "award_registry_client.create",
                    new_callable=AsyncMock,
                ) as create_award,
            ):
                # Реальная проверка получателя остаётся включённой.
                # Подменены только контекст и обращения к Registry.
                with self.assertRaises(NotFoundException):
                    await self.service.create(
                        object(),
                        payload,
                    )

                get_achievement.assert_awaited_once()

                # Даже вызова метода создания выдачи быть не должно.
                create_award.assert_not_called()

        asyncio.run(check())


if __name__ == "__main__":
    unittest.main()
