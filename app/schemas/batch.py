"""Pydantic v2 schemas for batch management and ISO expiry validation."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.dates import ExpiryStatus, parse_iso_date
from app.core.limits import MAX_QUANTITY, MAX_SQLITE_INT

BatchSortField = Literal[
    "expiry_date",
    "batch_no",
    "quantity",
    "unit_price",
    "created_at",
]

ExpiryFilter = Literal[
    "expired",
    "expiring_30",
    "expiring_60",
    "expiring_90",
    "expiring_soon",
    "ok",
]


class BatchCreateRequest(BaseModel):
    """Payload for registering a new medicine batch with ISO dates."""

    medicine_id: int = Field(ge=1, le=MAX_SQLITE_INT)
    supplier_id: int | None = Field(default=None, ge=1, le=MAX_SQLITE_INT)
    batch_no: str = Field(min_length=1, max_length=80)
    mfg_date: date | None = None
    expiry_date: date
    unit_price: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"), max_digits=10, decimal_places=2)
    initial_quantity: int = Field(default=0, ge=0, le=MAX_QUANTITY)
    reason: str = Field(default="Initial batch receipt", min_length=1, max_length=255)
    reference: str | None = Field(default=None, max_length=100)

    @field_validator("batch_no")
    @classmethod
    def clean_batch_no(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Batch number must not be blank.")
        return cleaned

    @field_validator("mfg_date", mode="before")
    @classmethod
    def validate_mfg_date_iso(cls, value: object) -> object:
        if value is None or value == "":
            return None
        if isinstance(value, (str, date)) and not isinstance(value, datetime):
            return parse_iso_date(value)
        raise ValueError("mfg_date must be an ISO date string (YYYY-MM-DD).")

    @field_validator("expiry_date", mode="before")
    @classmethod
    def validate_expiry_date_iso(cls, value: object) -> object:
        if isinstance(value, (str, date)) and not isinstance(value, datetime):
            return parse_iso_date(value)
        raise ValueError("expiry_date must be an ISO date string (YYYY-MM-DD).")

    @field_validator("reason")
    @classmethod
    def clean_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Reason must not be blank.")
        return cleaned

    @field_validator("reference")
    @classmethod
    def clean_reference(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def validate_date_order(self) -> "BatchCreateRequest":
        if self.mfg_date is not None and self.expiry_date <= self.mfg_date:
            raise ValueError("expiry_date must be after mfg_date.")
        return self


class BatchUpdateRequest(BaseModel):
    """Payload for updating batch metadata (quantity cannot be overwritten directly)."""

    model_config = ConfigDict(extra="forbid")

    supplier_id: int | None = Field(default=None, ge=1, le=MAX_SQLITE_INT)
    batch_no: str | None = Field(default=None, min_length=1, max_length=80)
    mfg_date: date | None = None
    expiry_date: date | None = None
    unit_price: Decimal | None = Field(default=None, ge=Decimal("0.00"), max_digits=10, decimal_places=2)

    @field_validator("batch_no")
    @classmethod
    def clean_batch_no(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Batch number must not be blank.")
        return cleaned

    @field_validator("mfg_date", "expiry_date", mode="before")
    @classmethod
    def validate_dates_iso(cls, value: object) -> object:
        if value is None or value == "":
            return None
        if isinstance(value, (str, date)) and not isinstance(value, datetime):
            return parse_iso_date(value)
        raise ValueError("Date must be an ISO date string (YYYY-MM-DD).")


class BatchResponse(BaseModel):
    """Batch details with ISO dates and computed expiry status."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    medicine_id: int
    medicine_name: str
    medicine_form: str
    medicine_strength: str | None
    supplier_id: int | None
    supplier_name: str | None
    batch_no: str
    mfg_date: date | None
    expiry_date: date
    unit_price: Decimal
    quantity: int
    days_until_expiry: int
    expiry_status: ExpiryStatus
    is_expired: bool
    created_at: datetime
    updated_at: datetime
