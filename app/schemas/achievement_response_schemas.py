"""Стандартные HTTP-ответы каталога и выдач ачивок.

Внешний data остаётся массивом предметных объектов.
Структура Achievement и AchievementAward не изменяется.

Списковые ответы используют обязательные метаданные страницы.
Одиночные операции сохраняют существующую схему info.
"""

from pydantic import Field, model_validator

from app.schemas.achievement import Achievement
from app.schemas.achievement_award import AchievementAward
from app.schemas.base.response_schemas import (
    PaginationResponseInfo,
    SuccessfulResponse,
)


class AchievementResponse(SuccessfulResponse):
    """Успешный ответ с одной ачивкой внутри массива.

    Применяется к чтению карточки, созданию и изменению.
    Внутренний сервис по-прежнему возвращает один Achievement.
    """

    data: list[Achievement] = Field(
        ...,
        min_length=1,
        max_length=1,
        description="Одна ачивка в списке из одного элемента",
    )


class AchievementCatalogItem(Achievement):
    # BUG-010: количество выдач вычисляется, а не хранится в шаблоне.
    awarded_count: int | None = Field(
        default=None,
        ge=0,
        strict=True,
    )

    @model_validator(mode="before")
    @classmethod
    def from_registry_item(cls, value):
        if isinstance(value, Achievement) and not isinstance(value, cls):
            return value.model_dump(exclude={"awarded_count"})
        return value


class AchievementsResponse(SuccessfulResponse):
    """Вернуть страницу каталога и обязательные метаданные.

    Внешний data содержит непосредственно объекты ачивок.
    Внутренние поля объектов, включая data, не уплощаются.

    Пустой список разрешён схемой. Введение отдельного статуса
    пустой выборки не относится к этому изменению.
    """

    data: list[AchievementCatalogItem] = Field(
        ...,
        description="Ачивки текущей страницы",
    )
    info: PaginationResponseInfo


class AchievementAwardResponse(SuccessfulResponse):
    """Успешный ответ с одним фактом выдачи внутри массива.

    Проверки прав, организации и получателя остаются
    в существующей бизнес-логике.
    """

    data: list[AchievementAward] = Field(
        ...,
        min_length=1,
        max_length=1,
        description="Один факт выдачи в списке из одного элемента",
    )


class AchievementAwardsResponse(SuccessfulResponse):
    """Вернуть страницу истории и обязательные метаданные.

    Модель не изменяет предметные поля выдачи, фильтры,
    порядок истории или взаимодействие с Registry.
    """

    data: list[AchievementAward] = Field(
        ...,
        description="Факты выдачи ачивок текущей страницы",
    )
    info: PaginationResponseInfo
