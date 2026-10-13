from uuid import UUID

from pydantic import BaseModel, ConfigDict


class UserCenterUser(BaseModel):
    model_config = ConfigDict(extra="allow")

    user_id: UUID
    profile_id: UUID | None = None
    login: str | None = None


class UserCenterProfile(BaseModel):
    model_config = ConfigDict(extra="allow")

    profile_id: UUID
    first_name: str | None = None
    last_name: str | None = None
    middle_name: str | None = None
    photo_main: str | None = None
    photo_small: str | None = None
