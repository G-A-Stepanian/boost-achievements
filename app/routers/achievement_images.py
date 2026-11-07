"""Создание и изменение ачивок с загрузкой изображения.

Существующие JSON-маршруты не изменяются.

Multipart-запрос содержит:
- payload: JSON-строку с полями ачивки;
- file: изображение JPEG или PNG.

Проверка содержимого выполняется до вызова Storage.
Права совпадают с правами существующих операций каталога.
"""

from io import BytesIO
from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Request,
    UploadFile,
)
from PIL import Image, UnidentifiedImageError
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.dependencies.project_id import get_project_id
from app.exceptions.main_exceptions import (
    BadRequestException,
    ForbiddenException,
    ServiceException,
)
from app.exceptions.service_exceptions import (
    ACHIEVEMENT_CODE_MAP,
    ACHIEVEMENT_DEFAULT_EXCEPTION,
    ACHIEVEMENT_EXCEPTION_MAP,
)
from app.libs.auth import validate_permissions
from app.libs.exceptions import raise_from_code
from app.schemas.achievement import (
    AchievementCreateRequest,
    AchievementPatch,
)
from app.schemas.achievement_response_schemas import AchievementResponse
from app.schemas.base.response_schemas import ResponseDetail, ResponseInfo
from app.services.achievements.image_service import (
    AchievementImageSaveError,
    AchievementImageService,
)
from app.services.achievements.service import achievement_service
from app.services.achievements.storage_client import (
    AchievementStorageClient,
    StorageUploadError,
)


MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000

IMAGE_MIME_TYPES = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
}

ProjectIdHeader = Annotated[UUID, Depends(get_project_id)]

router = APIRouter(
    prefix="/achievements",
    tags=["Achievements"],
)


def get_image_service() -> AchievementImageService:
    """Создать зависимости без сетевого обращения.

    Файловая операция требует пользовательской авторизации.
    Локальный режим без авторизации для этих маршрутов запрещён.
    """

    if not settings.AUTH_ENABLED:
        raise ForbiddenException(
            message="Загрузка изображений требует авторизации",
        )

    storage_client = AchievementStorageClient(
        base_url=settings.STORAGE_API_URL,
    )

    return AchievementImageService(
        achievement_service=achievement_service,
        storage_client=storage_client,
    )


ImageServiceDependency = Annotated[
    AchievementImageService,
    Depends(get_image_service),
]


def validate_image_content(content: bytes) -> str:
    """Проверить формат, размеры и декодирование изображения.

    Возвращается MIME-тип по содержимому, а не по имени файла
    или заголовку браузера.

    Функция запускается в рабочем потоке, чтобы декодирование
    изображения не блокировало цикл обработки запросов.
    """

    if not content:
        raise BadRequestException(
            code="IMAGE_EMPTY",
            message="Передано пустое изображение",
        )

    if len(content) > MAX_IMAGE_BYTES:
        raise ServiceException(
            status_code=413,
            code="IMAGE_TOO_LARGE",
            message="Размер изображения превышает 5 МиБ",
        )

    try:
        with Image.open(BytesIO(content)) as image:
            image_format = image.format
            mime_type = IMAGE_MIME_TYPES.get(image_format)

            if mime_type is None:
                raise BadRequestException(
                    code="IMAGE_FORMAT_NOT_ALLOWED",
                    message="Разрешены только изображения JPEG и PNG",
                )

            width, height = image.size

            if (
                width <= 0
                or height <= 0
                or width * height > MAX_IMAGE_PIXELS
            ):
                raise BadRequestException(
                    code="IMAGE_DIMENSIONS_NOT_ALLOWED",
                    message="Недопустимые размеры изображения",
                )

            if getattr(image, "n_frames", 1) != 1:
                raise BadRequestException(
                    code="IMAGE_ANIMATION_NOT_ALLOWED",
                    message="Анимированные изображения не поддерживаются",
                )

            # Проверяем внутреннюю структуру файла.
            image.verify()

        # После verify изображение нужно открыть повторно.
        # load проверяет фактическое декодирование пикселей.
        with Image.open(BytesIO(content)) as image:
            image.load()

        return mime_type

    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        SyntaxError,
        EOFError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        raise BadRequestException(
            code="IMAGE_INVALID",
            message="Файл не является корректным изображением",
        ) from None


