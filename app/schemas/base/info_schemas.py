from pydantic import BaseModel

from app.config import settings


class Info(BaseModel):
    service: str = settings.SERVICE_NAME
    version: str = settings.VERSION
    environment: str = settings.ENVIRONMENT


class Health(BaseModel):
    status: str = "ok"
    service: str = settings.SERVICE_NAME
    version: str = settings.VERSION
