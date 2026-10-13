from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AchievementMeta(BaseModel):
    model_config = ConfigDict(extra="allow")

    status: str | None = None
    flags: int | None = None
    internal_id: int | None = None


class AchievementCreate(BaseModel):
    project_id: UUID
    account_id: UUID | None = None
    user_id: UUID | None = None
    object_type: str | None = None
    object_item: UUID | None = None
    object_code: str | None = None
    name: str | None = None
    data: dict[str, Any] | None = None


class AchievementCreateRequest(BaseModel):
    object_type: str | None = None
    object_item: UUID | None = None
    object_code: str | None = None
    name: str | None = None
    data: dict[str, Any] | None = None


class AchievementPatch(BaseModel):
    name: str | None = None
    object_type: str | None = None
    object_code: str | None = None
    object_item: UUID | None = None
    meta: dict[str, Any] | None = None
    data: dict[str, Any] | None = None


class Achievement(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: UUID
    created_date: datetime | None = None
    modified_date: datetime | None = None
    project_id: UUID
    account_id: UUID | None = None
    user_id: UUID | None = None
    object_type: str | None = None
    object_item: UUID | None = None
    object_code: str | None = None
    name: str | None = None
    meta: AchievementMeta | dict[str, Any] | None = None
    data: dict[str, Any] | None = None


class AchievementList(BaseModel):
    count: int = 0
    next: str | None = None
    previous: str | None = None
    results: list[Achievement] = Field(default_factory=list)
