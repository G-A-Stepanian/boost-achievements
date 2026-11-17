"""Бизнес-логика выдачи ачивок и чтения истории.

Отмена выдачи не поддерживается.

Выдача разрешена только для бизнес-статуса active
при допустимом техническом состоянии записи Registry.

Изменение статуса шаблона не удаляет существующие выдачи.

Существующий list сохраняет прежнюю обработку истории.
Новый list_page используется только для явной пагинации.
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
from app.libs.auth import validate_permissions
from app.libs.auth.schema import AccessLevel
from app.libs.auth.token import token_info
from app.schemas.achievement import AchievementStatus
from app.schemas.achievement_award import (
    AchievementAwardCreate,
    AchievementAwardList,
    AchievementAwardPage,
    AwardPagination,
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
    """Проверять контекст, шаблон и получателя перед выдачей."""

    def __init__(self, corporation: CorporationClient | None = None):
        """Принять клиент организаций либо общий экземпляр."""

        self.corporation = corporation or corporation_client

    @staticmethod
    def _access_configured(request: Request, permission: str) -> bool:
        """Проверить допустимый режим доступа к операции.

        Существующая политика AUTHORIZED/GRANTED сохраняется.
        Отключённая авторизация, OPEN и отсутствие правила
        не разрешают операции прикладного сервиса выдач.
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
        """Получить пользователя и единственную организацию из JWT.

        Сигнатура сохраняется для существующих вызовов и тестов.
        Пользователь и организация не принимаются из тела запроса.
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
        """Вернуть историю выдач с существующими фильтрами.

        Статус шаблона не используется для удаления элементов истории.
        Обход страниц Registry в этом этапе не добавляется.
        """

        if not self._access_configured(
            request,
            "view_achievement_awards",
        ):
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
            awards = [
                to_achievement_award(result)
                for result in results
            ]
        except (ValueError, TypeError, KeyError):
            raise IncorrectFormatInRegistryException() from None

        if employee_id is not None:
            awards = [
                award
                for award in awards
                if str(award.employee_id) == str(employee_id)
            ]

        awards.sort(
            key=lambda item: item.granted_at,
            reverse=True,
        )

        return AchievementAwardList(
            count=len(awards),
            results=awards,
        )

    async def list_page(
        self,
        request: Request,
        *,
        limit: int,
        offset: int = 0,
        achievement_id: UUID | None = None,
        employee_id: UUID | None = None,
    ) -> AchievementAwardPage:
        """Получить явно запрошенную страницу истории.

        Проверки доступа совпадают с существующим list.
        Проект берётся из проверенного пользовательского контекста.

        Фильтрация и сортировка выполняются в Registry до пагинации.
        Здесь не отбрасываем записи и не меняем их порядок:
        это нарушило бы соответствие страницы общему количеству.
        """

        if not self._access_configured(
            request,
            "view_achievement_awards",
        ):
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

        pagination = AwardPagination(
            limit=limit,
            offset=offset,
        )

        page = await award_registry_client.list_page(
            request,
            project_id=context.project_id,
            limit=pagination.limit,
            offset=pagination.offset,
            achievement_id=achievement_id,
            employee_id=employee_id,
        )

        try:
            awards = [
                to_achievement_award(result)
                for result in page.results
            ]
        except (ValueError, TypeError, KeyError):
            raise IncorrectFormatInRegistryException() from None

        return AchievementAwardPage(
            count=len(awards),
            total=page.count,
            results=awards,
        )

    async def create(
        self,
        request: Request,
        payload: AchievementAwardCreate,
    ):
        """Проверить доступность шаблона и создать факт выдачи.

        Отсутствующий, неизвестный, архивный или черновой
        бизнес-статус не считается активным.

        Для старых записей отсутствие meta сохраняет прежнее
        поведение. Если непустые метаданные присутствуют,
        их технический статус должен быть active.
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

        meta = achievement.meta

        # Метаданные могут поступить как модель или как словарь.
        if isinstance(meta, dict):
            technical_status = meta.get("status")
        else:
            technical_status = getattr(meta, "status", None)

        business_status = (achievement.data or {}).get("status")

        if (
            business_status != AchievementStatus.ACTIVE.value
            or (
                meta
                and technical_status != "active"
            )
        ):
            raise FailedValidationException(
                code="ACHIEVEMENT_NOT_ACTIVE",
                message="Выдавать можно только активные ачивки",
            )

        # employee_id в контракте Boost — ID профиля,
        # а не ID записи связи сотрудника в Corporation.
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
        """Подтвердить принадлежность профиля организации.

        Противоречивые ID профиля и явно чужая организация
        не подтверждают допустимость получателя.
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


# Общий экземпляр сохраняет интерфейс действующих роутеров.
achievement_award_service = AchievementAwardService()


@validate_permissions("view_achievement_awards")
async def get_catalog_award_counts(
    request: Request,
    achievement_ids: list[UUID],
) -> dict[UUID, int]:
    # Проверяем право на просмотр истории выдач.
    if not achievement_award_service._access_configured(
        request, "view_achievement_awards",
    ):
        raise ForbiddenException()
    context = token_info(request)
    if context.user_id is None:
        raise ForbiddenException()
    return await award_registry_client.get_award_counts(
        request,
        project_id=context.project_id,
        achievement_ids=achievement_ids,
    )
