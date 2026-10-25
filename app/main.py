from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

from app.config import settings
from app.exception_handlers import register_exception_handlers
from app.libs.auth import init_auth
from app.libs.nestorlog import init_logger
from app.libs.session_context import SessionContextMiddleware
from app.libs.uhttp import HTTPClient
from app.openapi_docs import setup_openapi_docs
from app.routers.achievements import router as achievements_router
from app.routers.achievement_awards import router as awards_router
from app.routers.achievement_images import router as images_router
from app.routers.info import router as info_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.requests_client = HTTPClient(
        timeout=settings.UHTTP_TIMEOUT,
        resolve_ip=settings.UHTTP_RESOLVE_IP,
        log_dns=settings.UHTTP_LOG_DNS,
        log_responses=settings.UHTTP_LOG_RESPONSE,
        verify_ssl=settings.UHTTP_VERIFY_SSL,
    )

    logger = None

    try:
        logger = init_logger(
            service_name=settings.SERVICE_NAME,
            settings=settings,
        )
        init_auth(app)
        yield
    finally:
        try:
            if logger is not None:
                await logger.aclose(timeout=5.0)
        finally:
            await app.requests_client.close()


app = FastAPI(
    title="Boost Achievements",
    description="Сервис ачивок модуля Boost",
    lifespan=lifespan,
    version=settings.VERSION,
)

app.add_middleware(SessionContextMiddleware)
app.include_router(info_router)
app.include_router(achievements_router)
app.include_router(awards_router)
app.include_router(images_router)
setup_openapi_docs(app)

register_exception_handlers(app)

origins = settings.ALLOWED_HOSTS.split()

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
