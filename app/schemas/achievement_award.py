"""Схемы выдач и отдельные модели опциональной пагинации.

Существующие модели выдачи и непостраничного списка сохраняются.
В новых моделях count Registry означает общее количество,
а count прикладного списка — количество записей текущего ответа.
"""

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


class AchievementAwardPage(AchievementAwardList):
    """Страница истории с общим количеством после фильтрации."""

    total: int = Field(ge=0, strict=True)


class AwardPagination(BaseModel):
    """Параметры только явно запрошенного постраничного режима.

    Значения по умолчанию для размера страницы нет.
    Без limit эта модель не создаётся в HTTP-обработчике.
    """

    limit: int = Field(ge=1, strict=True)
    offset: int = Field(default=0, ge=0, strict=True)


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


class RegistryAwardPage(BaseModel):
    """Конверт страницы Registry без публикации внутренних ссылок.

    count и results обязательны. По обычному массиву невозможно
    достоверно определить общее количество отфильтрованных записей.
    """

    count: int = Field(ge=0, strict=True)
    results: list[RegistryAwardResult]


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
