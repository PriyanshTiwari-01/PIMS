"""Alerts and dashboard statistics API endpoints."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_staff
from app.models import User
from app.schemas.alerts import (
    AlertsOverviewResponse,
    DashboardStatsResponse,
    ExpiryAlertBucket,
    ExpiryAlertItem,
    LowStockAlertItem,
)
from app.services import alert_service

router = APIRouter(tags=["alerts", "dashboard"])


@router.get("/api/alerts", response_model=AlertsOverviewResponse)
def get_alerts_overview(
    bucket: ExpiryAlertBucket = Query(default="all"),
    include_zero_stock: bool = Query(default=False),
    q: str | None = Query(default=None),
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
    _user: User = Depends(require_staff),
) -> AlertsOverviewResponse:
    """Return alert summary counts alongside low-stock and expiry alert lists."""
    return alert_service.get_alerts_overview(
        db,
        reference_date=reference_date,
        bucket=bucket,
        include_zero_stock=include_zero_stock,
        q=q,
    )


@router.get("/api/alerts/low-stock", response_model=list[LowStockAlertItem])
def get_low_stock_alerts(
    q: str | None = Query(default=None),
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
    _user: User = Depends(require_staff),
) -> list[LowStockAlertItem]:
    """Return active medicines whose total stock is at or below reorder_level."""
    return alert_service.get_low_stock_alerts(db, reference_date=reference_date, q=q)


@router.get("/api/alerts/expiry", response_model=list[ExpiryAlertItem])
def get_expiry_alerts(
    bucket: ExpiryAlertBucket = Query(default="all"),
    include_zero_stock: bool = Query(default=False),
    q: str | None = Query(default=None),
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
    _user: User = Depends(require_staff),
) -> list[ExpiryAlertItem]:
    """Return batches that are expired or expiring within 30/60/90 days."""
    return alert_service.get_expiry_alerts(
        db,
        reference_date=reference_date,
        bucket=bucket,
        include_zero_stock=include_zero_stock,
        q=q,
    )


@router.get("/api/dashboard/stats", response_model=DashboardStatsResponse)
def get_dashboard_stats(
    trend_days: int = Query(default=7, ge=1, le=90),
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
    _user: User = Depends(require_staff),
) -> DashboardStatsResponse:
    """Return dashboard KPI counters, breakdown charts, and recent stock movements."""
    return alert_service.get_dashboard_stats(
        db,
        reference_date=reference_date,
        trend_days=trend_days,
    )
