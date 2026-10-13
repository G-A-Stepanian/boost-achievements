from json import JSONDecodeError
from uuid import UUID

from fastapi import Request, status

from app.config import settings
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInServiceException,
    ServiceInteractionException,
)
from app.schemas.user_center import UserCenterProfile, UserCenterUser


class UserCenterClient:
    def __init__(self, base_url: str | None = None):
        self.base_url = (base_url or settings.USER_PROFILES_API_URL).rstrip("/")

    @staticmethod
    def _authorization_header(request: Request) -> dict[str, str]:
        authorization = request.headers.get("Authorization")
        return {"Authorization": authorization} if authorization else {}

    @staticmethod
    def _extract_single(response) -> dict | None:
        try:
            payload = response.json()
        except JSONDecodeError:
            raise IncorrectFormatInServiceException

        if response.status_code != status.HTTP_200_OK:
            raise ServiceInteractionException(service_error=str(payload))

        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            raise IncorrectFormatInServiceException

        if not data:
            return None

        item = data[0]
        if not isinstance(item, dict):
            raise IncorrectFormatInServiceException

        return item

    async def get_user(
        self,
        request: Request,
        user_id: UUID,
    ) -> UserCenterUser | None:
        headers = self._authorization_header(request)

        project_id = request.headers.get("Project-ID")
        account_id = request.headers.get("Account-ID")

        if project_id:
            headers["Project-ID"] = project_id
        if account_id:
            headers["Account-ID"] = account_id

        try:
            response = await request.app.requests_client.get(
                self.base_url,
                endpoint=f"user/{user_id}",
                headers=headers,
            )
        except Exception as exc:
            raise ServiceInteractionException(service_error=str(exc))

        data = self._extract_single(response)
        return UserCenterUser.model_validate(data) if data else None

    async def get_profile(
        self,
        request: Request,
        profile_id: UUID,
    ) -> UserCenterProfile | None:
        headers = self._authorization_header(request)

        project_id = request.headers.get("Project-ID")
        if project_id:
            headers["Project-ID"] = project_id

        try:
            response = await request.app.requests_client.get(
                self.base_url,
                endpoint=f"profile/{profile_id}",
                headers=headers,
            )
        except Exception as exc:
            raise ServiceInteractionException(service_error=str(exc))

        data = self._extract_single(response)
        return UserCenterProfile.model_validate(data) if data else None


user_center_client = UserCenterClient()
