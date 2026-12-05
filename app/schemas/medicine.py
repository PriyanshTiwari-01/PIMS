"""Pydantic v2 schemas for medicine catalog CRUD and listing."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.limits import MAX_QUANTITY, MAX_SQLITE_INT, MAX_TEXT_LENGTH

MedicineSortField = Literal[
    "name",
    "form",
    "reorder_level",
    "total_quantity",
    "earliest_expiry",
    "created_at",
    "updated_at",
]
SortDirection = Literal["asc", "desc"]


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


class MedicineCreateRequest(BaseModel):
    """Payload for creating a new medicine catalog item."""

    name: str = Field(min_length=1, max_length=160)
    generic_name: str | None = Field(default=None, max_length=160)
    form: str = Field(min_length=1, max_length=60)
    strength: str | None = Field(default=None, max_length=60)
    sku: str | None = Field(default=None, max_length=64)
    supplier_id: int | None = Field(default=None, ge=1, le=MAX_SQLITE_INT)
    reorder_level: int = Field(default=10, ge=0, le=MAX_QUANTITY)
    notes: str | None = Field(default=None, max_length=MAX_TEXT_LENGTH)
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _clean_required_str(value, "Medicine name")

    @field_validator("form")
    @classmethod
    def validate_form(cls, value: str) -> str:
        return _clean_required_str(value, "Dosage form")

    @field_validator("generic_name", "strength", "sku", "notes")
    @classmethod
    def clean_optionals(cls, value: str | None) -> str | None:
        return _clean_optional_str(value)


class MedicineUpdateRequest(BaseModel):
    """Payload for updating an existing medicine catalog item."""

    name: str | None = Field(default=None, min_length=1, max_length=160)
    generic_name: str | None = Field(default=None, max_length=160)
    form: str | None = Field(default=None, min_length=1, max_length=60)
    strength: str | None = Field(default=None, max_length=60)
    sku: str | None = Field(default=None, max_length=64)
    supplier_id: int | None = Field(default=None, ge=1, le=MAX_SQLITE_INT)
    reorder_level: int | None = Field(default=None, ge=0, le=MAX_QUANTITY)
    notes: str | None = Field(default=None, max_length=MAX_TEXT_LENGTH)
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        return _clean_required_str(value, "Medicine name") if value is not None else None

    @field_validator("form")
    @classmethod
    def validate_form(cls, value: str | None) -> str | None:
        return _clean_required_str(value, "Dosage form") if value is not None else None

    @field_validator("generic_name", "strength", "sku", "notes")
    @classmethod
    def clean_optionals(cls, value: str | None) -> str | None:
        return _clean_optional_str(value)


class MedicineResponse(BaseModel):
    """Medicine catalog item enriched with aggregated batch stock metrics."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    generic_name: str | None
    form: str
    strength: str | None
    sku: str | None
    supplier_id: int | None
    supplier_name: str | None
    reorder_level: int
    notes: str | None
    is_active: bool
    total_quantity: int
    batch_count: int
    earliest_expiry: date | None
    is_low_stock: bool
    created_at: datetime
    updated_at: datetime
