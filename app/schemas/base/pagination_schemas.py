"""Общие параметры постраничного чтения списков.

Публичные параметры:
- page — номер страницы, начиная с единицы;
- per_page — запрашиваемое количество записей на странице.

Внутренние limit и offset вычисляются для Registry.
Передача этих имён в публичном HTTP-запросе отклоняется.

Модуль не обращается к Registry и не формирует ответы API.
"""

from typing import Annotated

from fastapi import Depends, Query, Request
from fastapi.exceptions import RequestValidationError


class PaginationParams:
    """Подготовить параметры страницы для HTTP-обработчика.

    FastAPI проверяет тип и нижнюю границу query-параметров.
    Верхний предел размера страницы отдельно не устанавливается.

    Прямое создание класса в Python не заменяет валидацию
    внутренних сервисных моделей.
    """

    def __init__(
        self,
        page: Annotated[
            int,
            Query(
                ge=1,
                description="Номер страницы, начиная с 1",
            ),
        ] = 1,
        per_page: Annotated[
            int,
            Query(
                ge=1,
                description="Запрашиваемое количество записей на странице",
            ),
        ] = 50,
    ) -> None:
        """Сохранить страницу и вычислить параметры Registry.

        limit = per_page;
        offset = (page - 1) * per_page.
        """

        self.page = page
        self.per_page = per_page
        self.limit = per_page
        self.offset = (page - 1) * per_page


async def get_pagination(
    request: Request,
    pagination: Annotated[
        PaginationParams,
        Depends(PaginationParams),
    ],
) -> PaginationParams:
    """Отклонить прежние публичные имена параметров пагинации.

    FastAPI обычно игнорирует необъявленные query-параметры.
    Для limit и offset это опасно: старый клиент может получить
    первую страницу вместо запрошенного смещения.

    Проверяется само наличие параметра, включая пустое значение.
    Другие query-параметры здесь не запрещаются: фильтры остаются
    ответственностью соответствующего обработчика.
    """

    errors = []

    for name in ("limit", "offset"):
        if name in request.query_params:
            errors.append(
                {
                    "type": "extra_forbidden",
                    "loc": ("query", name),
                    "msg": "Используйте параметры page и per_page",
                    "input": request.query_params.get(name),
                },
            )

    if errors:
        raise RequestValidationError(errors)

    return pagination


# Зависимость подключается только к списковым операциям.
# Изменение GET-пагинации не запрещает query-параметры у POST/PATCH.
PaginationQuery = Annotated[
    PaginationParams,
    Depends(get_pagination),
]
