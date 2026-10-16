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
from app.libs.auth.schema import AccessLevel, DebugMode
from app.libs.auth.token import token_info
from app.schemas.achievement_award import (
    AchievementAwardCreate,
    AchievementAwardList,
    to_achievement_award,
)
from app.services.registry.achievement_client import achievement_registry_client
from app.services.registry.award_client import award_registry_client
from app.services.corporation.client import CorporationClient, corporation_client


class AchievementAwardService:
    @staticmethod
    def _access_configured(request: Request, permission: str) -> bool:
        if not settings.AUTH_ENABLED:
            return False

        config = getattr(request.app.state, "auth_config", None)
        if config is None:
            return False

        level = config.permissions.get(permission)
        if level == AccessLevel.GRANTED:
            return True

        return (
            level == AccessLevel.AUTHORIZED
            and config.debug_mode == DebugMode.DEV
            and settings.ENVIRONMENT.lower() in {"local", "dev"}
        )

    def __init__(self, corporation: CorporationClient | None = None):
        self.corporation = corporation or corporation_client

    @staticmethod
    def authorization_context(request: Request):
        if not AchievementAwardService._access_configured(
            request, "issue_achievement_award"
        ):
            raise ForbiddenException(message="Выдача ачивок не настроена")

        # Данные администратора и организации берём из проверенного JWT.
        context = token_info(request)
        if context.user_id is None:
            raise ForbiddenException(message="Не найден идентификатор администратора")
        organizations = context.organizations or []
        if len(organizations) != 1:
            raise ForbiddenException(message="Не удалось определить организацию для выдачи")
        try:
            organization_id = UUID(str(organizations[0]))
        except (ValueError, TypeError, AttributeError):
            raise ForbiddenException(message="Некорректная организация в JWT") from None

        return context, organization_id

    async def list(
        self, request: Request, *, achievement_id: UUID | None = None
    ) -> AchievementAwardList:
        if not self._access_configured(request, "view_achievement_awards"):
            raise ForbiddenException(message="Просмотр истории выдач не настроен")

        # Проект и пользователь определяются только по проверенному JWT.
        context = token_info(request)
        if context.user_id is None:
            raise ForbiddenException(message="Не найден идентификатор пользователя")

        results = await award_registry_client.list(
            request, project_id=context.project_id, achievement_id=achievement_id
        )
        try:
            awards = [to_achievement_award(result) for result in results]
        except (ValueError, TypeError, KeyError):
            raise IncorrectFormatInRegistryException from None

        awards.sort(key=lambda item: item.granted_at, reverse=True)
        return AchievementAwardList(count=len(awards), results=awards)

    async def create(self, request: Request, payload: AchievementAwardCreate):
        context, organization_id = self.authorization_context(request)
        achievement = await achievement_registry_client.get(request, payload.achievement_id)
        if achievement.project_id != context.project_id:
            raise NotFoundException(message="Ачивка не найдена в проекте")
        if (achievement.data or {}).get("status") != "active" or (
            achievement.meta and achievement.meta.status != "active"
        ):
            raise FailedValidationException(message="Выдавать можно только активные ачивки")
        # Выдаём ачивку только сотруднику текущей организации.
        await self.validate_recipient(
            request, profile_id=payload.employee_id, organization_id=organization_id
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
        self, request: Request, *, profile_id: UUID, organization_id: UUID
    ) -> None:
        employees = await self.corporation.get_employees_by_organization(request, organization_id)
        if not any(
            (employee.profile_data and employee.profile_data.profile_id == profile_id)
            or employee.profile_id == profile_id
            for employee in employees
        ):
            raise NotFoundException(message="Сотрудник не найден в указанной организации")


achievement_award_service = AchievementAwardService()
