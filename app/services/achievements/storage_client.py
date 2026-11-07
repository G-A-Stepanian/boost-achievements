"""Клиент загрузки изображений ачивок в файловое хранилище.

Основной сценарий:
1. Передать файл в POST /file.
2. Получить идентификатор файла и download_link.
3. Вернуть их вызывающему сервису для последующей записи в Registry.

Модуль не сохраняет ачивку, не повторяет запросы автоматически
и не получает ссылку дополнительным запросом метаданных.

Проверка содержимого изображения выполняется вызывающим слоем.
Этот клиент отвечает только за транспорт и контракт ответа Storage.
"""

from dataclasses import dataclass
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import Request

from app.libs.auth.jwt_helpers import get_token_from_request


@dataclass(frozen=True)
class UploadedAchievementImage:
    """Результат успешной загрузки изображения.

    Атрибуты:
        file_id:
            Идентификатор созданного файла. Нужен в том числе
            для возможного компенсационного удаления.
        download_link:
            Ссылка, полученная непосредственно от Storage.
            Клиент не конструирует и не изменяет эту ссылку.
    """

    file_id: UUID
    download_link: str


class StorageUploadError(Exception):
    """Безопасное описание ошибки загрузки.

    В исключение намеренно не включаются:
    - пользовательский токен;
    - содержимое файла;
    - тело ответа Storage;
    - ссылка на скачивание.

    Атрибуты:
        code:
            Машиночитаемый код для последующего преобразования
            в стандартную ошибку API.
        outcome_unknown:
            Признак того, что наличие созданного файла неизвестно.
            В этом случае нельзя автоматически повторять загрузку.
        file_id:
            Известный идентификатор файла, если Storage успел
            вернуть его, но дальнейшая проверка ответа не прошла.
        upstream_status:
            HTTP-статус Storage, если ответ был получен.
    """

    def __init__(
        self,
        code: str,
        *,
        outcome_unknown: bool = False,
        file_id: UUID | None = None,
        upstream_status: int | None = None,
    ) -> None:
        self.code = code
        self.outcome_unknown = outcome_unknown
        self.file_id = file_id
        self.upstream_status = upstream_status

        # Текст исключения содержит только безопасный код.
        super().__init__(code)


