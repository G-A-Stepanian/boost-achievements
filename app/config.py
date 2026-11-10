"""Настройки приложения BOOST.

Основные интеграции сервиса:
- Registry;
- пользовательский контекст и авторизация;
- Corporation.

Изображения передаются в данных ачивки готовой ссылкой.
Настройка STORAGE_API_URL временно сохраняется для совместимости
с существующими dotenv-файлами и не должна использоваться
для загрузки изображений после завершения текущего этапа.
"""

from typing import List
from uuid import UUID

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Загрузить настройки из окружения и локального dotenv.

    Существующие имена полей и значения по умолчанию сохраняются.
    Неизвестные настройки не разрешаются глобально ради
    совместимости с одной устаревшей переменной.
    """

    ENVIRONMENT: str = "local"
    SERVICE_NAME: str = "boost-achievements"

    SERVICE_REGISTRY_URL: str

    # Учётные данные HTTP Basic Auth для шлюза Registry.
    # Реальные значения задаются в рабочем окружении.
    REGISTRY_BASIC_AUTH_USER: str = ""
    REGISTRY_BASIC_AUTH_PASSWORD: str = ""

    USER_PROFILES_API_URL: str
    CORPORATION_API_URL: str

    # Устаревшее поле: сохраняется только для совместимости
    # с существующими .env. После удаления файловой реализации
    # прикладной код BOOST не должен обращаться к этой настройке.
    STORAGE_API_URL: str = "https://storage.skroy.ru"

    # Настройки общего HTTP-клиента.
    UHTTP_TIMEOUT: float = 20
    UHTTP_RESOLVE_IP: bool = False
    UHTTP_LOG_DNS: bool = False
    UHTTP_LOG_RESPONSE: bool = False
    UHTTP_VERIFY_SSL: bool = False

    # Настройки существующей библиотеки журналирования.
    NLOG_ENABLED: bool = True
    NLOG_LEVELS: List[str] = ["DEBUG", "INFO", "ERROR"]
    NLOG_HANDLER: str = "stdout"
    NLOG_MAX_BYTES: int = 2048
    NLOG_TIME_PRECISION: str = "milliseconds"
    NLOG_ASYNC_SEND: bool = True
    NLOG_FILE_PATH: str = "/var/log/service/logs.json"

    # Настройки авторизации.
    AUTH_PATH: str = "/config/auth.yml"
    AUTH_ENABLED: bool = False

    # Тестовый контекст используется только локально
    # при явно отключённой авторизации.
    LOCAL_TEST_PROJECT_ID: UUID | None = None
    LOCAL_TEST_ACCOUNT_ID: UUID | None = None

    JWT_ALGORITHM: str = "RS256"
    ACCESS_TOKEN_PUBLIC_KEY: str = ""

    ALLOWED_HOSTS: str = "http://127.0.0.1 http://localhost"
    VERSION: str = "0.1.0"

    model_config = SettingsConfigDict(
        env_file=".env",
    )


# Общий объект сохраняет прежний интерфейс импорта.
settings = Settings()
