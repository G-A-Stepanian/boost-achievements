"""Бизнес-логика каталога ачивок.

Сервис работает через Registry и не содержит собственного
хранилища данных.

Бизнес-статусы находятся в data.status.
Логическое удаление выполняется через meta.status=inactive.

Смена бизнес-статуса не изменяет ранее созданные факты выдачи.
"""

from uuid import UUID

from fastapi import Request

from app.config import settings
from app.exceptions.main_exceptions import NotFoundException
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
)
from app.libs.auth.token import token_info
from app.schemas.achievement import (
    Achievement,
    AchievementCreate,
    AchievementCreateRequest,
    AchievementList,
    AchievementPatch,
    AchievementStatus,
)
from app.schemas.base.token_schemas import TokenInfo
from app.services.registry.achievement_client import (
    AchievementRegistryClient,
    achievement_registry_client,
)


class AchievementService:
    """Выполнять операции каталога с проверкой контекста проекта."""

    def __init__(
        self,
        registry_client: AchievementRegistryClient | None = None,
    ):
        """Принять внешний клиент либо использовать общий экземпляр.

        Передача клиента позволяет изолировать Registry в тестах
        без подмены самой бизнес-логики.
        """

        self.registry_client = (
            registry_client or achievement_registry_client
        )

    @staticmethod
    def _token_context(request: Request) -> TokenInfo:
        """Получить проверенный контекст проекта и аккаунта.

        Отключённая авторизация разрешена только локально
        и только с явно настроенным тестовым проектом.
        """

        if settings.AUTH_ENABLED:
            return token_info(request)

        if settings.ENVIRONMENT.lower() != "local":
            raise RuntimeError(
                "Отключать авторизацию разрешено только "
                "в локальном окружении"
            )

        if settings.LOCAL_TEST_PROJECT_ID is None:
            raise RuntimeError(
                "Укажите LOCAL_TEST_PROJECT_ID в локальном .env"
            )

        return TokenInfo(
            project_id=settings.LOCAL_TEST_PROJECT_ID,
            account_id=settings.LOCAL_TEST_ACCOUNT_ID,
        )

    @staticmethod
    def _is_hidden(achievement: Achievement) -> bool:
        """Определить логическое удаление по техническим метаданным.

        Бизнес-статусы draft и archived не означают удаление.
        Поддерживаются метаданные в виде модели и словаря.
        """

        meta = achievement.meta

        if isinstance(meta, dict):
            return meta.get("status") == "inactive"

        return getattr(meta, "status", None) == "inactive"

    @classmethod
    def _require_visible(cls, achievement: Achievement) -> None:
        """Запретить обычную операцию над удалённой записью."""

        if cls._is_hidden(achievement):
            raise NotFoundException(
                code="ACHIEVEMENT_NOT_FOUND",
                message="Ачивка не найдена",
            )

    async def list(
        self,
        request: Request,
        *,
        limit: int | None = None,
        offset: int | None = None,
        search: str | None = None,
        ordering: str | None = None,
        object_code: str | None = None,
        status: AchievementStatus | None = None,
    ) -> AchievementList:
        """Получить каталог в контексте текущего проекта.

        Фильтрацию технически удалённых записей выполняет
        Registry-клиент. Бизнес-статус фильтруется до пагинации.
        """

        context = self._token_context(request)

        return await self.registry_client.list(
            request,
            project_id=context.project_id,
            account_id=context.account_id,
            limit=limit,
            offset=offset,
            search=search,
            ordering=ordering,
            object_code=object_code,
            status=status,
        )

    async def get(
        self,
        request: Request,
        achievement_id: UUID,
    ) -> Achievement:
        """Получить неудалённую ачивку текущего проекта.

        Черновик и архивная ачивка остаются доступными
        для обычного чтения при наличии соответствующего доступа.
        """

        context = self._token_context(request)
        achievement = await self.registry_client.get(
            request,
            achievement_id,
        )

        if achievement.project_id != context.project_id:
            raise NotFoundException(
                code="ACHIEVEMENT_NOT_FOUND",
                message="Ачивка не найдена в проекте",
            )

        self._require_visible(achievement)
        return achievement

    async def create(
        self,
        request: Request,
        payload: AchievementCreateRequest,
    ) -> Achievement:
        """Создать шаблон с явно указанным бизнес-статусом.

        Повторная проверка полезна для внутренних вызовов:
        Pydantic model_copy(update=...) не валидирует обновления.

        На HTTP-границе JSON проверяется до входа в сервис.
        Готовая ссылка в data.image_url передаётся в Registry
        вместе с другими бизнес-атрибутами.

        Сервис не загружает и не скачивает изображение.
        """

        context = self._token_context(request)

        checked_payload = AchievementCreateRequest.model_validate(
            payload.model_dump(),
        )

        registry_payload = AchievementCreate(
            project_id=context.project_id,
            account_id=context.account_id,
            **checked_payload.model_dump(exclude_none=True),
        )

        return await self.registry_client.create(
            request,
            registry_payload,
        )

    async def patch(
        self,
        request: Request,
        achievement_id: UUID,
        payload: AchievementPatch,
    ) -> Achievement:
        """Изменить ачивку без потери непереданных атрибутов.

        Любой переход между active, draft и archived разрешён.
        Отсутствие data.status сохраняет текущее значение.

        Проверяем входное изменение, а не старую запись целиком:
        редактирование описания старой ачивки не должно требовать
        исправления отсутствующего или устаревшего статуса.
        """

        context = self._token_context(request)

        # Не превращаем отсутствующее name в явно переданный null.
        # exclude_unset сохраняет и явный null, чтобы его отклонить.
        checked_payload = AchievementPatch.model_validate(
            payload.model_dump(exclude_unset=True),
        )

        current = await self.registry_client.get(
            request,
            achievement_id,
        )

        if current.project_id != context.project_id:
            raise NotFoundException(
                code="ACHIEVEMENT_NOT_FOUND",
                message="Ачивка не найдена в проекте",
            )

        self._require_visible(current)
        updates = checked_payload.model_dump(exclude_none=True)

        if checked_payload.data is not None:
            updates["data"] = {
                **(current.data or {}),
                **checked_payload.data,
            }

        if checked_payload.meta is not None:
            if hasattr(current.meta, "model_dump"):
                original_meta = current.meta.model_dump(
                    exclude_none=True,
                )
            else:
                original_meta = current.meta or {}

            updates["meta"] = {
                **original_meta,
                **checked_payload.meta,
            }

        # Входные поля уже проверены выше. Объединённые данные
        # не валидируем как новый пользовательский запрос:
        # они могут содержать сохранённый статус старой записи.
        patch_payload = checked_payload.model_copy(
            update=updates,
        )

        return await self.registry_client.patch(
            request,
            achievement_id,
            patch_payload,
        )

    async def delete(
        self,
        request: Request,
        achievement_id: UUID,
    ) -> None:
        """Логически удалить шаблон, не меняя его бизнес-данные.

        Устанавливается только meta.status=inactive.
        Существующие выдачи и файлы не удаляются.
        Повторное удаление не вызывает дополнительный PATCH.
        """

        context = self._token_context(request)
        current = await self.registry_client.get(
            request,
            achievement_id,
        )

        if current.project_id != context.project_id:
            raise NotFoundException(
                code="ACHIEVEMENT_NOT_FOUND",
                message="Ачивка не найдена в проекте",
            )

        if current.id != achievement_id:
            raise IncorrectFormatInRegistryException()

        if self._is_hidden(current):
            return

        if hasattr(current.meta, "model_dump"):
            original_meta = current.meta.model_dump(
                exclude_none=True,
            )
        else:
            original_meta = dict(current.meta or {})

        updated = await self.registry_client.patch(
            request,
            achievement_id,
            AchievementPatch(
                meta={
                    **original_meta,
                    "status": "inactive",
                },
            ),
        )

        # Registry должен подтвердить деактивацию нужной записи
        # именно в текущем проекте.
        if (
            updated.id != achievement_id
            or updated.project_id != context.project_id
            or not self._is_hidden(updated)
        ):
            raise IncorrectFormatInRegistryException()


# Общий экземпляр сохраняет существующий интерфейс роутеров.
achievement_service = AchievementService()
