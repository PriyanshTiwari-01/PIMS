"""Alerts and dashboard statistics service layer."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.core.dates import ExpiryStatus, classify_expiry, expiry_window_bounds
from app.core.exceptions import ValidationDomainError
from app.core.search import LIKE_ESCAPE_CHAR, build_ilike_pattern
from app.models import Batch, Medicine, StockMovement, Supplier
from app.schemas.alerts import (
    AlertsOverviewResponse,
    AlertSummary,
    DailyMovementStat,
    DashboardStatsResponse,
    ExpiryAlertItem,
    ExpiryBucketStat,
    FormStockStat,
    LowStockAlertItem,
)
from app.services import stock_service

_QUANTIZE_2DP = Decimal("0.01")


def get_low_stock_alerts(
    db: Session,
    *,
    reference_date: date | None = None,
    q: str | None = None,
) -> list[LowStockAlertItem]:
    """Return active medicines whose total stock is at or below reorder_level."""
    today = reference_date or date.today()

    batch_agg = (
        select(
            Batch.medicine_id.label("medicine_id"),
            func.coalesce(func.sum(Batch.quantity), 0).label("total_quantity"),
            func.coalesce(
                func.sum(
                    case((Batch.expiry_date >= today, Batch.quantity), else_=0)
                ),
                0,
            ).label("non_expired_quantity"),
            func.min(
                case((Batch.quantity > 0, Batch.expiry_date), else_=None)
            ).label("earliest_active_expiry"),
            func.min(Batch.expiry_date).label("earliest_any_expiry"),
        )
        .group_by(Batch.medicine_id)
        .subquery()
    )

    total_qty = func.coalesce(batch_agg.c.total_quantity, 0)
    non_exp_qty = func.coalesce(batch_agg.c.non_expired_quantity, 0)
    earliest_expiry = func.coalesce(
        batch_agg.c.earliest_active_expiry,
        batch_agg.c.earliest_any_expiry,
    )

    stmt = (
        select(
            Medicine,
            Supplier.name.label("supplier_name"),
            total_qty.label("total_quantity"),
            non_exp_qty.label("non_expired_quantity"),
            earliest_expiry.label("earliest_expiry"),
        )
        .outerjoin(Supplier, Medicine.supplier_id == Supplier.id)
        .outerjoin(batch_agg, batch_agg.c.medicine_id == Medicine.id)
        .where(
            Medicine.is_active.is_(True),
            total_qty <= Medicine.reorder_level,
        )
    )

    if q is not None and q.strip():
        term = build_ilike_pattern(q)
        stmt = stmt.where(
            or_(
                Medicine.name.ilike(term, escape=LIKE_ESCAPE_CHAR),
                Medicine.generic_name.ilike(term, escape=LIKE_ESCAPE_CHAR),
                Medicine.sku.ilike(term, escape=LIKE_ESCAPE_CHAR),
                Supplier.name.ilike(term, escape=LIKE_ESCAPE_CHAR),
            )
        )

    rows = db.execute(stmt).all()
    items: list[LowStockAlertItem] = []
    for row in rows:
        med: Medicine = row[0]
        total_val = int(row[2] or 0)
        non_exp_val = int(row[3] or 0)
        items.append(
            LowStockAlertItem(
                medicine_id=med.id,
                name=med.name,
                generic_name=med.generic_name,
                form=med.form,
                strength=med.strength,
                sku=med.sku,
                supplier_id=med.supplier_id,
                supplier_name=row[1],
                reorder_level=med.reorder_level,
                total_quantity=total_val,
                non_expired_quantity=non_exp_val,
                deficit=max(0, med.reorder_level - total_val),
                status="out_of_stock" if total_val == 0 else "low_stock",
                earliest_expiry=row[4],
            )
        )

    items.sort(
        key=lambda item: (
            0 if item.total_quantity == 0 else 1,
            item.total_quantity / max(item.reorder_level, 1),
            item.name.lower(),
        )
    )
    return items


def get_expiry_alerts(
    db: Session,
    *,
    reference_date: date | None = None,
    bucket: str = "all",
    include_zero_stock: bool = False,
    q: str | None = None,
) -> list[ExpiryAlertItem]:
    """Return batches that are expired or expiring within 90 days, ordered FEFO."""
    today = reference_date or date.today()

    if bucket == "all":
        min_date: date | None = None
        max_date: date | None = today + timedelta(days=90)
    else:
        try:
            min_date, max_date = expiry_window_bounds(bucket, reference_date=today)
        except ValueError as exc:
            raise ValidationDomainError(str(exc)) from exc
        if bucket == "ok":
            raise ValidationDomainError("Expiry alerts cannot filter by bucket 'ok'.")

    stmt = (
        select(
            Batch,
            Medicine.name.label("medicine_name"),
            Medicine.form.label("medicine_form"),
            Medicine.strength.label("medicine_strength"),
            Supplier.name.label("supplier_name"),
        )
        .join(Medicine, Batch.medicine_id == Medicine.id)
        .outerjoin(Supplier, Batch.supplier_id == Supplier.id)
    )

    if not include_zero_stock:
        stmt = stmt.where(Batch.quantity > 0)
    if min_date is not None:
        stmt = stmt.where(Batch.expiry_date >= min_date)
    if max_date is not None:
        stmt = stmt.where(Batch.expiry_date <= max_date)
    if q is not None and q.strip():
        term = build_ilike_pattern(q)
        stmt = stmt.where(
            or_(
                Batch.batch_no.ilike(term, escape=LIKE_ESCAPE_CHAR),
                Medicine.name.ilike(term, escape=LIKE_ESCAPE_CHAR),
                Medicine.sku.ilike(term, escape=LIKE_ESCAPE_CHAR),
                Supplier.name.ilike(term, escape=LIKE_ESCAPE_CHAR),
            )
        )

    rows = db.execute(stmt.order_by(Batch.expiry_date.asc(), Batch.id.asc())).all()
    items: list[ExpiryAlertItem] = []
    for row in rows:
        batch: Batch = row[0]
        exp_status, days_remaining = classify_expiry(
            batch.expiry_date, reference_date=today
        )
        stock_val = (Decimal(batch.quantity) * Decimal(batch.unit_price)).quantize(
            _QUANTIZE_2DP
        )
        items.append(
            ExpiryAlertItem(
                batch_id=batch.id,
                medicine_id=batch.medicine_id,
                medicine_name=row[1],
                medicine_form=row[2],
                medicine_strength=row[3],
                supplier_id=batch.supplier_id,
                supplier_name=row[4],
                batch_no=batch.batch_no,
                expiry_date=batch.expiry_date,
                days_until_expiry=days_remaining,
                expiry_status=exp_status,
                quantity=batch.quantity,
                unit_price=Decimal(batch.unit_price).quantize(_QUANTIZE_2DP),
                stock_value=stock_val,
            )
        )
    return items


def get_alerts_overview(
    db: Session,
    *,
    reference_date: date | None = None,
    bucket: str = "all",
    include_zero_stock: bool = False,
    q: str | None = None,
) -> AlertsOverviewResponse:
    """Return alert summary counts together with filtered low-stock and expiry lists."""
    today = reference_date or date.today()
    all_low_stock = get_low_stock_alerts(db, reference_date=today)
    all_expiry = get_expiry_alerts(
        db,
        reference_date=today,
        bucket="all",
        include_zero_stock=include_zero_stock,
    )

    out_of_stock_count = sum(1 for item in all_low_stock if item.status == "out_of_stock")
    low_stock_count = sum(1 for item in all_low_stock if item.status == "low_stock")
    expired_count = sum(1 for item in all_expiry if item.expiry_status == "expired")
    exp30_count = sum(1 for item in all_expiry if item.expiry_status == "expiring_30")
    exp60_count = sum(1 for item in all_expiry if item.expiry_status == "expiring_60")
    exp90_count = sum(1 for item in all_expiry if item.expiry_status == "expiring_90")

    summary = AlertSummary(
        low_stock_count=low_stock_count,
        out_of_stock_count=out_of_stock_count,
        expired_count=expired_count,
        expiring_30_count=exp30_count,
        expiring_60_count=exp60_count,
        expiring_90_count=exp90_count,
        total_alerts=len(all_low_stock) + len(all_expiry),
    )

    filtered_low = (
        get_low_stock_alerts(db, reference_date=today, q=q)
        if q is not None and q.strip()
        else all_low_stock
    )
    filtered_expiry = (
        all_expiry
        if bucket == "all" and (q is None or not q.strip())
        else get_expiry_alerts(
            db,
            reference_date=today,
            bucket=bucket,
            include_zero_stock=include_zero_stock,
            q=q,
        )
    )

    return AlertsOverviewResponse(
        reference_date=today,
        summary=summary,
        low_stock=filtered_low,
        expiry=filtered_expiry,
    )


def get_dashboard_stats(
    db: Session,
    *,
    reference_date: date | None = None,
    trend_days: int = 7,
) -> DashboardStatsResponse:
    """Compute dashboard KPI totals, form distribution, expiry buckets, and movement trends."""
    if trend_days < 1 or trend_days > 90:
        raise ValidationDomainError("trend_days must be between 1 and 90.")

    today = reference_date or date.today()

    total_medicines = int(
        db.scalar(select(func.count(Medicine.id)).where(Medicine.is_active.is_(True))) or 0
    )
    total_inactive_medicines = int(
        db.scalar(select(func.count(Medicine.id)).where(Medicine.is_active.is_(False))) or 0
    )
    total_suppliers = int(
        db.scalar(select(func.count(Supplier.id)).where(Supplier.is_active.is_(True))) or 0
    )

    low_stock_items = get_low_stock_alerts(db, reference_date=today)
    out_of_stock_count = sum(1 for i in low_stock_items if i.status == "out_of_stock")
    low_stock_count = sum(1 for i in low_stock_items if i.status == "low_stock")

    # Inspect all in-stock batches for value and expiry breakdown
    in_stock_batches = list(
        db.scalars(select(Batch).where(Batch.quantity > 0)).all()
    )
    total_batches = len(in_stock_batches)
    total_units = sum(b.quantity for b in in_stock_batches)
    total_value = sum(
        (Decimal(b.quantity) * Decimal(b.unit_price) for b in in_stock_batches),
        Decimal("0.00"),
    ).quantize(_QUANTIZE_2DP)

    bucket_order: tuple[ExpiryStatus, ...] = (
        "expired",
        "expiring_30",
        "expiring_60",
        "expiring_90",
        "ok",
    )
    bucket_counts: dict[ExpiryStatus, int] = {k: 0 for k in bucket_order}
    bucket_qty: dict[ExpiryStatus, int] = {k: 0 for k in bucket_order}
    for batch in in_stock_batches:
        status_name, _ = classify_expiry(batch.expiry_date, reference_date=today)
        bucket_counts[status_name] += 1
        bucket_qty[status_name] += batch.quantity

    expiry_breakdown = [
        ExpiryBucketStat(
            bucket=b_name,
            batch_count=bucket_counts[b_name],
            total_quantity=bucket_qty[b_name],
        )
        for b_name in bucket_order
    ]

    # Stock grouped by dosage form (active medicines)
    form_rows = db.execute(
        select(
            Medicine.form,
            func.count(func.distinct(Medicine.id)).label("medicine_count"),
            func.coalesce(func.sum(Batch.quantity), 0).label("total_quantity"),
            func.coalesce(func.sum(Batch.quantity * Batch.unit_price), 0).label("inventory_value"),
        )
        .outerjoin(Batch, Batch.medicine_id == Medicine.id)
        .where(Medicine.is_active.is_(True))
        .group_by(Medicine.form)
        .order_by(func.coalesce(func.sum(Batch.quantity), 0).desc(), Medicine.form.asc())
    ).all()
    stock_by_form = [
        FormStockStat(
            form=row[0],
            medicine_count=int(row[1] or 0),
            total_quantity=int(row[2] or 0),
            inventory_value=Decimal(str(row[3] or 0)).quantize(_QUANTIZE_2DP),
        )
        for row in form_rows
    ]

    # Movement trend over the last `trend_days` ending on `today`
    start_day = today - timedelta(days=trend_days - 1)
    start_dt = datetime.combine(start_day, time.min, tzinfo=timezone.utc)
    end_dt = datetime.combine(today, time.max, tzinfo=timezone.utc)

    trend_rows = db.scalars(
        select(StockMovement).where(
            StockMovement.created_at >= start_dt,
            StockMovement.created_at <= end_dt,
        )
    ).all()

    daily_map: dict[date, dict[str, int]] = {
        start_day + timedelta(days=offset): {
            "in_qty": 0,
            "out_qty": 0,
            "adjust_net": 0,
            "movement_count": 0,
        }
        for offset in range(trend_days)
    }
    for mv in trend_rows:
        mv_day = mv.created_at.date()
        if mv_day not in daily_map:
            continue
        entry = daily_map[mv_day]
        entry["movement_count"] += 1
        if mv.movement_type == "in":
            entry["in_qty"] += mv.quantity_delta
        elif mv.movement_type == "out":
            entry["out_qty"] += abs(mv.quantity_delta)
        else:
            entry["adjust_net"] += mv.quantity_delta

    movement_trend = [
        DailyMovementStat(
            date=day,
            in_qty=vals["in_qty"],
            out_qty=vals["out_qty"],
            adjust_net=vals["adjust_net"],
            movement_count=vals["movement_count"],
        )
        for day, vals in sorted(daily_map.items(), key=lambda pair: pair[0])
    ]

    movements_today = daily_map[today]["movement_count"]
    movements_period = sum(v["movement_count"] for v in daily_map.values())
    recent_movements = stock_service.list_movements(db, page=1, page_size=10).items

    return DashboardStatsResponse(
        reference_date=today,
        total_medicines=total_medicines,
        total_inactive_medicines=total_inactive_medicines,
        total_suppliers=total_suppliers,
        total_batches=total_batches,
        total_units_in_stock=total_units,
        total_inventory_value=total_value,
        out_of_stock_count=out_of_stock_count,
        low_stock_count=low_stock_count,
        expired_batches_count=bucket_counts["expired"],
        expiring_30_count=bucket_counts["expiring_30"],
        expiring_60_count=bucket_counts["expiring_60"],
        expiring_90_count=bucket_counts["expiring_90"],
        movements_today=movements_today,
        movements_period=movements_period,
        stock_by_form=stock_by_form,
        expiry_breakdown=expiry_breakdown,
        movement_trend=movement_trend,
        recent_movements=recent_movements,
    )
