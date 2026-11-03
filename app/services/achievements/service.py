"""Бизнес-логика каталога ачивок.

Сервис отвечает за чтение, создание, частичное обновление
и логическое удаление ачивок через Registry.

Контекст проекта и аккаунта определяется существующим механизмом
авторизации. Проверки принадлежности записей проекту сохраняются.

Изображение представлено готовой ссылкой внутри data.image_url.
Клиент предварительно загружает файл в файловое хранилище.
Этот модуль не принимает файлы, не загружает их и не выполняет
отдельную операцию прикрепления изображения.
"""

from uuid import UUID

from fastapi import Request

from app.config import settings
from app.exceptions.main_exceptions import NotFoundException
from app.exceptions.sub_exceptions.failed_dependency_exceptions import (
    IncorrectFormatInRegistryException,
)
from app.libs.auth.token import token_info
from app.schemas.achievement import (
    Achievement,
    AchievementCreate,
    AchievementCreateRequest,
    AchievementList,
    AchievementPatch,
)
from app.schemas.base.token_schemas import TokenInfo
from app.services.registry.achievement_client import (
    AchievementRegistryClient,
    achievement_registry_client,
)


class AchievementService:
    """Сервис операций над каталогом ачивок.

    Работает через переданный клиент Registry либо через общий
    экземпляр клиента приложения.

    Разделяет обязанности:
    - HTTP-обработчики занимаются маршрутизацией и конвертом ответа;
    - этот класс выполняет существующие бизнес-проверки;
    - клиент Registry выполняет обращения к реестру.

    Файловое хранилище не является зависимостью этого класса.
    Ссылка на изображение передаётся как часть обычных данных ачивки.
    """

    def __init__(
        self,
        registry_client: AchievementRegistryClient | None = None,
    ):
        """Инициализировать сервис клиентом Registry.

        Аргументы:
            registry_client:
                Клиент реестра. При отсутствии используется общий
                экземпляр achievement_registry_client.

        Передача клиента позволяет изолировать обращения к Registry
        при тестировании без изменения бизнес-логики сервиса.
        """
        self.registry_client = (
            registry_client or achievement_registry_client
        )

    # staticmethod означает, что метод не использует состояние
    # экземпляра. Существующие правила получения контекста
    # авторизации и ограничения локального режима не изменяются.
    @staticmethod
    def _token_context(request: Request) -> TokenInfo:
        """Получить контекст проекта и аккаунта для операции.

        При включённой авторизации используется существующая
        функция token_info.

        При отключённой авторизации допускается только local-режим
        с явно настроенным LOCAL_TEST_PROJECT_ID.

        Аргументы:
            request:
                HTTP-запрос с данными контекста авторизации.

        Возвращает:
            Контекст проекта и аккаунта.

        Исключения:
            RuntimeError:
                Авторизация отключена вне local-режима либо
                не настроен обязательный локальный проект.
        """
        if settings.AUTH_ENABLED:
            return token_info(request)

        if settings.ENVIRONMENT.lower() != "local":
            raise RuntimeError(
                "Отключать авторизацию разрешено только "
                "в локальном окружении"
            )

        if settings.LOCAL_TEST_PROJECT_ID is None:
            raise RuntimeError(
                "Укажите LOCAL_TEST_PROJECT_ID в локальном .env"
            )

        return TokenInfo(
            project_id=settings.LOCAL_TEST_PROJECT_ID,
            account_id=settings.LOCAL_TEST_ACCOUNT_ID,
        )

    # staticmethod позволяет проверять переданную ачивку
    # без обращения к состоянию экземпляра сервиса.
    @staticmethod
    def _is_hidden(achievement: Achievement) -> bool:
        """Проверить технический признак логического удаления.

        Скрытой считается запись с meta.status == "inactive".
        Поддерживаются метаданные в виде словаря и модели.

        Бизнес-поле data.status не участвует в этой проверке:
        его значение не подменяет технический статус записи.
        """
        meta = achievement.meta

        if isinstance(meta, dict):
            return meta.get("status") == "inactive"

        return getattr(meta, "status", None) == "inactive"

    # classmethod получает класс через cls и использует его
    # проверку _is_hidden. Состояние экземпляра не требуется.
    @classmethod
    def _require_visible(cls, achievement: Achievement) -> None:
        """Отклонить обычную операцию над скрытой ачивкой.

        Аргументы:
            achievement:
                Запись, полученная из Registry.

        Исключения:
            NotFoundException:
                Ачивка имеет технический статус inactive.
        """
        if cls._is_hidden(achievement):
            raise NotFoundException(
                code="ACHIEVEMENT_NOT_FOUND",
                message="Ачивка не найдена",
            )

    async def list(
        self,
        request: Request,
        *,
        limit: int | None = None,
        offset: int | None = None,
        search: str | None = None,
        ordering: str | None = None,
        object_code: str | None = None,
    ) -> AchievementList:
        """Получить каталог через существующий клиент Registry.

        Аргументы:
            request:
                HTTP-запрос с контекстом авторизации.
            limit:
                Ограничение количества записей.
            offset:
                Смещение для пагинации.
            search:
                Поисковое выражение.
            ordering:
                Порядок сортировки.
            object_code:
                Код объекта для фильтрации.

        Возвращает:
            Результат клиента Registry со списком и пагинацией.

        Проект и аккаунт берутся из контекста, а не из произвольных
        полей пользовательского тела запроса.
        """
        context = self._token_context(request)

        return await self.registry_client.list(
            request,
            project_id=context.project_id,
            account_id=context.account_id,
            limit=limit,
            offset=offset,
            search=search,
            ordering=ordering,
            object_code=object_code,
        )

    async def get(
        self,
        request: Request,
        achievement_id: UUID,
    ) -> Achievement:
        """Получить доступную ачивку текущего проекта.

        Аргументы:
            request:
                HTTP-запрос с контекстом авторизации.
            achievement_id:
                UUID запрашиваемой ачивки.

        Возвращает:
            Запись, принадлежащую текущему проекту и не скрытую
            техническим статусом inactive.

        Исключения:
            NotFoundException:
                Запись относится к другому проекту либо скрыта.
        """
        context = self._token_context(request)

        achievement = await self.registry_client.get(
            request,
            achievement_id,
        )

        if achievement.project_id != context.project_id:
            raise NotFoundException(
                code="ACHIEVEMENT_NOT_FOUND",
                message="Ачивка не найдена в проекте",
            )

        self._require_visible(achievement)
        return achievement

    async def create(
        self,
        request: Request,
        payload: AchievementCreateRequest,
    ) -> Achievement:
        """Создать ачивку, передав её поля в Registry.

        Аргументы:
            request:
                HTTP-запрос с контекстом авторизации.
            payload:
                Данные создания, включая готовую ссылку
                в data.image_url, если клиент её передал.

        Возвращает:
            Созданную запись из Registry.

        Проект и аккаунт заполняются из существующего контекста.
        Поля запроса сериализуются с exclude_none=True,
        как и до удаления файловой интеграции.

        Ссылка сохраняется в составе data. Метод не загружает файл,
        не скачивает изображение по URL и не обращается к Storage.
        """
        context = self._token_context(request)

        registry_payload = AchievementCreate(
            project_id=context.project_id,
            account_id=context.account_id,
            **payload.model_dump(exclude_none=True),
        )

        return await self.registry_client.create(
            request,
            registry_payload,
        )

    async def patch(
        self,
        request: Request,
        achievement_id: UUID,
        payload: AchievementPatch,
    ) -> Achievement:
        """Частично обновить доступную ачивку текущего проекта.

        Аргументы:
            request:
                HTTP-запрос с контекстом авторизации.
            achievement_id:
                UUID изменяемой ачивки.
            payload:
                Изменяемые поля. Для замены изображения клиент
                передаёт новую ссылку в data.image_url.

        Возвращает:
            Обновлённую запись из Registry.

        Перед обновлением проверяются проект и доступность записи.
        Словари data и meta объединяются на верхнем уровне:
        переданные ключи заменяют одноимённые существующие,
        остальные ключи сохраняются.

        Обновление одной ссылки не стирает другие поля data.
        Правила обработки None остаются прежними.
        """
        context = self._token_context(request)

        current = await self.registry_client.get(
            request,
            achievement_id,
        )

        if current.project_id != context.project_id:
            raise NotFoundException(
                code="ACHIEVEMENT_NOT_FOUND",
                message="Ачивка не найдена в проекте",
            )

        self._require_visible(current)

        updates = payload.model_dump(exclude_none=True)

        # Сохраняем существующие поля data, заменяя только ключи,
        # переданные клиентом. Это относится и к data.image_url.
        if payload.data is not None:
            updates["data"] = {
                **(current.data or {}),
                **payload.data,
            }

        # Метаданные могут быть представлены моделью или словарём.
        # Поддерживаем оба варианта и сохраняем прежнее объединение.
        if payload.meta is not None:
            current_meta = current.meta

            if hasattr(current_meta, "model_dump"):
                original_meta = current_meta.model_dump(
                    exclude_none=True
                )
            else:
                original_meta = current_meta or {}

            updates["meta"] = {
                **original_meta,
                **payload.meta,
            }

        patch_payload = AchievementPatch.model_validate(updates)

        return await self.registry_client.patch(
            request,
            achievement_id,
            patch_payload,
        )

    async def delete(
        self,
        request: Request,
        achievement_id: UUID,
    ) -> None:
        """Логически удалить ачивку без уничтожения её данных.

        Аргументы:
            request:
                HTTP-запрос с контекстом авторизации.
            achievement_id:
                UUID удаляемой ачивки.

        Метод устанавливает meta.status = "inactive".
        Остальные метаданные и содержимое data сохраняются.
        Обращений к файловому хранилищу метод не выполняет.

        Повторное удаление уже скрытой записи не отправляет
        дополнительное обновление в Registry.

        Исключения:
            NotFoundException:
                Запись относится к другому проекту.
            IncorrectFormatInRegistryException:
                Registry вернул другой объект либо не подтвердил
                деактивацию нужной записи в нужном проекте.
        """
        context = self._token_context(request)

        current = await self.registry_client.get(
            request,
            achievement_id,
        )

        # Проверяем проект до обработки повторного удаления,
        # чтобы скрытая запись другого проекта не считалась доступной.
        if current.project_id != context.project_id:
            raise NotFoundException(
                code="ACHIEVEMENT_NOT_FOUND",
                message="Ачивка не найдена в проекте",
            )

        if current.id != achievement_id:
            raise IncorrectFormatInRegistryException()

        # Сохраняем существующее идемпотентное поведение:
        # повторное удаление не вызывает ещё один PATCH.
        if self._is_hidden(current):
            return

        # Сохраняем flags, internal_id и другие существующие
        # метаданные, изменяя только технический статус.
        if hasattr(current.meta, "model_dump"):
            original_meta = current.meta.model_dump(
                exclude_none=True
            )
        else:
            original_meta = dict(current.meta or {})

        updated = await self.registry_client.patch(
            request,
            achievement_id,
            AchievementPatch(
                meta={**original_meta, "status": "inactive"},
            ),
        )

        # Успех подтверждается только ответом о нужной записи
        # текущего проекта с техническим статусом inactive.
        if (
            updated.id != achievement_id
            or updated.project_id != context.project_id
            or not self._is_hidden(updated)
        ):
            raise IncorrectFormatInRegistryException()


# Общий экземпляр используется существующими HTTP-обработчиками.
# Конструктор по-прежнему допускает отдельный клиент для тестов.
achievement_service = AchievementService()
