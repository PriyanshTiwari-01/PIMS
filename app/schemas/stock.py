"""Pydantic v2 schemas for stock movements, adjustments, and FEFO dispensing."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.limits import MAX_QUANTITY, MAX_SQLITE_INT

MovementType = Literal["in", "out", "adjust"]


def _clean_reason(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Reason must not be blank.")
    return cleaned


def _clean_reference(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


class StockMovementCreateRequest(BaseModel):
    """Payload for recording an explicit stock movement ('in', 'out', or 'adjust') on a batch."""

    batch_id: int = Field(ge=1, le=MAX_SQLITE_INT)
    movement_type: MovementType
    quantity_delta: int = Field(ge=-MAX_QUANTITY, le=MAX_QUANTITY)
    reason: str = Field(min_length=1, max_length=255)
    reference: str | None = Field(default=None, max_length=100)
    allow_expired: bool = False

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        return _clean_reason(value)

    @field_validator("reference")
    @classmethod
    def validate_reference(cls, value: str | None) -> str | None:
        return _clean_reference(value)

    @model_validator(mode="after")
    def validate_delta_direction(self) -> "StockMovementCreateRequest":
        if self.quantity_delta == 0:
            raise ValueError("quantity_delta must be non-zero.")
        if self.movement_type == "in" and self.quantity_delta < 0:
            raise ValueError("Stock receipt ('in') requires a positive quantity_delta.")
        if self.movement_type == "out" and self.quantity_delta > 0:
            raise ValueError("Stock dispense ('out') requires a negative quantity_delta.")
        return self


class StockAdjustRequest(BaseModel):
    """Payload for adjusting batch stock either by signed delta or by physical count."""

    quantity_delta: int | None = Field(default=None, ge=-MAX_QUANTITY, le=MAX_QUANTITY)
    new_quantity: int | None = Field(default=None, ge=0, le=MAX_QUANTITY)
    reason: str = Field(min_length=1, max_length=255)
    reference: str | None = Field(default=None, max_length=100)

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        return _clean_reason(value)

    @field_validator("reference")
    @classmethod
    def validate_reference(cls, value: str | None) -> str | None:
        return _clean_reference(value)

    @model_validator(mode="after")
    def validate_exactly_one_mode(self) -> "StockAdjustRequest":
        has_delta = self.quantity_delta is not None
        has_target = self.new_quantity is not None
        if has_delta == has_target:
            raise ValueError("Provide exactly one of quantity_delta or new_quantity.")
        if self.quantity_delta is not None and self.quantity_delta == 0:
            raise ValueError("quantity_delta must be non-zero.")
        return self


class StockDispenseRequest(BaseModel):
    """Payload for dispensing stock from a specific batch or automatically via FEFO."""

    medicine_id: int | None = Field(default=None, ge=1, le=MAX_SQLITE_INT)
    batch_id: int | None = Field(default=None, ge=1, le=MAX_SQLITE_INT)
    quantity: int = Field(ge=1, le=MAX_QUANTITY)
    reason: str = Field(default="Dispensed", min_length=1, max_length=255)
    reference: str | None = Field(default=None, max_length=100)
    allow_expired: bool = False
    reference_date: date | None = None

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        return _clean_reason(value)

    @field_validator("reference")
    @classmethod
    def validate_reference(cls, value: str | None) -> str | None:
        return _clean_reference(value)

    @model_validator(mode="after")
    def validate_target(self) -> "StockDispenseRequest":
        if self.medicine_id is None and self.batch_id is None:
            raise ValueError("Provide either medicine_id or batch_id to dispense stock.")
        return self


class StockMovementResponse(BaseModel):
    """Immutable stock movement ledger entry enriched with medicine, batch, and actor info."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    medicine_id: int
    medicine_name: str
    medicine_form: str
    medicine_strength: str | None
    batch_id: int
    batch_no: str
    user_id: int | None
    username: str | None
    user_full_name: str | None
    movement_type: MovementType
    quantity_delta: int
    quantity_after: int
    reason: str
    reference: str | None
    created_at: datetime


class StockDispenseResult(BaseModel):
    """Summary returned after dispensing stock across one or more FEFO batches."""

    medicine_id: int
    total_dispensed: int
    movements: list[StockMovementResponse]
