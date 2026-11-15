"""Общие схемы конверта ответа API.

ResponseInfo сохраняется для существующих непостраничных ответов.

PaginationResponseInfo описывает целевой контракт списков:
обязательные метаданные без next и previous.
"""

from pydantic import BaseModel, ConfigDict, Field

from app.config import settings


class ResponseDetail(BaseModel):
    """Описать прикладной результат выполнения метода."""

    code: str | None = None
    message: str | None = None


class ExceptionDetail(BaseModel):
    """Описать существующий конверт прикладной ошибки."""

    detail: ResponseDetail


class ResponseInfo(BaseModel):
    """Сохранить существующий интерфейс непостраничных ответов.

    Списки каталога и истории используют отдельную строгую схему
    PaginationResponseInfo.

    Поля и расширяемость этой модели не сокращаются, чтобы
    изменение пагинации не затронуло другие операции.
    """

    api_version: str = settings.VERSION
    count: int = None
    total: int = None
    page: int = None
    page_size: int = None

    next: str | None = Field(
        default=None,
        description=(
            "Ссылка на следующую страницу, если она доступна. "
            "Формат ссылки определяется конкретным методом API."
        ),
    )
    previous: str | None = Field(
        default=None,
        description=(
            "Ссылка на предыдущую страницу, если она доступна. "
            "Формат ссылки определяется конкретным методом API."
        ),
    )

    class Config:
        extra = "allow"


class PaginationResponseInfo(BaseModel):
    """Описать обязательные метаданные постраничного ответа.

    count — фактическое количество объектов текущей страницы.
    total — общее количество объектов после фильтрации.
    page_size — запрошенный размер, а не длина последней страницы.

    Дополнительные поля запрещены. Это предотвращает случайное
    возвращение next/previous при формировании списковых ответов.
    """

    model_config = ConfigDict(extra="forbid")

    api_version: str = settings.VERSION
    count: int = Field(ge=0, strict=True)
    total: int = Field(ge=0, strict=True)
    page: int = Field(ge=1, strict=True)
    page_size: int = Field(ge=1, strict=True)


class SuccessfulResponse(BaseModel):
    """Описать существующий стандартный успешный ответ."""

    detail: ResponseDetail
    data: list | None = Field(default=None, examples=[[{}]])
    info: ResponseInfo