async def read_image(file: UploadFile) -> tuple[bytes, str]:
    """Прочитать ограниченный объём данных и закрыть файл.

    Ограничение действует на чтение файла приложением.
    Общий размер входящего HTTP-тела дополнительно ограничивается
    на уровне прокси или ASGI-инфраструктуры.
    """

    try:
        content = await file.read(MAX_IMAGE_BYTES + 1)
        mime_type = await run_in_threadpool(
            validate_image_content,
            content,
        )
        return content, mime_type
    finally:
        await file.close()


def parse_payload(
    raw: str,
    model: type[AchievementCreateRequest] | type[AchievementPatch],
) -> AchievementCreateRequest | AchievementPatch:
    """Разобрать JSON-строку без вывода пользовательских данных."""

    try:
        return model.model_validate_json(raw)
    except (ValidationError, ValueError):
        raise BadRequestException(
            code="ACHIEVEMENT_PAYLOAD_INVALID",
            message="Поле payload содержит некорректные данные ачивки",
        ) from None


def raise_image_error(exc: Exception) -> None:
    """Преобразовать ошибки без раскрытия токенов и внешних ответов."""

    if isinstance(exc, StorageUploadError):
        message = (
            "Результат загрузки неизвестен. "
            "Не повторяйте операцию автоматически"
            if exc.outcome_unknown
            else "Файловое хранилище не выполнило загрузку"
        )
        raise ServiceException(
            status_code=424,
            code="ACHIEVEMENT_IMAGE_UPLOAD_FAILED",
            message=message,
        ) from None

    if isinstance(exc, AchievementImageSaveError):
        raise ServiceException(
            status_code=424,
            code="ACHIEVEMENT_IMAGE_SAVE_FAILED",
            message=(
                "Изображение загружено, но сохранение ачивки "
                "не подтверждено. Не повторяйте операцию автоматически"
            ),
        ) from None

    # Ошибки проверки изображения и доступа уже имеют
    # стандартный формат detail с code и message.
    if isinstance(exc, ServiceException):
        raise exc

    raise_from_code(
        exc,
        ACHIEVEMENT_CODE_MAP,
        ACHIEVEMENT_DEFAULT_EXCEPTION,
        ACHIEVEMENT_EXCEPTION_MAP,
    )


@router.post(
    "/with-image",
    status_code=201,
    response_model=AchievementResponse,
    response_model_exclude_none=True,
    summary="Создать ачивку с изображением",
)
@validate_permissions("create_achievement")
async def create_achievement_with_image(
    request: Request,
    project_id: ProjectIdHeader,
    service: ImageServiceDependency,
    payload: str = Form(...),
    file: UploadFile = File(...),
) -> AchievementResponse:
    """Создать ачивку из multipart с JSON-строкой и изображением."""

    _ = project_id

    try:
        # Даже при ошибке JSON закрываем переданный файл.
        try:
            parsed = parse_payload(payload, AchievementCreateRequest)
        except Exception:
            await file.close()
            raise

        content, content_type = await read_image(file)

        result = await service.create(
            request,
            parsed,
            content=content,
            content_type=content_type,
        )
    except Exception as exc:
        raise_image_error(exc)

    return AchievementResponse(
        detail=ResponseDetail(
            code="OK",
            message="Ачивка успешно создана",
        ),
        data=[result],
        info=ResponseInfo(count=1),
    )


@router.patch(
    "/{achievement_id}/with-image",
    response_model=AchievementResponse,
    response_model_exclude_none=True,
    summary="Изменить ачивку с заменой изображения",
)
@validate_permissions("update_achievement")
async def update_achievement_with_image(
    request: Request,
    project_id: ProjectIdHeader,
    achievement_id: UUID,
    service: ImageServiceDependency,
    payload: str = Form(...),
    file: UploadFile = File(...),
) -> AchievementResponse:
    """Изменить ачивку, сохранив ссылку на новое изображение."""

    _ = project_id

    try:
        try:
            parsed = parse_payload(payload, AchievementPatch)
        except Exception:
            await file.close()
            raise

        content, content_type = await read_image(file)

        result = await service.patch(
            request,
            achievement_id,
            parsed,
            content=content,
            content_type=content_type,
        )
    except Exception as exc:
        raise_image_error(exc)

    return AchievementResponse(
        detail=ResponseDetail(
            code="OK",
            message="Ачивка обновлена",
        ),
        data=[result],
        info=ResponseInfo(count=1),
    )
