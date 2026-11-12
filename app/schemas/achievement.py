"""Схемы каталога ачивок и проверка их бизнес-статусов.

У ачивки существуют два независимых состояния:

1. data.status — бизнес-состояние шаблона:
   active, draft или archived.
2. meta.status — техническое состояние записи Registry.
   Значение inactive используется для логического удаления.

Строгая проверка бизнес-статуса применяется к входным запросам.
Выходная модель Achievement остаётся совместимой со старыми
записями, у которых статус отсутствует или содержит старое значение.
"""

from datetime import datetime
from enum import Enum
from typing import Annotated, Any
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)
from pydantic.json_schema import SkipJsonSchema


# Строгая строка с хотя бы одним непробельным символом.
# Значение сохраняется без автоматического обрезания пробелов.
AchievementName = Annotated[
    str,
    StringConstraints(strict=True, min_length=1, pattern=r"\S"),
]


def omit_name_default(schema: dict[str, Any]) -> None:
    """Не предлагать null как значение необязательного name в OpenAPI."""

    schema.pop("default", None)


class AchievementStatus(str, Enum):
    """Допустимые бизнес-состояния шаблона ачивки.

    INACTIVE здесь намеренно отсутствует:
    удаление задаётся через техническое поле meta.status.
    """

    ACTIVE = "active"
    DRAFT = "draft"
    ARCHIVED = "archived"


def validate_business_status(value: Any) -> None:
    """Проверить явно переданное значение бизнес-статуса.

    Значение не нормализуется автоматически:
    пробелы, другой регистр, null и произвольные значения
    должны быть исправлены клиентом, а не молча приняты сервером.

    ValueError внутри валидатора Pydantic становится ошибкой
    входной схемы. На HTTP-границе её обрабатывает существующий
    обработчик RequestValidationError.
    """

    allowed_values = tuple(item.value for item in AchievementStatus)

    if not isinstance(value, str) or value not in allowed_values:
        raise ValueError(
            "Статус ачивки должен иметь одно из значений: "
            "active, draft, archived"
        )


def make_status_data_schema(*, status_required: bool) -> dict[str, Any]:
    """Описать проверяемую часть расширяемого объекта data.

    Остальные бизнес-атрибуты не перечисляются и не запрещаются.
    Это сохраняет существующий контракт data как словаря.

    В OpenAPI отдельно показываем обязательность status
    при создании и его необязательность при PATCH.
    """

    schema: dict[str, Any] = {
        "properties": {
            "status": {
                "type": "string",
                "enum": [
                    item.value
                    for item in AchievementStatus
                ],
                "description": (
                    "Бизнес-статус ачивки: active — активная, "
                    "draft — черновик, archived — архивная. "
                    "Удаление задаётся через meta.status, "
                    "а не через data.status."
                ),
            },
        },
    }

    if status_required:
        schema["required"] = ["status"]

    return schema


class AchievementMeta(BaseModel):
    """Технические метаданные записи Registry.

    Не ограничиваем технический статус бизнес-перечислением:
    жизненный цикл записи реестра отличается от состояния шаблона.
    Дополнительные метаданные Registry сохраняются.
    """

    model_config = ConfigDict(extra="allow")

    status: str | None = None
    flags: int | None = None
    internal_id: int | None = None


class AchievementCreate(BaseModel):
    """Внутренняя модель создания записи в Registry.

    Контекст проекта и аккаунта заполняет прикладной сервис.
    Эта модель не заменяет публичную проверку запроса
    AchievementCreateRequest.
    """

    project_id: UUID
    account_id: UUID | None = None
    user_id: UUID | None = None
    object_type: str | None = None
    object_item: UUID | None = None
    object_code: str | None = None
    name: str | None = None
    data: dict[str, Any] | None = None


class AchievementCreateRequest(BaseModel):
    """Публичный запрос создания шаблона ачивки.

    name, data и вложенный data.status обязательны.
    Название должно содержать хотя бы один непробельный символ.
    Другие бизнес-атрибуты сохраняют прежний расширяемый формат.
    """

    object_type: str | None = None
    object_item: UUID | None = None
    object_code: str | None = None
    name: AchievementName = Field(
        description=(
            "Обязательное название ачивки. Пустая строка, null "
            "и строка только из пробелов запрещены."
        ),
    )

    data: dict[str, Any] = Field(
        description=(
            "Бизнес-атрибуты ачивки. "
            "При создании обязательно передайте status."
        ),
        json_schema_extra=make_status_data_schema(
            status_required=True,
        ),
    )

    @field_validator("data")
    @classmethod
    def validate_data(cls, value: dict[str, Any]) -> dict[str, Any]:
        """Проверить обязательный статус без изменения данных клиента."""

        if "status" not in value:
            raise ValueError(
                "При создании ачивки необходимо передать data.status"
            )

        validate_business_status(value["status"])
        return value


class AchievementPatch(BaseModel):
    """Частичное изменение ачивки.

    Отсутствие data.status означает сохранение текущего статуса.
    Если status передан явно, его значение обязательно проверяется.

    Модель также используется для внутренних обновлений Registry,
    включая логическое удаление через meta.status.
    """

    # None служит только внутренним значением отсутствующего поля.
    # Явный null отклоняется валидатором и не разрешён в OpenAPI.
    name: AchievementName | SkipJsonSchema[None] = Field(
        default=None,
        description=(
            "Новое название ачивки. Если поле отсутствует, название "
            "сохраняется. Пустая строка, null и строка только "
            "из пробелов запрещены."
        ),
        json_schema_extra=omit_name_default,
    )
    object_type: str | None = None
    object_code: str | None = None
    object_item: UUID | None = None
    meta: dict[str, Any] | None = None

    data: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Изменяемые бизнес-атрибуты. "
            "Если status отсутствует, текущий статус сохраняется."
        ),
        json_schema_extra=make_status_data_schema(
            status_required=False,
        ),
    )

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str:
        """Отклонить явный null, не проверяя отсутствующее поле."""

        if value is None:
            raise ValueError("Название ачивки не может быть null")

        return value

    @field_validator("data")
    @classmethod
    def validate_data(
        cls,
        value: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        """Проверить только явно переданный бизнес-статус.

        data=None сохраняет прежнее поведение PATCH:
        такое значение не используется для очистки всей структуры.
        Явный data.status=None при этом недопустим.
        """

        if value is not None and "status" in value:
            validate_business_status(value["status"])

        return value


class Achievement(BaseModel):
    """Запись ачивки, полученная из Registry.

    Выходные данные намеренно не проверяются как новый запрос
    создания. Это позволяет читать старые записи без статуса
    и не требует массового изменения данных Registry.
    """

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
    """Список записей Registry с существующими полями пагинации."""

    count: int = 0
    next: str | None = None
    previous: str | None = None
    results: list[Achievement] = Field(default_factory=list)
