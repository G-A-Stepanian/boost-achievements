"""Клиент Registry для выдач ачивок.

Клиент создаёт факты выдачи и читает историю выдач.
Ответы Registry строго сверяются с запросом и фильтрами,
чтобы не принять чужую или противоречивую запись.
"""

from typing import Any
from uuid import UUID, uuid4

from fastapi import Request
from pydantic import ValidationError

from app.config import settings
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
)
from app.schemas.achievement_award import RegistryAwardResult
from app.services.base.registry.registry_interaction import (
    interact_with_registry,
)
from app.services.base.utils import Method, Timeout


class AwardRegistryClient:
    def __init__(self, base_url: str | None = None):
        self.base_url = (
            base_url or settings.SERVICE_REGISTRY_URL
        ).rstrip("/")

    @staticmethod
    def _validate_award(data: Any) -> RegistryAwardResult:
        """Преобразует ответ Registry в схему факта выдачи."""

        try:
            return RegistryAwardResult.model_validate(data)
        except ValidationError as exc:
            raise IncorrectFormatInRegistryException from exc

    @staticmethod
    def _validate_award_list(
        data: Any,
        *,
        project_id: UUID,
        achievement_id: UUID | None,
    ) -> list[RegistryAwardResult]:
        """Преобразует и проверяет список фактов выдачи.

        Фильтры Registry не заменяют локальную проверку:
        каждая запись должна относиться к запрошенному проекту,
        иметь корректный object_type и, при наличии фильтра,
        указывать запрошенную ачивку.
        """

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
            raise IncorrectFormatInRegistryException from exc

        return results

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

        # Сверяем ответ с запросом, чтобы не подтвердить чужую выдачу.
        if (
            award.project_id != project_id
            or award.object_type != "boost_achievement_award"
            or award.object_item != achievement_id
            or award.object_code != object_code
            or str(data.get("employee_id")) != str(employee_id)
            or str(data.get("granted_by")) != str(granted_by)
            or data.get("reason") != reason
        ):
            raise IncorrectFormatInRegistryException

        return award

    async def list(
        self,
        request: Request,
        *,
        project_id: UUID,
        achievement_id: UUID | None = None,
    ) -> list[RegistryAwardResult]:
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


award_registry_client = AwardRegistryClient()
