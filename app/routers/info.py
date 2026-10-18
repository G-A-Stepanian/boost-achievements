from fastapi import APIRouter

from app.schemas.base.info_schemas import Health, Info

router = APIRouter(tags=["Service"])


@router.get("/health", response_model=Health, summary="Проверить состояние сервиса")
async def get_health() -> Health:
    return Health()


@router.get("/info", response_model=Info, summary="Получить информацию о сервисе", include_in_schema=False)
async def get_info() -> Info:
    return Info()
