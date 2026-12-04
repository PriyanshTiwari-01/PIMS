"""Tests for Phase 8 low-stock alerts, expiry alerts, and dashboard statistics."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import Batch, Medicine, StockMovement, Supplier, User


def _seed_alert_scenario(db: Session, actor: User, ref: date) -> dict[str, Medicine]:
    sup1 = Supplier(name="MedLine Alerts", is_active=True)
    sup2 = Supplier(name="Inactive Depot", is_active=False)
    db.add_all([sup1, sup2])
    db.flush()

    med_out = Medicine(
        name="Metformin",
        form="Tablet",
        strength="500mg",
        sku="ALR-MET",
        supplier_id=sup1.id,
        reorder_level=30,
        is_active=True,
    )
    med_low = Medicine(
        name="Amoxicillin",
        form="Capsule",
        strength="500mg",
        sku="ALR-AMX",
        supplier_id=sup1.id,
        reorder_level=20,
        is_active=True,
    )
    med_ok = Medicine(
        name="Paracetamol",
        form="Tablet",
        strength="650mg",
        sku="ALR-PCM",
        supplier_id=sup1.id,
        reorder_level=25,
        is_active=True,
    )
    med_inactive = Medicine(
        name="Retired Syrup",
        form="Syrup",
        sku="ALR-RET",
        reorder_level=10,
        is_active=False,
    )
    db.add_all([med_out, med_low, med_ok, med_inactive])
    db.flush()

    batches = [
        # Out-of-stock medicine has only an empty batch
        Batch(
            medicine_id=med_out.id,
            supplier_id=sup1.id,
            batch_no="MET-ZERO",
            expiry_date=ref + timedelta(days=45),  # expiring_60 if zero-stock included
            unit_price=Decimal("5.00"),
            quantity=0,
        ),
        # Low-stock medicine: 10 units (expired 5d ago) + 5 units (expiring in 15d) = 15 <= 20
        Batch(
            medicine_id=med_low.id,
            supplier_id=sup1.id,
            batch_no="AMX-EXP",
            expiry_date=ref - timedelta(days=5),
            unit_price=Decimal("10.00"),
            quantity=10,
        ),
        Batch(
            medicine_id=med_low.id,
            supplier_id=sup1.id,
            batch_no="AMX-30",
            expiry_date=ref + timedelta(days=15),
            unit_price=Decimal("12.00"),
            quantity=5,
        ),
        # Healthy stock medicine: 20 units (expiring in 80d) + 100 units (ok, 200d) = 120 > 25
        Batch(
            medicine_id=med_ok.id,
            supplier_id=sup1.id,
            batch_no="PCM-90",
            expiry_date=ref + timedelta(days=80),
            unit_price=Decimal("2.50"),
            quantity=20,
        ),
        Batch(
            medicine_id=med_ok.id,
            supplier_id=sup1.id,
            batch_no="PCM-OK",
            expiry_date=ref + timedelta(days=200),
            unit_price=Decimal("3.00"),
            quantity=100,
        ),
    ]
    db.add_all(batches)
    db.flush()

    ref_dt = datetime(ref.year, ref.month, ref.day, 10, 0, tzinfo=timezone.utc)
    db.add_all(
        [
            StockMovement(
                medicine_id=med_low.id,
                batch_id=batches[1].id,
                user_id=actor.id,
                movement_type="in",
                quantity_delta=10,
                quantity_after=10,
                reason="Initial stock",
                created_at=ref_dt - timedelta(days=2),
            ),
            StockMovement(
                medicine_id=med_ok.id,
                batch_id=batches[4].id,
                user_id=actor.id,
                movement_type="in",
                quantity_delta=110,
                quantity_after=110,
                reason="Initial stock",
                created_at=ref_dt - timedelta(days=1),
            ),
            StockMovement(
                medicine_id=med_ok.id,
                batch_id=batches[4].id,
                user_id=actor.id,
                movement_type="out",
                quantity_delta=-10,
                quantity_after=100,
                reason="Dispensed",
                created_at=ref_dt,
            ),
        ]
    )
    db.commit()
    return {
        "out": med_out,
        "low": med_low,
        "ok": med_ok,
        "inactive": med_inactive,
    }


def test_alerts_and_dashboard_require_auth(client) -> None:
    """Unauthenticated alert and dashboard routes return 401."""
    assert client.get("/api/alerts").status_code == 401
    assert client.get("/api/alerts/low-stock").status_code == 401
    assert client.get("/api/alerts/expiry").status_code == 401
    assert client.get("/api/dashboard/stats").status_code == 401


def test_low_stock_and_expiry_alerts_filtering_and_summary(
    pharmacist_client, db_session: Session, pharmacist_user: User
) -> None:
    """Alerts classify out-of-stock, low-stock, and expired/30/60/90d expiry buckets accurately."""
    ref = date(2026, 12, 5)
    _seed_alert_scenario(db_session, pharmacist_user, ref)

    overview = pharmacist_client.get(
        "/api/alerts", params={"reference_date": ref.isoformat()}
    )
    assert overview.status_code == 200
    body = overview.json()

    assert body["summary"] == {
        "low_stock_count": 1,
        "out_of_stock_count": 1,
        "expired_count": 1,
        "expiring_30_count": 1,
        "expiring_60_count": 0,
        "expiring_90_count": 1,
        "total_alerts": 5,
    }

    # Low stock sorts out_of_stock first, excludes inactive medicine
    low_names = [(item["name"], item["status"], item["deficit"]) for item in body["low_stock"]]
    assert low_names == [
        ("Metformin", "out_of_stock", 30),
        ("Amoxicillin", "low_stock", 5),
    ]
    assert body["low_stock"][1]["non_expired_quantity"] == 5

    # Expiry alerts ordered FEFO, excludes zero-stock MET-ZERO and ok PCM-OK
    assert [(e["batch_no"], e["expiry_status"]) for e in body["expiry"]] == [
        ("AMX-EXP", "expired"),
        ("AMX-30", "expiring_30"),
        ("PCM-90", "expiring_90"),
    ]

    # Including zero-stock surfaces MET-ZERO in expiring_60
    with_zero = pharmacist_client.get(
        "/api/alerts/expiry",
        params={
            "reference_date": ref.isoformat(),
            "bucket": "expiring_60",
            "include_zero_stock": True,
        },
    )
    assert with_zero.status_code == 200
    assert [e["batch_no"] for e in with_zero.json()] == ["MET-ZERO"]

    # Search filter on low-stock endpoint
    low_search = pharmacist_client.get(
        "/api/alerts/low-stock",
        params={"reference_date": ref.isoformat(), "q": "Amox"},
    )
    assert low_search.status_code == 200
    assert [i["name"] for i in low_search.json()] == ["Amoxicillin"]


def test_dashboard_stats_kpis_breakdowns_and_trends(
    admin_client, db_session: Session, admin_user: User
) -> None:
    """Dashboard stats aggregate KPIs, inventory value, form distribution, expiry buckets, and trends."""
    ref = date(2026, 12, 5)
    _seed_alert_scenario(db_session, admin_user, ref)

    resp = admin_client.get(
        "/api/dashboard/stats",
        params={"reference_date": ref.isoformat(), "trend_days": 7},
    )
    assert resp.status_code == 200
    stats = resp.json()

    assert stats["total_medicines"] == 3
    assert stats["total_inactive_medicines"] == 1
    assert stats["total_suppliers"] == 1
    assert stats["total_batches"] == 4  # excludes MET-ZERO (qty=0)
    assert stats["total_units_in_stock"] == 135  # 10 + 5 + 20 + 100
    # Value: 10*10 + 5*12 + 20*2.50 + 100*3.00 = 100 + 60 + 50 + 300 = 510.00
    assert stats["total_inventory_value"] == "510.00"
    assert stats["out_of_stock_count"] == 1
    assert stats["low_stock_count"] == 1
    assert stats["expired_batches_count"] == 1
    assert stats["expiring_30_count"] == 1
    assert stats["expiring_60_count"] == 0
    assert stats["expiring_90_count"] == 1
    assert stats["movements_today"] == 1
    assert stats["movements_period"] == 3

    # Stock by form
    forms = {row["form"]: row for row in stats["stock_by_form"]}
    assert forms["Tablet"]["medicine_count"] == 2
    assert forms["Tablet"]["total_quantity"] == 120
    assert forms["Tablet"]["inventory_value"] == "350.00"
    assert forms["Capsule"]["total_quantity"] == 15
    assert forms["Capsule"]["inventory_value"] == "160.00"

    # Expiry breakdown covers all 5 buckets
    buckets = {row["bucket"]: row for row in stats["expiry_breakdown"]}
    assert buckets["expired"] == {"bucket": "expired", "batch_count": 1, "total_quantity": 10}
    assert buckets["expiring_30"] == {"bucket": "expiring_30", "batch_count": 1, "total_quantity": 5}
    assert buckets["expiring_60"] == {"bucket": "expiring_60", "batch_count": 0, "total_quantity": 0}
    assert buckets["expiring_90"] == {"bucket": "expiring_90", "batch_count": 1, "total_quantity": 20}
    assert buckets["ok"] == {"bucket": "ok", "batch_count": 1, "total_quantity": 100}

    # 7-day movement trend ends on ref
    assert len(stats["movement_trend"]) == 7
    assert stats["movement_trend"][-1] == {
        "date": ref.isoformat(),
        "in_qty": 0,
        "out_qty": 10,
        "adjust_net": 0,
        "movement_count": 1,
    }
    assert stats["movement_trend"][-2]["in_qty"] == 110
    assert len(stats["recent_movements"]) == 3


def test_alerts_and_dashboard_edge_cases(
    pharmacist_client, db_session: Session, pharmacist_user: User
) -> None:
    """Cover alert search/bucket filters, adjust trend aggregation, and service validation."""
    import pytest

    from app.core.exceptions import ValidationDomainError
    from app.services import alert_service

    ref = date(2026, 12, 5)
    seeded = _seed_alert_scenario(db_session, pharmacist_user, ref)

    # Add an 'adjust' movement today and an older movement outside trend_days=3
    med_ok = seeded["ok"]
    batch_ok = med_ok.batches[0]
    ref_dt = datetime(ref.year, ref.month, ref.day, 14, 0, tzinfo=timezone.utc)
    db_session.add_all(
        [
            StockMovement(
                medicine_id=med_ok.id,
                batch_id=batch_ok.id,
                user_id=pharmacist_user.id,
                movement_type="adjust",
                quantity_delta=-2,
                quantity_after=18,
                reason="Cycle count",
                created_at=ref_dt,
            ),
            StockMovement(
                medicine_id=med_ok.id,
                batch_id=batch_ok.id,
                user_id=pharmacist_user.id,
                movement_type="in",
                quantity_delta=5,
                quantity_after=20,
                reason="Old movement",
                created_at=ref_dt - timedelta(days=20),
            ),
        ]
    )
    db_session.commit()

    # Combined q + bucket filter on /api/alerts
    filtered = pharmacist_client.get(
        "/api/alerts",
        params={"reference_date": ref.isoformat(), "bucket": "expiring_soon", "q": "PCM"},
    )
    assert filtered.status_code == 200
    assert [e["batch_no"] for e in filtered.json()["expiry"]] == ["PCM-90"]
    assert filtered.json()["low_stock"] == []
    # Summary still reflects overall counts
    assert filtered.json()["summary"]["total_alerts"] == 5

    # Dashboard stats with trend_days=3 captures adjust_net and ignores 20-day-old movement
    stats = pharmacist_client.get(
        "/api/dashboard/stats",
        params={"reference_date": ref.isoformat(), "trend_days": 3},
    )
    assert stats.status_code == 200
    assert stats.json()["movement_trend"][-1]["adjust_net"] == -2
    assert stats.json()["movements_period"] == 4

    # Service-level validation errors
    with pytest.raises(ValidationDomainError):
        alert_service.get_expiry_alerts(db_session, reference_date=ref, bucket="ok")
    with pytest.raises(ValidationDomainError):
        alert_service.get_expiry_alerts(db_session, reference_date=ref, bucket="invalid")
    with pytest.raises(ValidationDomainError):
        alert_service.get_dashboard_stats(db_session, reference_date=ref, trend_days=0)
    with pytest.raises(ValidationDomainError):
        alert_service.get_dashboard_stats(db_session, reference_date=ref, trend_days=91)
