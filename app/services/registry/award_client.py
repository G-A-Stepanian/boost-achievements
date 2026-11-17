"""Клиент Registry для создания выдач и чтения истории.

Существующий list сохраняет прежнюю обработку без пагинации.
Новый list_page получает ровно одну явно запрошенную страницу.

Отмена выдачи не поддерживается.
Ошибки Registry и программные исключения не подавляются.
"""

import asyncio
from collections.abc import Sequence
from typing import Any
from uuid import UUID, uuid4

from fastapi import Request
from pydantic import ValidationError

from app.config import settings
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
)
from app.schemas.achievement_award import (
    AwardPagination,
    RegistryAwardPage,
    RegistryAwardResult,
    to_achievement_award,
)
from app.services.base.registry.registry_interaction import (
    interact_with_registry,
)
from app.services.base.utils import Method, Timeout


class AwardRegistryClient:
    """Создавать факты выдачи и читать их список через Registry."""

    def __init__(self, base_url: str | None = None):
        """Принять адрес Registry либо использовать настройки."""

        self.base_url = (
            base_url or settings.SERVICE_REGISTRY_URL
        ).rstrip("/")

    @staticmethod
    def _validate_award(data: Any) -> RegistryAwardResult:
        """Проверить предметную схему созданного результата."""

        try:
            return RegistryAwardResult.model_validate(data)
        except ValidationError as exc:
            raise IncorrectFormatInRegistryException() from exc

    @staticmethod
    def _validate_award_list(
        data: Any,
        *,
        project_id: UUID,
        achievement_id: UUID | None,
    ) -> list[RegistryAwardResult]:
        """Проверить список и соответствие записей фильтрам."""

        try:
            rows = data if isinstance(data, list) else data["results"]

            if not isinstance(rows, list):
                raise ValueError("Неверный формат списка Result")

            results = [
                RegistryAwardResult.model_validate(row)
                for row in rows
            ]

            if any(
                row.project_id != project_id
                or row.object_type != "boost_achievement_award"
                or (
                    achievement_id is not None
                    and row.object_item != achievement_id
                )
                for row in results
            ):
                raise ValueError(
                    "Результаты не соответствуют фильтрам",
                )
        except (KeyError, TypeError, ValueError, ValidationError) as exc:
            raise IncorrectFormatInRegistryException() from exc

        return results

    @classmethod
    def _validate_award_page(
        cls,
        data: Any,
        *,
        project_id: UUID,
        achievement_id: UUID | None,
        employee_id: UUID | None,
        pagination: AwardPagination,
    ) -> RegistryAwardPage:
        """Проверить конверт, полноту страницы, фильтры и порядок.

        В новом режиме нельзя подставлять длину массива вместо total
        или молча нарезать ответ Registry в памяти BOOST.
        Внутренние next и previous Registry не используются.
        """

        try:
            page = RegistryAwardPage.model_validate(data)

            # Сохраняем проверки проекта, типа записи и шаблона.
            cls._validate_award_list(
                data,
                project_id=project_id,
                achievement_id=achievement_id,
            )

            expected_count = min(
                pagination.limit,
                max(page.count - pagination.offset, 0),
            )
            if len(page.results) != expected_count:
                raise ValueError("Registry вернул неполную или лишнюю страницу")

            identifiers = [row.id for row in page.results]
            if len(set(identifiers)) != len(identifiers):
                raise ValueError("В странице Registry повторяются ID выдач")

            if employee_id is not None:
                if any(
                    UUID(str(row.data.get("employee_id"))) != employee_id
                    for row in page.results
                ):
                    raise ValueError("Registry не применил фильтр получателя")

            # Локальная сортировка не исправляет неверный состав страницы.
            # Поэтому проверяем порядок, но не переставляем строки.
            order_keys = [
                (row.created_date, row.id.int)
                for row in page.results
            ]
            if order_keys != sorted(order_keys, reverse=True):
                raise ValueError("Registry не применил согласованную сортировку")

        except (KeyError, TypeError, ValueError, ValidationError) as exc:
            raise IncorrectFormatInRegistryException() from exc

        return page

    async def create(
        self,
        request: Request,
        *,
        project_id: UUID,
        achievement_id: UUID,
        employee_id: UUID,
        granted_by: UUID,
        reason: str | None = None,
    ) -> RegistryAwardResult:
        """Создать выдачу и проверить подтверждение Registry."""

        award_id = uuid4()
        object_code = f"boost_award_{award_id.hex}"

        payload = {
            "id": str(award_id),
            "project_id": str(project_id),
            "object_type": "boost_achievement_award",
            "object_item": str(achievement_id),
            "object_code": object_code,
            "data": {
                "employee_id": str(employee_id),
                "granted_by": str(granted_by),
                "reason": reason,
            },
        }

        result = await interact_with_registry(
            request=request,
            method=Method.POST,
            registry_url=self.base_url,
            registry_name="result",
            data=payload,
            active_records=False,
            timeout=Timeout.MEDIUM,
        )

        award = self._validate_award(result)
        data = award.data

        if (
            award.project_id != project_id
            or award.object_type != "boost_achievement_award"
            or award.object_item != achievement_id
            or award.object_code != object_code
            or str(data.get("employee_id")) != str(employee_id)
            or str(data.get("granted_by")) != str(granted_by)
            or data.get("reason") != reason
        ):
            raise IncorrectFormatInRegistryException()

        return award

    async def list(
        self,
        request: Request,
        *,
        project_id: UUID,
        achievement_id: UUID | None = None,
    ) -> list[RegistryAwardResult]:
        """Прочитать историю с существующими фильтрами.

        Ошибка Registry не превращается в пустой список.
        Существующая работа с пагинацией не изменяется.
        """

        params = {
            "project_id": str(project_id),
            "object_type": "boost_achievement_award",
        }

        if achievement_id is not None:
            params["object_item"] = str(achievement_id)

        data = await interact_with_registry(
            request=request,
            method=Method.GET,
            registry_url=self.base_url,
            registry_name="results",
            params=params,
            active_records=False,
            timeout=Timeout.MEDIUM,
        )

        return self._validate_award_list(
            data,
            project_id=project_id,
            achievement_id=achievement_id,
        )

    async def list_page(
        self,
        request: Request,
        *,
        project_id: UUID,
        limit: int,
        offset: int = 0,
        achievement_id: UUID | None = None,
        employee_id: UUID | None = None,
    ) -> RegistryAwardPage:
        """Получить страницу после фильтрации и сортировки в Registry.

        Этот метод вызывается только при явно переданном limit.
        Автоматический обход страниц и повторные GET не выполняются.
        """

        pagination = AwardPagination(limit=limit, offset=offset)
        params: dict[str, Any] = {
            "project_id": str(project_id),
            "object_type": "boost_achievement_award",
            "limit": pagination.limit,
            "offset": pagination.offset,
            "ordering": "-created_date,-id",
        }

        if achievement_id is not None:
            params["object_item"] = str(achievement_id)

        if employee_id is not None:
            params["data"] = f"employee_id__exact={employee_id}"

        data = await interact_with_registry(
            request=request,
            method=Method.GET,
            registry_url=self.base_url,
            registry_name="results",
            params=params,
            active_records=False,
            timeout=Timeout.MEDIUM,
        )

        return self._validate_award_page(
            data,
            project_id=project_id,
            achievement_id=achievement_id,
            employee_id=employee_id,
            pagination=pagination,
        )

    async def get_award_counts(
        self,
        request: Request,
        *,
        project_id: UUID,
        achievement_ids: Sequence[UUID],
    ) -> dict[UUID, int]:
        # BUG-010: получаем выдачи группой для текущей страницы.
        counts = dict.fromkeys(achievement_ids, 0)
        ids = list(counts)
        seen = set()
        page_size = 50

        # Ограничиваем длину URL.
        for start in range(0, len(ids), page_size):
            batch_ids = ids[start:start + page_size]
            batch = set(batch_ids)
            offset = 0
            total = None
            previous_key = None
            while total is None or offset < total:
                pagination = AwardPagination(limit=page_size, offset=offset)
                data = await interact_with_registry(
                    request=request,
                    method=Method.GET,
                    registry_url=self.base_url,
                    registry_name="results",
                    params={
                        "project_id": str(project_id),
                        "object_type": "boost_achievement_award",
                        "object_item": ",".join(map(str, batch_ids)),
                        "ordering": "-created_date,-id",
                        "limit": pagination.limit,
                        "offset": pagination.offset,
                    },
                    active_records=False,
                    timeout=Timeout.MEDIUM,
                )
                page = self._validate_award_page(
                    data,
                    project_id=project_id,
                    achievement_id=None,
                    employee_id=None,
                    pagination=pagination,
                )
                # Не возвращаем частичный подсчёт, если история изменилась.
                if total is not None and page.count != total:
                    raise IncorrectFormatInRegistryException()
                total = page.count
                for row in page.results:
                    key = (row.created_date, row.id.int)
                    try:
                        if (
                            row.object_item not in batch
                            or row.id in seen
                            or (previous_key is not None and key >= previous_key)
                        ):
                            raise ValueError("Некорректная запись выдачи")
                        to_achievement_award(row)
                    except (ValueError, TypeError, KeyError) as exc:
                        raise IncorrectFormatInRegistryException() from exc
                    previous_key = key
                    seen.add(row.id)
                    counts[row.object_item] += 1
                # При большой истории запрашиваем только total каждой ачивки.
                if offset == 0 and total > page_size * min(len(batch), 4):
                    counts.update(await self._count_large_history(
                        request, project_id, batch_ids,
                    ))
                    break
                offset += len(page.results)

        return counts

    async def _count_large_history(
        self,
        request: Request,
        project_id: UUID,
        achievement_ids: Sequence[UUID],
    ) -> dict[UUID, int]:
        async def count_one(achievement_id: UUID) -> int:
            page = await self.list_page(
                request,
                project_id=project_id,
                achievement_id=achievement_id,
                limit=1,
            )
            try:
                for row in page.results:
                    to_achievement_award(row)
            except (ValueError, TypeError, KeyError) as exc:
                raise IncorrectFormatInRegistryException() from exc
            return page.count

        counts = {}
        for start in range(0, len(achievement_ids), 4):
            batch = achievement_ids[start:start + 4]
            values = await asyncio.gather(
                *(count_one(item) for item in batch),
                return_exceptions=True,
            )
            for item, value in zip(batch, values):
                if isinstance(value, BaseException):
                    raise value
                counts[item] = value
        return counts


award_registry_client = AwardRegistryClient()
