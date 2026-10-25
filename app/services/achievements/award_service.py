"""
Бизнес-логика выдачи ачивок и получения истории выдач.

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
from app.libs.auth.schema import AccessLevel, DebugMode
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
    """Выполняет проверки перед выдачей ачивки и чтением истории."""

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

        Эта функция проверяет настройки операции, а не пользовательские
        разрешения JWT. Проверка пользовательских разрешений выполняется
        декоратором маршрута при включённой авторизации.

        При отключённой авторизации выдача и история остаются запрещены:
        сервис не должен подставлять фиктивную личность выдавшего.
        """
        if not settings.AUTH_ENABLED:
            return False

        config = getattr(request.app.state, "auth_config", None)
        if config is None:
            return False

        level = config.permissions.get(permission)

        # Для рабочего режима операция должна требовать конкретного права.
        if level == AccessLevel.GRANTED:
            return True

        # Сохраняем существующее исключение для разработки:
        # AUTHORIZED допустим только при DEV-конфигурации и local/dev.
        return (
            level == AccessLevel.AUTHORIZED
            and config.debug_mode == DebugMode.DEV
            and settings.ENVIRONMENT.lower() in {"local", "dev"}
        )

    @staticmethod
    def authorization_context(request: Request):
        """
        Получает проверенный контекст выдавшего и организацию.

        Идентификатор выдавшего и организация не принимаются из тела запроса.
        Они определяются по проверенному JWT.

        Текущее правило допускает ровно одну организацию в контексте.
        Поведение для нескольких организаций на этом шаге не меняем.
        """
        if not AchievementAwardService._access_configured(
            request,
            "issue_achievement_award",
        ):
            raise ForbiddenException(
                code="AWARD_PERMISSION_ERROR",
                message="Выдача ачивок не настроена",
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
    ) -> AchievementAwardList:
        """
        Возвращает полученную из Registry историю выдач проекта.

        Необязательный achievement_id ограничивает историю одной ачивкой.
        Пагинацию и область доступа на этом шаге не изменяем.
        """
        if not self._access_configured(request, "view_achievement_awards"):
            raise ForbiddenException(
                code="AWARD_PERMISSION_ERROR",
                message="Просмотр истории выдач не настроен",
            )

        # Проект и личность пользователя определяются по проверенному JWT,
        # а не по произвольным параметрам запроса.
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

        # Ошибки преобразования внешних записей представляем как ошибку
        # формата данных Registry, а не как успешную пустую историю.
        try:
            awards = [to_achievement_award(result) for result in results]
        except (ValueError, TypeError, KeyError):
            raise IncorrectFormatInRegistryException() from None

        # Сортируем только записи, полученные текущим вызовом клиента.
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

        Порядок важен: запись в Registry создаётся только после
        успешного завершения всех предшествующих проверок.
        """
        context, organization_id = self.authorization_context(request)

        achievement = await achievement_registry_client.get(
            request,
            payload.achievement_id,
        )

        # Ачивка другого проекта не должна быть доступна для выдачи.
        if achievement.project_id != context.project_id:
            raise NotFoundException(
                code="ACHIEVEMENT_NOT_FOUND",
                message="Ачивка не найдена в проекте",
            )

        # Сохраняем существующее правило активности: data.status должен
        # быть active, а при наличии meta его статус также должен быть active.
        if (achievement.data or {}).get("status") != "active" or (
            achievement.meta and achievement.meta.status != "active"
        ):
            raise FailedValidationException(
                code="ACHIEVEMENT_NOT_ACTIVE",
                message="Выдавать можно только активные ачивки",
            )

        # Во входном контракте поле называется employee_id.
        # По текущей реализации оно содержит идентификатор профиля,
        # а не link_id записи сотрудника в Corporation.
        await self.validate_recipient(
            request,
            profile_id=payload.employee_id,
            organization_id=organization_id,
        )

        # Личность выдавшего берём из проверенного контекста.
        # Факт выдачи сохраняется только во внешнем Registry.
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
        Дополнительно проверяем явно возвращённые идентификаторы,
        чтобы не подтвердить получателя по противоречивой записи.

        Если организация в записи отсутствует, сохраняем совместимость:
        полагаемся на фильтр запроса Corporation.
        """
        employees = await self.corporation.get_employees_by_organization(
            request,
            organization_id,
        )

        for employee in employees:
            # Идентификатор профиля может присутствовать на верхнем уровне,
            # внутри profile_data либо одновременно в обоих местах.
            top_level_profile_id = employee.profile_id
            nested_profile_id = (
                employee.profile_data.profile_id
                if employee.profile_data is not None
                else None
            )

            # Если оба идентификатора заполнены, они должны совпадать.
            # Нельзя выбирать подходящее значение из противоречивой записи.
            if (
                top_level_profile_id is not None
                and nested_profile_id is not None
                and top_level_profile_id != nested_profile_id
            ):
                continue

            # Используем явно заполненный идентификатор.
            # Отсутствие обоих значений не подтверждает получателя.
            employee_profile_id = (
                top_level_profile_id
                if top_level_profile_id is not None
                else nested_profile_id
            )
            if employee_profile_id != profile_id:
                continue

            # Явно указанная организация должна совпадать с запрошенной.
            # Если организация отсутствует, используем прежнее правило:
            # доверяем фильтрации списка на стороне Corporation.
            if (
                employee.organization_id is not None
                and employee.organization_id != organization_id
            ):
                continue

            # Найдена непротиворечивая запись нужного профиля,
            # которая не относится к явно указанной чужой организации.
            return

        # Код позволяет роуту отличить отсутствие сотрудника
        # от отсутствия ачивки.
        raise NotFoundException(
            code="EMPLOYEE_NOT_FOUND",
            message="Сотрудник не найден в указанной организации",
        )


# Общий экземпляр используется маршрутом API.
# В тестах можно создавать отдельный сервис с подменённым клиентом.
achievement_award_service = AchievementAwardService()
