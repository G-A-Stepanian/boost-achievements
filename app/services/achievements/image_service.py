"""Передача изображений в Storage Планки без собственного файлового хранилища."""

from uuid import UUID

import httpx
from fastapi import Request, UploadFile

from app.config import settings
from app.exceptions.main_exceptions import BadRequestException, FailedDependencyException
from app.libs.auth.token import token_info

MAX_IMAGE_SIZE = 2 * 1024 * 1024
ALLOWED_TYPES = {"image/png", "image/jpeg", "image/svg+xml"}
ACHIEVEMENT_IMAGE_TYPE = "boost_achievement_image"


def _get_request_context(request: Request) -> tuple[UUID, str]:
    if not settings.AUTH_ENABLED:
        raise FailedDependencyException(message="Для загрузки файлов необходима авторизация")

    project_id = token_info(request).project_id
    if not isinstance(project_id, UUID):
        project_id = UUID(str(project_id))

    authorization = request.headers.get("authorization")
    if not authorization:
        raise BadRequestException(message="Отсутствует токен авторизации")

    return project_id, authorization


async def upload_image(
    request: Request,
    file: UploadFile,
    achievement_id: UUID | None = None,
) -> dict[str, str]:
    if file.content_type not in ALLOWED_TYPES:
        raise BadRequestException(message="Допустимы PNG, JPG или SVG")

    content = await file.read(MAX_IMAGE_SIZE + 1)
    if not content or len(content) > MAX_IMAGE_SIZE:
        raise BadRequestException(message="Размер изображения должен быть от 1 байта до 2 МБ")

    project_id, authorization = _get_request_context(request)

    headers = {
        "Project-ID": str(project_id),
        "Authorization": authorization,
    }

    data = {
        "access_level": "public",
        "file_type": ACHIEVEMENT_IMAGE_TYPE,
    }

    if achievement_id is not None:
        data["file_object"] = str(achievement_id)

    files = {
        "file": (
            file.filename or "achievement-image",
            content,
            file.content_type,
        )
    }

    try:
        response = await request.app.requests_client.post(
            f"{settings.STORAGE_API_URL.rstrip('/')}/file",
            data=data,
            files=files,
            headers=headers,
            timeout=settings.UHTTP_TIMEOUT,
        )
    except httpx.HTTPError as exc:
        raise FailedDependencyException(message="Сервис хранения файлов недоступен") from exc

    if response.status_code != 201:
        raise FailedDependencyException(
            message=f"Storage отклонил загрузку (HTTP {response.status_code})"
        )

    try:
        metadata = response.json()["data"][0]
        file_id = metadata["id"]
        download_link = metadata["download_link"]

        if not isinstance(file_id, str) or not file_id:
            raise ValueError("Некорректный идентификатор файла")
        if not isinstance(download_link, str) or not download_link:
            raise ValueError("Некорректная ссылка на изображение")
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        raise FailedDependencyException(message="Storage не вернул ссылку на изображение") from exc

    return {
        "file_id": file_id,
        "download_link": download_link,
    }