class AchievementStorageClient:
    """Загружает файл от имени пользователя без автоматических повторов.

    Аргументы:
        base_url:
            Адрес Storage. Передаётся явно, чтобы не добавлять
            скрытые настройки и не зашивать адрес стенда в код.
        client:
            Внешний httpx.AsyncClient для повторного использования
            соединений либо тестирования через MockTransport.
            Его закрытием управляет вызывающая сторона.
        timeout:
            Таймаут сетевых операций в секундах.
    """

    def __init__(
        self,
        base_url: str,
        *,
        client: httpx.AsyncClient | None = None,
        timeout: float = 30.0,
    ) -> None:
        parsed = urlsplit(base_url)

        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "Адрес Storage должен быть HTTP(S)-адресом "
                "без учётных данных, query и fragment"
            )

        if timeout <= 0:
            raise ValueError("Таймаут Storage должен быть больше нуля")

        self.base_url = base_url.rstrip("/")
        self.client = client
        self.timeout = timeout

    @staticmethod
    def _headers(
        request: Request,
        project_id: UUID,
    ) -> dict[str, str]:
        """Подготовить только разрешённые исходящие заголовки.

        Токен извлекается существующей функцией backend.
        Проект передаётся из уже проверенного контекста операции.
        Произвольные входящие заголовки в Storage не копируются.
        """

        token = get_token_from_request(request)

        headers = {
            "Authorization": f"Bearer {token}",
            "Project-ID": str(project_id),
        }

        # Передаём корреляцию из серверного контекста запроса,
        # если SessionContextMiddleware уже её установил.
        session_id = getattr(request.state, "session_id", None)
        if session_id is not None:
            headers["X-Session-ID"] = str(session_id)

        return headers

    @staticmethod
    def _parse_response(
        response: httpx.Response,
    ) -> UploadedAchievementImage:
        """Проверить статус, конверт, идентификатор и ссылку.

        Неуспешный ответ 4xx, кроме Request Timeout, считается
        подтверждённым отказом. Серверные, промежуточные
        и неожиданные ответы трактуются консервативно:
        файл мог быть создан, но корректный ответ не получен.
        """

        if response.status_code != 201:
            confirmed_rejection = (
                400 <= response.status_code < 500
                and response.status_code != 408
            )

            raise StorageUploadError(
                (
                    "STORAGE_UPLOAD_REJECTED"
                    if confirmed_rejection
                    else "STORAGE_UPLOAD_OUTCOME_UNKNOWN"
                ),
                outcome_unknown=not confirmed_rejection,
                upstream_status=response.status_code,
            )

        try:
            payload = response.json()
        except ValueError:
            raise StorageUploadError(
                "STORAGE_INVALID_UPLOAD_RESPONSE",
                outcome_unknown=True,
                upstream_status=201,
            ) from None

        data = payload.get("data") if isinstance(payload, dict) else None

        # Отправлен один файл: ожидаем ровно одну запись результата.
        if (
            not isinstance(data, list)
            or len(data) != 1
            or not isinstance(data[0], dict)
        ):
            raise StorageUploadError(
                "STORAGE_INVALID_UPLOAD_RESPONSE",
                outcome_unknown=True,
                upstream_status=201,
            )

        item = data[0]
        raw_file_id = item.get("id")

        try:
            if not isinstance(raw_file_id, str):
                raise ValueError("Некорректный тип идентификатора")

            file_id = UUID(raw_file_id)
        except ValueError:
            raise StorageUploadError(
                "STORAGE_INVALID_UPLOAD_RESPONSE",
                outcome_unknown=True,
                upstream_status=201,
            ) from None

        download_link = item.get("download_link")

        if (
            not isinstance(download_link, str)
            or not download_link.strip()
        ):
            # Файл уже имеет известный ID. Вызывающий слой сможет
            # выполнить компенсацию, не повторяя загрузку.
            raise StorageUploadError(
                "STORAGE_DOWNLOAD_LINK_MISSING",
                file_id=file_id,
                upstream_status=201,
            )

        try:
            parsed = urlsplit(download_link)
            valid_link = (
                download_link == download_link.strip()
                and not any(char.isspace() for char in download_link)
                and parsed.scheme in {"http", "https"}
                and bool(parsed.hostname)
                and parsed.username is None
                and parsed.password is None
            )

            # Обращение к port дополнительно проверяет корректность
            # порта, если он присутствует в URL.
            parsed.port
        except ValueError:
            valid_link = False

        if not valid_link:
            raise StorageUploadError(
                "STORAGE_DOWNLOAD_LINK_INVALID",
                file_id=file_id,
                upstream_status=201,
            )

        return UploadedAchievementImage(
            file_id=file_id,
            download_link=download_link,
        )

    async def upload(
        self,
        request: Request,
        *,
        project_id: UUID,
        content: bytes,
        content_type: str,
    ) -> UploadedAchievementImage:
        """Загрузить предварительно проверенное изображение.

        Аргументы:
            request:
                Запрос с пользовательским Bearer-токеном.
            project_id:
                Проект из проверенного контекста операции.
            content:
                Предварительно проверенные байты изображения.
            content_type:
                MIME-тип, определённый проверкой содержимого,
                а не только входящим заголовком браузера.

        Файл передаётся с техническим именем. Исходное имя пользователя
        не требуется для загрузки и не передаётся во внешний сервис.
        Уровень corporate используется для корпоративного сценария.

        Метод не выполняет автоматические повторы. При отмене задачи
        CancelledError распространяется вызывающему слою: именно он
        должен отметить операцию как имеющую неизвестный результат.
        """

        if not content:
            raise ValueError("Нельзя загрузить пустое изображение")

        if not content_type:
            raise ValueError("Не указан MIME-тип изображения")

        headers = self._headers(request, project_id)

        if self.client is not None:
            return await self._upload(
                self.client,
                headers=headers,
                content=content,
                content_type=content_type,
            )

        # До подключения общего lifespan клиент создаётся на вызов
        # и гарантированно закрывается после выполнения запроса.
        async with httpx.AsyncClient(
            timeout=self.timeout,
            follow_redirects=False,
        ) as client:
            return await self._upload(
                client,
                headers=headers,
                content=content,
                content_type=content_type,
            )

    async def _upload(
        self,
        client: httpx.AsyncClient,
        *,
        headers: dict[str, str],
        content: bytes,
        content_type: str,
    ) -> UploadedAchievementImage:
        """Выполнить один multipart-запрос без журналирования тела.

        Redirect отключён явно: пользовательский токен нельзя
        автоматически отправлять по адресу перенаправления.
        Content-Type multipart формирует httpx вместе с boundary.
        """

        try:
            response = await client.post(
                f"{self.base_url}/file",
                headers=headers,
                data={"access_level": "corporate"},
                files={
                    "file": (
                        "achievement-image",
                        content,
                        content_type,
                    ),
                },
                timeout=self.timeout,
                follow_redirects=False,
            )
        except httpx.RequestError:
            # Не включаем str(exc): оно может содержать детали
            # запроса. Консервативно считаем результат неизвестным.
            raise StorageUploadError(
                "STORAGE_UPLOAD_OUTCOME_UNKNOWN",
                outcome_unknown=True,
            ) from None

        return self._parse_response(response)
