"""Глобальные обработчики ошибок FastAPI.

Обработчики используют единый формат ошибок:

{
    "detail": {
        "code": "DOMAIN_CODE",
        "message": "Понятное сообщение"
    }
}

Доменные и базовые ServiceException возвращают свой HTTP-статус.
Ответы на непредвиденные ошибки и ошибки валидации
не содержат исходных входных данных.
"""

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from starlette.responses import JSONResponse

from app.exceptions.main_exceptions import ServiceException
from app.libs.nestorlog import nestor
from app.schemas.base.response_schemas import (
    ExceptionDetail,
    ResponseDetail,
)


async def service_exception_handler(
    request: Request,
    exc: ServiceException,
) -> JSONResponse:
    """Возвращает ошибку сервиса в едином формате."""

    detail = exc.detail
    code = detail.get("code") if isinstance(detail, dict) else None
    message = (
        detail.get("message")
        if isinstance(detail, dict)
        else None
    )

    return JSONResponse(
        status_code=exc.status_code,
        content=jsonable_encoder(
            ExceptionDetail(
                detail=ResponseDetail(
                    code=code,
                    message=message,
                ),
            ),
        ),
    )


async def unexpected_exception_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    """Логирует непредвиденную ошибку и возвращает безопасный ответ."""

    nestor.error(
        f"Unhandled exception: {request.method} {request.url.path}; "
        f"error={exc.__class__.__name__}: {exc}",
    )

    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=jsonable_encoder(
            ExceptionDetail(
                detail=ResponseDetail(
                    code="INTERNAL_SERVER_ERROR",
                    message="Внутренняя ошибка компонентов сервера",
                ),
            ),
        ),
    )


async def request_validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    """Возвращает ошибку валидации без исходных входных данных."""

    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content=jsonable_encoder(
            ExceptionDetail(
                detail=ResponseDetail(
                    code="BAD_REQUEST",
                    message="Ошибка форматного контроля входных данных",
                ),
            ),
        ),
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Регистрирует глобальные обработчики ошибок приложения."""

    app.add_exception_handler(
        ServiceException,
        service_exception_handler,
    )
    app.add_exception_handler(
        RequestValidationError,
        request_validation_exception_handler,
    )
    app.add_exception_handler(
        Exception,
        unexpected_exception_handler,
    )
