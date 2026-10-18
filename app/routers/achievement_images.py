"""Загрузка изображений достижений через файловый сервис Планки."""

from fastapi import APIRouter, File, Request, UploadFile, status
from pydantic import BaseModel

from app.libs.auth import validate_permissions
from app.services.achievements.image_service import upload_image

router = APIRouter(prefix="/achievement-images", tags=["Achievement images"])


class ImageUploadResponse(BaseModel):
    file_id: str
    download_link: str


@router.post("", response_model=ImageUploadResponse, status_code=status.HTTP_201_CREATED)
@validate_permissions
async def upload_achievement_image(request: Request, file: UploadFile = File(...)) -> ImageUploadResponse:
    result = await upload_image(request, file)
    return ImageUploadResponse(**result)
