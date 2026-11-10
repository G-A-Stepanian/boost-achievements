"""Точка входа HTTP-приложения сервиса ачивок Boost.

Модуль управляет общими ресурсами приложения, подключает
middleware, основные маршруты, документацию и обработчики ошибок.

Создание и изменение ачивок принимают JSON.
Изображение передаётся готовой ссылкой в data.image_url.
Приём файлов и загрузка в Storage сервисом BOOST не выполняются.
"""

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
from app.routers.achievement_awards import router as awards_router
from app.routers.achievements import router as achievements_router
from app.routers.info import router as info_router


# Декоратор создаёт асинхронный контекстный менеджер.
# Код до yield выполняется при запуске, после yield — при остановке.
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Создать и гарантированно закрыть общие ресурсы приложения."""

    # Сохраняем существующий интерфейс доступа к HTTP-клиенту.
    app.requests_client = HTTPClient(
        timeout=settings.UHTTP_TIMEOUT,
        resolve_ip=settings.UHTTP_RESOLVE_IP,
        log_dns=settings.UHTTP_LOG_DNS,
        log_responses=settings.UHTTP_LOG_RESPONSE,
        verify_ssl=settings.UHTTP_VERIFY_SSL,
    )

    # Значение None позволяет безопасно закрывать ресурсы,
    # даже если запуск журналирования завершится ошибкой.
    logger = None

    try:
        logger = init_logger(
            service_name=settings.SERVICE_NAME,
            settings=settings,
        )

        # Авторизация инициализируется существующей библиотекой.
        init_auth(app)

        # Приложение начинает обслуживать HTTP-запросы.
        yield
    finally:
        try:
            if logger is not None:
                await logger.aclose(timeout=5.0)
        finally:
            # Закрываем клиент даже при ошибке остановки логирования.
            await app.requests_client.close()


app = FastAPI(
    title="Boost Achievements",
    description="Сервис ачивок модуля Boost",
    lifespan=lifespan,
    version=settings.VERSION,
)

# Существующий контекст запроса подключается без изменений.
app.add_middleware(SessionContextMiddleware)

# Регистрируем служебные маршруты, каталог и операции выдачи.
# Отдельных маршрутов приёма и загрузки файлов нет.
app.include_router(info_router)
app.include_router(achievements_router)
app.include_router(awards_router)

# Документация строится после регистрации всех маршрутов.
setup_openapi_docs(app)
register_exception_handlers(app)

# Сохраняем существующее преобразование настройки CORS.
origins = settings.ALLOWED_HOSTS.split()

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
