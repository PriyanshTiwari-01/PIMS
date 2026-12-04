"""Pydantic v2 schemas for low-stock alerts, expiry alerts, and dashboard statistics."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

from app.core.dates import ExpiryStatus
from app.schemas.stock import StockMovementResponse

LowStockStatus = Literal["out_of_stock", "low_stock"]
ExpiryAlertBucket = Literal[
    "all",
    "expired",
    "expiring_30",
    "expiring_60",
    "expiring_90",
    "expiring_soon",
]


class LowStockAlertItem(BaseModel):
    """Medicine below or at its configured reorder level."""

    medicine_id: int
    name: str
    generic_name: str | None
    form: str
    strength: str | None
    sku: str | None
    supplier_id: int | None
    supplier_name: str | None
    reorder_level: int
    total_quantity: int
    non_expired_quantity: int
    deficit: int
    status: LowStockStatus
    earliest_expiry: date | None


class ExpiryAlertItem(BaseModel):
    """Batch that is already expired or expiring within 90 days."""

    batch_id: int
    medicine_id: int
    medicine_name: str
    medicine_form: str
    medicine_strength: str | None
    supplier_id: int | None
    supplier_name: str | None
    batch_no: str
    expiry_date: date
    days_until_expiry: int
    expiry_status: ExpiryStatus
    quantity: int
    unit_price: Decimal
    stock_value: Decimal


class AlertSummary(BaseModel):
    """Counts of active inventory alerts by category."""

    low_stock_count: int
    out_of_stock_count: int
    expired_count: int
    expiring_30_count: int
    expiring_60_count: int
    expiring_90_count: int
    total_alerts: int


class AlertsOverviewResponse(BaseModel):
    """Combined alerts payload with summary counts and detailed alert lists."""

    reference_date: date
    summary: AlertSummary
    low_stock: list[LowStockAlertItem]
    expiry: list[ExpiryAlertItem]


class FormStockStat(BaseModel):
    """Aggregated inventory count and value grouped by dosage form."""

    form: str
    medicine_count: int
    total_quantity: int
    inventory_value: Decimal


class ExpiryBucketStat(BaseModel):
    """Batch and unit totals grouped by expiry classification bucket."""

    bucket: ExpiryStatus
    batch_count: int
    total_quantity: int


class DailyMovementStat(BaseModel):
    """Daily stock movement totals for dashboard trend charts."""

    date: date
    in_qty: int
    out_qty: int
    adjust_net: int
    movement_count: int


class DashboardStatsResponse(BaseModel):
    """Dashboard KPI metrics and chart datasets."""

    reference_date: date
    total_medicines: int
    total_inactive_medicines: int
    total_suppliers: int
    total_batches: int
    total_units_in_stock: int
    total_inventory_value: Decimal
    out_of_stock_count: int
    low_stock_count: int
    expired_batches_count: int
    expiring_30_count: int
    expiring_60_count: int
    expiring_90_count: int
    movements_today: int
    movements_period: int
    stock_by_form: list[FormStockStat]
    expiry_breakdown: list[ExpiryBucketStat]
    movement_trend: list[DailyMovementStat]
    recent_movements: list[StockMovementResponse]
