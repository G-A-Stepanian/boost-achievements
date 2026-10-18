from typing import List
from uuid import UUID

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    ENVIRONMENT: str = "local"
    SERVICE_NAME: str = "boost-achievements"

    SERVICE_REGISTRY_URL: str
    # Учётные данные HTTP Basic Auth для шлюза Registry (только в .env).
    REGISTRY_BASIC_AUTH_USER: str = ""
    REGISTRY_BASIC_AUTH_PASSWORD: str = ""
    USER_PROFILES_API_URL: str
    CORPORATION_API_URL: str
    STORAGE_API_URL: str = "https://storage.skroy.ru"

    # Настройки http-клиента
    UHTTP_TIMEOUT: float = 20
    UHTTP_RESOLVE_IP: bool = False
    UHTTP_LOG_DNS: bool = False
    UHTTP_LOG_RESPONSE: bool = False
    UHTTP_VERIFY_SSL: bool = False

    # Настройки nestorlog
    NLOG_ENABLED: bool = True
    NLOG_LEVELS: List[str] = ["DEBUG", "INFO", "ERROR"]
    NLOG_HANDLER: str = "stdout"
    NLOG_MAX_BYTES: int = 2048
    NLOG_TIME_PRECISION: str = "milliseconds"
    NLOG_ASYNC_SEND: bool = True
    NLOG_FILE_PATH: str = "/var/log/service/logs.json"

    # Настройки авторизации
    AUTH_PATH: str = "/config/auth.yml"
    AUTH_ENABLED: bool = False

    # Тестовый контекст используется только локально при отключённой авторизации.
    LOCAL_TEST_PROJECT_ID: UUID | None = None
    LOCAL_TEST_ACCOUNT_ID: UUID | None = None

    JWT_ALGORITHM: str = "RS256"
    ACCESS_TOKEN_PUBLIC_KEY: str = ""

    ALLOWED_HOSTS: str = "http://127.0.0.1 http://localhost"
    VERSION: str = "0.1.0"

    model_config = SettingsConfigDict(env_file=".env")


settings = Settings()
