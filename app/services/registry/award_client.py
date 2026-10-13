from uuid import UUID, uuid4

from fastapi import Request
from pydantic import ValidationError

from app.config import settings
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
)
from app.schemas.achievement_award import RegistryAwardResult
from app.services.base.registry.registry_interaction import interact_with_registry
from app.services.base.utils import Method, Timeout


class AwardRegistryClient:
    def __init__(self, base_url: str | None = None):
        self.base_url = (base_url or settings.SERVICE_REGISTRY_URL).rstrip("/")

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
        payload = {
            "id": str(award_id),
            "project_id": str(project_id),
            "object_type": "boost_achievement_award",
            "object_item": str(achievement_id),
            "object_code": f"boost_award_{award_id.hex}",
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
        # Сверяем ответ с запросом, чтобы не подтвердить чужую выдачу.
        try:
            award = RegistryAwardResult.model_validate(result)
            data = award.data
            if (
                award.project_id != project_id
                or award.object_type != "boost_achievement_award"
                or award.object_item != achievement_id
                or award.object_code != payload["object_code"]
                or str(data.get("employee_id")) != str(employee_id)
                or str(data.get("granted_by")) != str(granted_by)
                or data.get("reason") != reason
            ):
                raise ValueError("Несоответствие данных выдачи")
        except (ValueError, TypeError, KeyError):
            raise IncorrectFormatInRegistryException from None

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

        # Проверяем каждую запись: фильтры Registry не заменяют проверку проекта.
        try:
            rows = data if isinstance(data, list) else data["results"]
            if not isinstance(rows, list):
                raise ValueError("Неверный формат списка Result")
            results = [RegistryAwardResult.model_validate(row) for row in rows]
            if any(
                row.project_id != project_id
                or row.object_type != "boost_achievement_award"
                or (achievement_id is not None and row.object_item != achievement_id)
                for row in results
            ):
                raise ValueError("Результаты не соответствуют фильтрам")
        except (KeyError, TypeError, ValueError, ValidationError):
            raise IncorrectFormatInRegistryException from None

        return results


award_registry_client = AwardRegistryClient()
