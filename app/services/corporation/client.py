from json import JSONDecodeError
from uuid import UUID

from fastapi import Request, status

from app.config import settings
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInServiceException,
    ServiceInteractionException,
)
from app.schemas.corporation import Employee, Organization


class CorporationClient:
    def __init__(self, base_url: str | None = None):
        self.base_url = (base_url or settings.CORPORATION_API_URL).rstrip("/")

    @staticmethod
    def _forward_headers(request: Request) -> dict[str, str]:
        # Corporation получает тот же пользовательский контекст, что и Sigma frontend.
        headers: dict[str, str] = {}

        authorization = request.headers.get("Authorization")
        project_id = request.headers.get("Project-ID")

        if authorization:
            headers["Authorization"] = authorization
        if project_id:
            headers["Project-ID"] = project_id

        return headers

    @staticmethod
    def _extract_data(response) -> list[dict]:
        try:
            payload = response.json()
        except JSONDecodeError:
            raise IncorrectFormatInServiceException

        if response.status_code != status.HTTP_200_OK:
            raise ServiceInteractionException(service_error=str(payload))

        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            raise IncorrectFormatInServiceException

        return data

    async def get_organizations(self, request: Request) -> list[Organization]:
        try:
            response = await request.app.requests_client.get(
                self.base_url,
                endpoint="organizations",
                headers=self._forward_headers(request),
            )
        except Exception as exc:
            raise ServiceInteractionException(service_error=str(exc))

        data = self._extract_data(response)
        return [Organization.model_validate(item) for item in data]

    async def get_employees_by_organization(
        self,
        request: Request,
        organization_id: UUID,
    ) -> list[Employee]:
        params = {
            "organization_id": str(organization_id),
            "add_profile_data": "true",
            "add_organization_data": "true",
            "add_specialty_data": "true",
        }

        try:
            response = await request.app.requests_client.get(
                self.base_url,
                endpoint="organization/employee",
                params=params,
                headers=self._forward_headers(request),
            )
        except Exception as exc:
            raise ServiceInteractionException(service_error=str(exc))

        data = self._extract_data(response)
        return [Employee.model_validate(item) for item in data]


corporation_client = CorporationClient()
