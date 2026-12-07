"""Pydantic v2 schemas for pharmaceutical supplier management."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.limits import MAX_TEXT_LENGTH


def _clean_optional_str(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _clean_required_str(value: str, field_label: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_label} must not be blank.")
    return cleaned


class SupplierCreateRequest(BaseModel):
    """Payload for creating a new supplier."""

    name: str = Field(min_length=1, max_length=150)
    contact_name: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=150)
    address: str | None = Field(default=None, max_length=MAX_TEXT_LENGTH)
    notes: str | None = Field(default=None, max_length=MAX_TEXT_LENGTH)
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _clean_required_str(value, "Supplier name")

    @field_validator("contact_name", "phone", "email", "address", "notes")
    @classmethod
    def clean_optionals(cls, value: str | None) -> str | None:
        return _clean_optional_str(value)


class SupplierUpdateRequest(BaseModel):
    """Payload for updating an existing supplier."""

    name: str | None = Field(default=None, min_length=1, max_length=150)
    contact_name: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=150)
    address: str | None = Field(default=None, max_length=MAX_TEXT_LENGTH)
    notes: str | None = Field(default=None, max_length=MAX_TEXT_LENGTH)
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        return _clean_required_str(value, "Supplier name") if value is not None else None

    @field_validator("contact_name", "phone", "email", "address", "notes")
    @classmethod
    def clean_optionals(cls, value: str | None) -> str | None:
        return _clean_optional_str(value)


class SupplierResponse(BaseModel):
    """Supplier details enriched with linked medicine and batch counts."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    contact_name: str | None
    phone: str | None
    email: str | None
    address: str | None
    notes: str | None
    is_active: bool
    medicine_count: int
    batch_count: int
    created_at: datetime
    updated_at: datetime
