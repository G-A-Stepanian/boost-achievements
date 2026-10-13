from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AchievementAwardCreate(BaseModel):
    achievement_id: UUID
    employee_id: UUID
    reason: str | None = None


class AchievementAward(BaseModel):
    id: UUID
    achievement_id: UUID
    employee_id: UUID
    granted_by: UUID
    granted_at: datetime
    reason: str | None = None
    status: str


class AchievementAwardList(BaseModel):
    count: int = 0
    results: list[AchievementAward] = Field(default_factory=list)


class RegistryAwardResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: UUID
    project_id: UUID
    object_type: str
    object_item: UUID
    object_code: str
    created_date: datetime
    meta: dict | None = None
    data: dict


def to_achievement_award(result: RegistryAwardResult) -> AchievementAward:
    if result.object_type != "boost_achievement_award":
        raise ValueError("Неверный тип результата Registry")

    return AchievementAward(
        id=result.id,
        achievement_id=result.object_item,
        employee_id=UUID(result.data["employee_id"]),
        granted_by=UUID(result.data["granted_by"]),
        granted_at=result.created_date,
        reason=result.data.get("reason"),
        status=(result.meta or {}).get("status", "active"),
    )
