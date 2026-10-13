from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class CorporationModel(BaseModel):
    model_config = ConfigDict(extra="allow")


class Contact(CorporationModel):
    title: str | None = None
    value: str | None = None


class Organization(CorporationModel):
    organization_id: UUID
    organization_type: str | None = None
    title: str | None = None
    tin: str | None = None
    country: str | None = None
    name_legal_full: dict[str, Any] | None = None
    name_legal_short: dict[str, Any] | None = None
    address_legal: str | None = None
    address_mailing: str | None = None
    contact_website: list[Contact] | None = None
    contact_phone: list[Contact] | None = None
    contact_email: list[Contact] | None = None
    additional_info: dict[str, Any] | None = None


class ProfileData(CorporationModel):
    profile_id: UUID | None = None
    first_name: str | None = None
    last_name: str | None = None
    middle_name: str | None = None
    birth_date: str | None = None
    sex: str | None = None
    profile_type: str | None = None
    contact_phone: list[Contact] | None = None
    contact_email: list[Contact] | None = None
    photo_main: str | None = None
    photo_small: str | None = None


class OrganizationData(CorporationModel):
    organization_id: UUID | None = None
    title: str | None = None
    address_legal: str | None = None


class SpecialtyData(CorporationModel):
    specialty_id: UUID | None = None
    specialty_type: str | None = None
    specialty_code: str | None = None
    title: str | None = None
    description: str | None = None
    weight: float | None = None


class Employee(CorporationModel):
    link_id: UUID | None = None
    link_weight: float | None = None
    organization_id: UUID | None = None
    profile_id: UUID | None = None
    profile_data: ProfileData | None = None
    organization_data: list[OrganizationData] = Field(default_factory=list)
    specialty_data: list[SpecialtyData] = Field(default_factory=list)
