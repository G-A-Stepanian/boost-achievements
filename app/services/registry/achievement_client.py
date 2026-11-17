"""Клиент Registry для каталога достижений.

Клиент выполняет HTTP-запросы и проверяет ответы Registry.

Для постраничного запроса обязательны count и results.
Длина страницы не подставляется вместо общего количества.

Одиночные операции сохраняют существующий интерфейс.
"""

from typing import Any
from uuid import UUID

from fastapi import Request
from pydantic import ValidationError

from app.config import settings
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
)
from app.schemas.achievement import (
    Achievement,
    AchievementCreate,
    AchievementList,
    AchievementPatch,
    AchievementStatus,
)
from app.services.base.registry.registry_interaction import (
    interact_with_registry,
)
from app.services.base.utils import Method, Timeout


class AchievementRegistryClient:
    """Выполнять операции каталога через существующий Registry."""

    def __init__(self, base_url: str | None = None):
        """Принять адрес Registry либо использовать настройки."""

        self.base_url = (
            base_url or settings.SERVICE_REGISTRY_URL
        ).rstrip("/")

    @staticmethod
    def _validate_achievement(data: Any) -> Achievement:
        """Проверить предметную схему одной ачивки."""

        try:
            return Achievement.model_validate(data)
        except ValidationError as exc:
            raise IncorrectFormatInRegistryException from exc

    @staticmethod
    def _validate_achievement_list(data: Any) -> AchievementList:
        """Сохранить разбор прежнего непостраничного результата."""

        try:
            if isinstance(data, list):
                return AchievementList(
                    count=len(data),
                    results=[
                        Achievement.model_validate(item)
                        for item in data
                    ],
                )

            return AchievementList.model_validate(data)
        except ValidationError as exc:
            raise IncorrectFormatInRegistryException from exc

    @staticmethod
    def _validate_achievement_page(
        data: Any,
        *,
        limit: int,
        offset: int,
    ) -> AchievementList:
        """Проверить обязательные метаданные и полноту страницы.

        Registry count означает total внешнего API.

        Не принимаются:
        - массив без общего количества;
        - отсутствующие count или results;
        - строковый, дробный, отрицательный или логический count;
        - неполная либо избыточная страница.

        При выходе за конец выборки ожидается пустой results
        с сохранением фактического общего количества.
        """

        try:
            if not isinstance(data, dict):
                raise ValueError("Ожидался конверт страницы Registry")

            total = data["count"]
            rows = data["results"]

            if type(total) is not int or total < 0:
                raise ValueError("Некорректное общее количество")

            if not isinstance(rows, list):
                raise ValueError("Некорректный массив результатов")

            expected_count = min(
                limit,
                max(total - offset, 0),
            )

            if len(rows) != expected_count:
                raise ValueError(
                    "Registry вернул неполную или лишнюю страницу",
                )

            return AchievementList.model_validate(data)
        except (KeyError, TypeError, ValueError) as exc:
            raise IncorrectFormatInRegistryException() from exc

    async def list(
        self,
        request: Request,
        *,
        project_id: UUID,
        account_id: UUID | None = None,
        user_id: UUID | None = None,
        limit: int | None = None,
        offset: int | None = None,
        search: str | None = None,
        ordering: str | None = None,
        object_type: str | None = None,
        object_code: str | None = None,
        status: AchievementStatus | None = None,
    ) -> AchievementList:
        """Получить каталог с фильтрами и внутренней пагинацией.

        Сортировка не переопределяется: передаётся существующее
        значение ordering. Локальная нарезка и сортировка страницы
        после ответа Registry не выполняются.
        """

        params: dict[str, Any] = {
            "project_id": str(project_id),
            "meta_status": "active",
            "account_id": str(account_id) if account_id else None,
            "user_id": str(user_id) if user_id else None,
            "limit": limit,
            "offset": offset,
            "search": search,
            "ordering": ordering,
            "object_type": object_type,
            "object_code": object_code,
            # BUG-012: фильтруем бизнес-статус до пагинации.
            "data": f"status__exact={status.value}" if status is not None else None,
        }
        params = {
            key: value
            for key, value in params.items()
            if value is not None
        }

        data = await interact_with_registry(
            request=request,
            method=Method.GET,
            registry_url=self.base_url,
            registry_name="achievements",
            params=params,
            active_records=False,
            timeout=Timeout.MEDIUM,
        )

        if limit is not None:
            result = self._validate_achievement_page(
                data,
                limit=limit,
                offset=0 if offset is None else offset,
            )
        else:
            result = self._validate_achievement_list(data)

        if status is not None and any(
            (item.data or {}).get("status") != status.value
            for item in result.results
        ):
            raise IncorrectFormatInRegistryException()

        return result

    async def get(
        self,
        request: Request,
        achievement_id: UUID,
    ) -> Achievement:
        """Получить одну запись через существующий метод Registry."""

        data = await interact_with_registry(
            request=request,
            method=Method.GET,
            registry_url=self.base_url,
            registry_name="achievement",
            _id=achievement_id,
            active_records=False,
            timeout=Timeout.MEDIUM,
        )

        return self._validate_achievement(data)

    async def create(
        self,
        request: Request,
        payload: AchievementCreate,
    ) -> Achievement:
        """Создать запись без изменения состава передаваемых данных."""

        data = await interact_with_registry(
            request=request,
            method=Method.POST,
            registry_url=self.base_url,
            registry_name="achievement",
            data=payload.model_dump(exclude_none=True),
            active_records=False,
            timeout=Timeout.MEDIUM,
        )

        return self._validate_achievement(data)

    async def patch(
        self,
        request: Request,
        achievement_id: UUID,
        payload: AchievementPatch,
    ) -> Achievement:
        """Передать подготовленное сервисом частичное изменение."""

        data = await interact_with_registry(
            request=request,
            method=Method.PATCH,
            registry_url=self.base_url,
            registry_name="achievement",
            _id=achievement_id,
            data=payload.model_dump(exclude_none=True),
            active_records=False,
            timeout=Timeout.MEDIUM,
        )

        return self._validate_achievement(data)


achievement_registry_client = AchievementRegistryClient()
