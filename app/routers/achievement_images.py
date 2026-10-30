"""Загрузка изображений достижений через файловый сервис Планки.

Роутер отвечает за HTTP-контракт:
принимает файл, вызывает прикладной сервис и формирует
стандартный ответ API.

Логика загрузки, проверки файла и обращения к Storage
остаётся в существующем сервисе upload_image.
"""

from fastapi import APIRouter, File, Request, UploadFile, status

from app.libs.auth import validate_permissions
from app.libs.nestorlog import nlog
from app.schemas.achievement_image import (
    ImageUploadData,
    ImageUploadResponse,
)
from app.schemas.base.response_schemas import (
    ResponseDetail,
    ResponseInfo,
)
from app.services.achievements.image_service import upload_image


router = APIRouter(
    prefix="/achievement-images",
    tags=["Achievement images"],
)


@router.post(
    "",
    response_model=ImageUploadResponse,
    response_model_exclude_none=True,
    status_code=status.HTTP_201_CREATED,
)
@nlog(
    level="INFO",
    exclude=["file"],
)
@validate_permissions
async def upload_achievement_image(
    request: Request,
    file: UploadFile = File(...),
) -> ImageUploadResponse:
    """Загрузить изображение и вернуть результат в стандартном конверте.

    Имя функции и способ подключения validate_permissions сохраняем.
    Это важно, поскольку декоратор без явного имени права использует
    имя декорируемой функции.

    Файл исключён из журналирования: в лог попадают метаданные вызова,
    но не содержимое загруженного изображения.

    Исключения сервиса здесь не перехватываем:
    сохраняем существующий механизм их обработки приложением.
    """

    # Используем существующий сервис без изменения его аргументов.
    # Проверки изображения и сетевой запрос остаются на прежнем месте.
    result = await upload_image(request, file)

    # Проверяем структуру результата перед формированием ответа.
    # Два обязательных поля сохраняют прежние имена и типы.
    image_data = ImageUploadData.model_validate(result)

    # Даже для одного файла data остаётся списком:
    # это соответствует используемой базовой схеме SuccessfulResponse.
    #
    # Версия API заполняется самой моделью ResponseInfo.
    # Указываем только количество возвращаемых элементов.
    return ImageUploadResponse(
        detail=ResponseDetail(
            code="OK",
            message="Изображение достижения успешно загружено",
        ),
        data=[image_data],
        info=ResponseInfo(count=1),
    )
