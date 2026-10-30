"""Глобальные обработчики ошибок FastAPI."""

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



def error_envelope(code: str, message: str) -> dict:
    return jsonable_encoder(
        ExceptionDetail(
            detail=ResponseDetail(
                code=code,
                message=message,
            ),
        ),
    )



async def service_exception_handler(
    request: Request,
    exc: ServiceException,
) -> JSONResponse:
    detail = exc.detail
    code = detail.get("code") if isinstance(detail, dict) else None
    message = (
        detail.get("message")
        if isinstance(detail, dict)
        else None
    )

    return JSONResponse(
        status_code=exc.status_code,
        content=error_envelope(
            code or "SERVICE_ERROR",
            message or "Ошибка сервиса",
        ),
    )


async def unexpected_exception_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    nestor.error(
        f"Unhandled exception: {request.method} {request.url.path}; "
        f"error={exc.__class__.__name__}: {exc}",
    )

    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=error_envelope(
            "INTERNAL_SERVER_ERROR",
            "Внутренняя ошибка компонентов сервера",
        ),
    )


async def request_validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content=error_envelope(
            "BAD_REQUEST",
            "Ошибка форматного контроля входных данных",
        ),
    )


def register_exception_handlers(app: FastAPI) -> None:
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
