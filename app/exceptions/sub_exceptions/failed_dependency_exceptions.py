"""Исключения взаимодействия с зависимыми компонентами.

Для Registry различаются:
- ошибка ответа или взаимодействия: 424;
- недоступность: 503;
- таймаут: 504.

Все три категории используют прикладной код REGISTRY_ERROR.
Сырые ответы Registry не включаются в публичные сообщения.
"""

from app.exceptions.main_exceptions import (
    FailedDependencyException,
    GatewayTimeoutException,
    ServiceUnavailableException,
)


class RegistryInteractionException(FailedDependencyException):
    """Registry вернул ошибочный или неожиданный HTTP-ответ."""

    def __init__(
        self,
        registry_error: str | None = None,
        *,
        upstream_status: int | None = None,
    ):
        # Аргумент сохраняется для совместимости существующих вызовов.
        # Его содержимое не переносится в публичное сообщение:
        # там могут находиться тело ответа, адрес или другие детали.
        _ = registry_error

        # Числовой статус предназначен для внутренней диагностики.
        # Существующий обработчик ошибок его не сериализует.
        self.upstream_status = upstream_status

        super().__init__(
            code="REGISTRY_ERROR",
            message="Ошибка при взаимодействии с реестром",
        )


class IncorrectFormatInRegistryException(FailedDependencyException):
    """Успешный ответ Registry нарушает ожидаемый контракт."""

    def __init__(self):
        super().__init__(
            code="REGISTRY_ERROR",
            message="Ошибка при взаимодействии с реестром",
        )


class RegistryUnavailableException(ServiceUnavailableException):
    """Соединение с Registry недоступно или нарушено."""

    def __init__(
        self,
        *,
        upstream_status: int | None = None,
    ):
        self.upstream_status = upstream_status

        super().__init__(
            code="REGISTRY_ERROR",
            message="Сервис реестров недоступен",
        )


class RegistryTimeoutException(GatewayTimeoutException):
    """Истёк таймаут обращения к Registry."""

    def __init__(
        self,
        *,
        upstream_status: int | None = None,
    ):
        self.upstream_status = upstream_status

        super().__init__(
            code="REGISTRY_ERROR",
            message="Истёк таймаут обращения к сервису реестров",
        )


class IncorrectFormatInServiceException(FailedDependencyException):
    """Существующая ошибка формата другого внешнего сервиса."""

    def __init__(self):
        super().__init__(
            code="SERVICE_ERROR",
            message="Ошибка при взаимодействии с внешним сервисом",
        )


class ServiceInteractionException(FailedDependencyException):
    """Существующая ошибка другого внешнего сервиса.

    Переработка клиентов Corporation и Центра пользователей
    не входит в текущий этап.
    """

    def __init__(self, service_error: str = None):
        super().__init__(
            code="SERVICE_ERROR",
            message="Сервис вернул ошибку: " + service_error,
        )


class FailedLinkingException(FailedDependencyException):
    """Существующая ошибка создания связи."""

    def __init__(self, link_type: str = None):
        super().__init__(
            code="FAILED_LINKING",
            message=f"Ошибка создания связи {link_type}",
        )
