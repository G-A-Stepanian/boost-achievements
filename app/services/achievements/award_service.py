"""
Бизнес-логика выдачи ачивок, просмотра истории и удаления выдачи.

Данные ачивок и факты выдачи хранятся в Registry.
Принадлежность получателя организации проверяется через Corporation.
Собственная база данных в этом сервисе не используется.
"""

from uuid import UUID

from fastapi import Request

from app.config import settings
from app.exceptions.main_exceptions import (
    FailedValidationException,
    ForbiddenException,
    NotFoundException,
)
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
)
from app.libs.auth.schema import AccessLevel
from app.libs.auth.token import token_info
from app.schemas.achievement_award import (
    AchievementAwardCreate,
    AchievementAwardList,
    to_achievement_award,
)
from app.services.corporation.client import (
    CorporationClient,
    corporation_client,
)
from app.services.registry.achievement_client import (
    achievement_registry_client,
)
from app.services.registry.award_client import award_registry_client


class AchievementAwardService:
    """Выполняет проверки перед операциями с выдачами ачивок."""

    def __init__(self, corporation: CorporationClient | None = None):
        """
        Принимает клиент Corporation.

        Передача клиента извне позволяет тестировать бизнес-логику
        без реальных запросов к сервису организаций и сотрудников.
        """
        self.corporation = corporation or corporation_client

    @staticmethod
    def _access_configured(request: Request, permission: str) -> bool:
        """
        Проверяет, разрешает ли конфигурация выполнение операции.

        AUTHORIZED требует авторизации в декораторе маршрута.
        GRANTED дополнительно требует пользовательского права.

        Оба уровня допускаются независимо от debug_mode и окружения.
        OPEN, отсутствие правила и отключённая авторизация
        для операций с выдачами не допускаются.
        """
        if not settings.AUTH_ENABLED:
            return False

        config = getattr(request.app.state, "auth_config", None)
        if config is None:
            return False

        level = config.permissions.get(permission)

        return level in {
            AccessLevel.AUTHORIZED,
            AccessLevel.GRANTED,
        }

    @staticmethod
    def authorization_context(
        request: Request,
        permission: str = "issue_achievement_award",
    ):
        """
        Получает проверенный контекст пользователя и организацию.

        Значение permission по умолчанию сохраняет совместимость
        с существующими вызовами authorization_context(request).

        Идентификатор пользователя и организация берутся из JWT,
        а не из тела запроса. Допускается ровно одна организация.
        """
        if not AchievementAwardService._access_configured(
            request,
            permission,
        ):
            raise ForbiddenException(
                code="AWARD_PERMISSION_ERROR",
                message="Операция с выдачей ачивок не настроена",
            )

        context = token_info(request)

        if context.user_id is None:
            raise ForbiddenException(
                code="AWARD_PERMISSION_ERROR",
                message="Не найден идентификатор администратора",
            )

        organizations = context.organizations or []
        if len(organizations) != 1:
            raise ForbiddenException(
                code="AWARD_PERMISSION_ERROR",
                message="Не удалось определить организацию для выдачи",
            )

        try:
            organization_id = UUID(str(organizations[0]))
        except (ValueError, TypeError, AttributeError):
            raise ForbiddenException(
                code="AWARD_PERMISSION_ERROR",
                message="Некорректная организация в JWT",
            ) from None

        return context, organization_id

    async def list(
        self,
        request: Request,
        *,
        achievement_id: UUID | None = None,
        employee_id: UUID | None = None,
    ) -> AchievementAwardList:
        """
        Возвращает историю выдач проекта.

        Необязательный achievement_id ограничивает исходную
        выборку одной ачивкой.

        employee_id ограничивает полученные записи профилем
        получателя. Фильтр применяется до сортировки
        и вычисления count.

        Сортировка выполняется по времени выдачи:
        сначала новые записи.

        Полнота исходной выборки определяется существующим
        Registry-клиентом. Обход страниц Registry здесь
        не добавляется.
        """
        if not self._access_configured(request, "view_achievement_awards"):
            raise ForbiddenException(
                code="AWARD_PERMISSION_ERROR",
                message="Просмотр истории выдач не настроен",
            )

        context = token_info(request)
        if context.user_id is None:
            raise ForbiddenException(
                code="AWARD_PERMISSION_ERROR",
                message="Не найден идентификатор пользователя",
            )

        results = await award_registry_client.list(
            request,
            project_id=context.project_id,
            achievement_id=achievement_id,
        )

        try:
            awards = [to_achievement_award(result) for result in results]
        except (ValueError, TypeError, KeyError):
            raise IncorrectFormatInRegistryException() from None

        if employee_id is not None:
            awards = [
                award
                for award in awards
                if str(award.employee_id) == str(employee_id)
            ]

        awards.sort(key=lambda item: item.granted_at, reverse=True)

        return AchievementAwardList(
            count=len(awards),
            results=awards,
        )

    async def create(
        self,
        request: Request,
        payload: AchievementAwardCreate,
    ):
        """
        Проверяет контекст, ачивку и получателя, затем создаёт выдачу.

        Registry вызывается для создания записи только после
        успешного завершения всех проверок.
        """
        context, organization_id = self.authorization_context(request)

        achievement = await achievement_registry_client.get(
            request,
            payload.achievement_id,
        )

        if achievement.project_id != context.project_id:
            raise NotFoundException(
                code="ACHIEVEMENT_NOT_FOUND",
                message="Ачивка не найдена в проекте",
            )

        if (achievement.data or {}).get("status") != "active" or (
            achievement.meta and achievement.meta.status != "active"
        ):
            raise FailedValidationException(
                code="ACHIEVEMENT_NOT_ACTIVE",
                message="Выдавать можно только активные ачивки",
            )

        # В существующем входном контракте employee_id содержит
        # идентификатор профиля, а не link_id записи Corporation.
        await self.validate_recipient(
            request,
            profile_id=payload.employee_id,
            organization_id=organization_id,
        )

        result = await award_registry_client.create(
            request,
            project_id=context.project_id,
            achievement_id=payload.achievement_id,
            employee_id=payload.employee_id,
            granted_by=context.user_id,
            reason=payload.reason,
        )

        return to_achievement_award(result)

    async def validate_recipient(
        self,
        request: Request,
        *,
        profile_id: UUID,
        organization_id: UUID,
    ) -> None:
        """
        Проверяет наличие получателя среди сотрудников организации.

        Corporation фильтрует сотрудников по organization_id.
        Дополнительно проверяются явно возвращённые идентификаторы.

        Если organization_id в записи отсутствует, сохраняется
        существующая совместимость с фильтром запроса Corporation.
        """
        employees = await self.corporation.get_employees_by_organization(
            request,
            organization_id,
        )

        for employee in employees:
            top_level_profile_id = employee.profile_id
            nested_profile_id = (
                employee.profile_data.profile_id
                if employee.profile_data is not None
                else None
            )

            # Противоречивая запись не подтверждает получателя.
            if (
                top_level_profile_id is not None
                and nested_profile_id is not None
                and top_level_profile_id != nested_profile_id
            ):
                continue

            employee_profile_id = (
                top_level_profile_id
                if top_level_profile_id is not None
                else nested_profile_id
            )

            if employee_profile_id != profile_id:
                continue

            # Явно указанная чужая организация недопустима.
            if (
                employee.organization_id is not None
                and employee.organization_id != organization_id
            ):
                continue

            return

        raise NotFoundException(
            code="EMPLOYEE_NOT_FOUND",
            message="Сотрудник не найден в указанной организации",
        )

    async def delete(
        self,
        request: Request,
        *,
        award_id: UUID,
    ) -> None:
        """
        Физически удаляет факт выдачи из Registry.

        Перед удалением проверяются контекст пользователя,
        принадлежность записи проекту и тип объекта.
        """
        context, _organization_id = self.authorization_context(
            request,
            "delete_achievement_award",
        )

        if context.project_id is None:
            raise ForbiddenException(
                code="AWARD_PERMISSION_ERROR",
                message="Не найден идентификатор проекта",
            )

        award = await award_registry_client.get_by_id(
            request,
            award_id=award_id,
        )

        if award is None:
            raise NotFoundException(
                code="ACHIEVEMENT_AWARD_NOT_FOUND",
                message="Факт выдачи ачивки не найден",
            )

        if award.project_id != context.project_id:
            raise ForbiddenException(
                code="AWARD_PERMISSION_ERROR",
                message="Нельзя удалить выдачу другого проекта",
            )

        if award.object_type != "boost_achievement_award":
            raise IncorrectFormatInRegistryException()

        await award_registry_client.delete(
            request,
            award_id=award_id,
        )


achievement_award_service = AchievementAwardService()
