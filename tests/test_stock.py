"""Tests for Phase 7 stock movements ledger, FEFO dispense, and batch adjust flow."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, Batch, Medicine, StockMovement, Supplier, User


def _setup_stock_fixtures(
    db: Session, actor: User
) -> tuple[Medicine, Batch, Batch, Batch]:
    sup = Supplier(name="Stock Test Supplier")
    db.add(sup)
    db.flush()

    med = Medicine(
        name="Amoxicillin",
        form="Capsule",
        strength="500mg",
        sku="STK-AMX-500",
        supplier_id=sup.id,
        reorder_level=15,
    )
    db.add(med)
    db.flush()

    ref = date(2026, 12, 5)
    expired_batch = Batch(
        medicine_id=med.id,
        supplier_id=sup.id,
        batch_no="AMX-EXP",
        expiry_date=ref - timedelta(days=5),
        unit_price=Decimal("10.00"),
        quantity=10,
    )
    soon_batch = Batch(
        medicine_id=med.id,
        supplier_id=sup.id,
        batch_no="AMX-SOON",
        expiry_date=ref + timedelta(days=20),
        unit_price=Decimal("11.00"),
        quantity=12,
    )
    later_batch = Batch(
        medicine_id=med.id,
        supplier_id=sup.id,
        batch_no="AMX-LATER",
        expiry_date=ref + timedelta(days=180),
        unit_price=Decimal("12.00"),
        quantity=25,
    )
    db.add_all([expired_batch, soon_batch, later_batch])
    db.flush()

    for b in (expired_batch, soon_batch, later_batch):
        db.add(
            StockMovement(
                medicine_id=med.id,
                batch_id=b.id,
                user_id=actor.id,
                movement_type="in",
                quantity_delta=b.quantity,
                quantity_after=b.quantity,
                reason="Opening balance",
            )
        )
    db.commit()
    return med, expired_batch, soon_batch, later_batch


def test_stock_endpoints_require_auth(client) -> None:
    """Unauthenticated stock API requests return 401."""
    assert client.get("/api/stock/movements").status_code == 401
    assert (
        client.post(
            "/api/stock/movements",
            json={
                "batch_id": 1,
                "movement_type": "in",
                "quantity_delta": 5,
                "reason": "Restock",
            },
        ).status_code
        == 401
    )
    assert (
        client.post("/api/batches/1/adjust", json={"quantity_delta": 1, "reason": "Fix"}).status_code
        == 401
    )


def test_record_stock_movements_in_out_adjust_and_validation(
    pharmacist_client, db_session: Session, pharmacist_user: User
) -> None:
    """Stock movements validate direction/quantity, reject negative stock & expired dispense."""
    med, expired_batch, soon_batch, _ = _setup_stock_fixtures(db_session, pharmacist_user)
    ref = date(2026, 12, 5)

    # Zero delta or mismatched direction rejected (422)
    assert (
        pharmacist_client.post(
            "/api/stock/movements",
            json={
                "batch_id": soon_batch.id,
                "movement_type": "in",
                "quantity_delta": 0,
                "reason": "Zero",
            },
        ).status_code
        == 422
    )
    assert (
        pharmacist_client.post(
            "/api/stock/movements",
            json={
                "batch_id": soon_batch.id,
                "movement_type": "in",
                "quantity_delta": -5,
                "reason": "Wrong sign",
            },
        ).status_code
        == 422
    )
    assert (
        pharmacist_client.post(
            "/api/stock/movements",
            json={
                "batch_id": soon_batch.id,
                "movement_type": "out",
                "quantity_delta": 5,
                "reason": "Wrong sign",
            },
        ).status_code
        == 422
    )

    # Receipt ('in') increases batch quantity and writes ledger row
    in_resp = pharmacist_client.post(
        "/api/stock/movements",
        json={
            "batch_id": soon_batch.id,
            "movement_type": "in",
            "quantity_delta": 8,
            "reason": "Supplier delivery",
            "reference": "PO-101",
        },
    )
    assert in_resp.status_code == 201
    assert in_resp.json()["quantity_after"] == 20
    assert in_resp.json()["username"] == pharmacist_user.username
    assert in_resp.json()["reference"] == "PO-101"

    # Dispensing from expired batch without allow_expired fails (409)
    exp_resp = pharmacist_client.post(
        "/api/stock/movements",
        params={"reference_date": ref.isoformat()},
        json={
            "batch_id": expired_batch.id,
            "movement_type": "out",
            "quantity_delta": -2,
            "reason": "Sale",
        },
    )
    assert exp_resp.status_code == 409

    # Over-dispensing beyond available stock fails (409) and does not mutate quantity
    over_resp = pharmacist_client.post(
        "/api/stock/movements",
        params={"reference_date": ref.isoformat()},
        json={
            "batch_id": soon_batch.id,
            "movement_type": "out",
            "quantity_delta": -25,
            "reason": "Over-dispense",
        },
    )
    assert over_resp.status_code == 409

    # Valid 'out' movement decrements stock
    out_resp = pharmacist_client.post(
        "/api/stock/movements",
        params={"reference_date": ref.isoformat()},
        json={
            "batch_id": soon_batch.id,
            "movement_type": "out",
            "quantity_delta": -5,
            "reason": "Prescription #442",
            "reference": "RX-442",
        },
    )
    assert out_resp.status_code == 201
    assert out_resp.json()["quantity_after"] == 15

    # Check medicine total reflects new batch quantities (10 + 15 + 25 = 50)
    med_resp = pharmacist_client.get(f"/api/medicines/{med.id}")
    assert med_resp.status_code == 200
    assert med_resp.json()["total_quantity"] == 50


def test_adjust_batch_stock_by_delta_and_physical_count(
    admin_client, db_session: Session, admin_user: User
) -> None:
    """POST /api/batches/{id}/adjust supports signed delta and target physical count."""
    _, expired_batch, soon_batch, _ = _setup_stock_fixtures(db_session, admin_user)

    # Cannot provide both or neither
    assert (
        admin_client.post(
            f"/api/batches/{soon_batch.id}/adjust",
            json={"quantity_delta": 1, "new_quantity": 13, "reason": "Both"},
        ).status_code
        == 422
    )
    assert (
        admin_client.post(
            f"/api/batches/{soon_batch.id}/adjust",
            json={"reason": "Neither"},
        ).status_code
        == 422
    )

    # Physical count matches current -> 400
    same_resp = admin_client.post(
        f"/api/batches/{soon_batch.id}/adjust",
        json={"new_quantity": 12, "reason": "Cycle count"},
    )
    assert same_resp.status_code == 400

    # Physical count sets new_quantity=9 -> delta = -3
    count_resp = admin_client.post(
        f"/api/batches/{soon_batch.id}/adjust",
        json={
            "new_quantity": 9,
            "reason": "Damaged blister pack",
            "reference": "ADJ-01",
        },
    )
    assert count_resp.status_code == 201
    data = count_resp.json()
    assert data["movement_type"] == "adjust"
    assert data["quantity_delta"] == -3
    assert data["quantity_after"] == 9

    # Write-off expired batch to 0 via negative delta
    writeoff = admin_client.post(
        f"/api/batches/{expired_batch.id}/adjust",
        json={"quantity_delta": -10, "reason": "Expired stock quarantine write-off"},
    )
    assert writeoff.status_code == 201
    assert writeoff.json()["quantity_after"] == 0

    # Adjusting below zero fails (409)
    neg_resp = admin_client.post(
        f"/api/batches/{soon_batch.id}/adjust",
        json={"quantity_delta": -10, "reason": "Too negative"},
    )
    assert neg_resp.status_code == 409

    # Audit log recorded stock.adjusted
    audits = list(
        db_session.scalars(
            select(AuditLog).where(AuditLog.action == "stock.adjusted")
        ).all()
    )
    assert len(audits) == 2


def test_fefo_dispense_and_ledger_filtering(
    admin_client, db_session: Session, admin_user: User
) -> None:
    """POST /api/stock/dispense allocates across non-expired batches in FEFO order and filters ledger."""
    med, expired_batch, soon_batch, later_batch = _setup_stock_fixtures(
        db_session, admin_user
    )
    ref = date(2026, 12, 5)

    # Non-expired available = 12 + 25 = 37; requesting 40 fails without mutating batches
    fail_resp = admin_client.post(
        "/api/stock/dispense",
        json={
            "medicine_id": med.id,
            "quantity": 40,
            "reason": "Bulk order",
            "reference_date": ref.isoformat(),
        },
    )
    assert fail_resp.status_code == 409
    db_session.expire_all()
    assert db_session.get(Batch, soon_batch.id).quantity == 12
    assert db_session.get(Batch, later_batch.id).quantity == 25

    # Request 20 -> takes all 12 from soon_batch, then 8 from later_batch (skips expired_batch)
    disp_resp = admin_client.post(
        "/api/stock/dispense",
        json={
            "medicine_id": med.id,
            "quantity": 20,
            "reason": "Ward issue",
            "reference": "WARD-09",
            "reference_date": ref.isoformat(),
        },
    )
    assert disp_resp.status_code == 201
    result = disp_resp.json()
    assert result["total_dispensed"] == 20
    assert len(result["movements"]) == 2
    assert result["movements"][0]["batch_no"] == "AMX-SOON"
    assert result["movements"][0]["quantity_delta"] == -12
    assert result["movements"][0]["quantity_after"] == 0
    assert result["movements"][1]["batch_no"] == "AMX-LATER"
    assert result["movements"][1]["quantity_delta"] == -8
    assert result["movements"][1]["quantity_after"] == 17

    db_session.expire_all()
    assert db_session.get(Batch, expired_batch.id).quantity == 10

    # Ledger endpoints & filters
    med_hist = admin_client.get(f"/api/medicines/{med.id}/movements")
    assert med_hist.status_code == 200
    assert med_hist.json()["total"] == 5  # 3 opening + 2 dispense

    out_only = admin_client.get(
        "/api/stock/movements",
        params={"movement_type": "out", "q": "WARD-09"},
    )
    assert out_only.status_code == 200
    assert out_only.json()["total"] == 2

    batch_hist = admin_client.get(f"/api/batches/{soon_batch.id}/movements")
    assert batch_hist.status_code == 200
    assert batch_hist.json()["total"] == 2

    single_id = out_only.json()["items"][0]["id"]
    single = admin_client.get(f"/api/stock/movements/{single_id}")
    assert single.status_code == 200
    assert single.json()["id"] == single_id


def test_stock_edge_cases_direct_batch_dispense_and_filters(
    admin_client, db_session: Session, admin_user: User
) -> None:
    """Cover direct batch dispense, allow_expired, date bounds, 404s, and schema/service errors."""
    from datetime import datetime, timezone

    import pytest

    from app.core.exceptions import ValidationDomainError
    from app.services import stock_service

    med, expired_batch, soon_batch, _ = _setup_stock_fixtures(db_session, admin_user)
    other_med = Medicine(name="Other Med", form="Tablet", reorder_level=5)
    db_session.add(other_med)
    db_session.commit()
    ref = date(2026, 12, 5)

    # Set deterministic timestamps on movements to exercise date_from / date_to filters
    all_mvs = list(db_session.scalars(select(StockMovement)).all())
    all_mvs[0].created_at = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    all_mvs[1].created_at = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
    all_mvs[2].created_at = datetime(2026, 12, 5, 15, 0, tzinfo=timezone.utc)
    db_session.commit()

    # Date range + user_id + asc sorting
    ranged = admin_client.get(
        "/api/stock/movements",
        params={
            "user_id": admin_user.id,
            "date_from": "2026-12-02",
            "date_to": "2026-12-04",
            "sort_dir": "asc",
        },
    )
    assert ranged.status_code == 200
    assert ranged.json()["total"] == 1
    assert ranged.json()["items"][0]["batch_no"] == "AMX-SOON"

    # 404s for missing movement, batch, medicine
    assert admin_client.get("/api/stock/movements/99999").status_code == 404
    assert admin_client.get("/api/batches/99999/movements").status_code == 404
    assert admin_client.get("/api/medicines/99999/movements").status_code == 404
    assert (
        admin_client.post(
            "/api/stock/movements",
            json={
                "batch_id": 99999,
                "movement_type": "in",
                "quantity_delta": 5,
                "reason": "Restock",
            },
        ).status_code
        == 404
    )
    assert (
        admin_client.post(
            "/api/batches/99999/adjust",
            json={"quantity_delta": 1, "reason": "Fix"},
        ).status_code
        == 404
    )

    # Schema validation: blank reason, quantity_delta=0 on adjust, missing target on dispense
    assert (
        admin_client.post(
            "/api/stock/movements",
            json={
                "batch_id": soon_batch.id,
                "movement_type": "in",
                "quantity_delta": 1,
                "reason": "   ",
            },
        ).status_code
        == 422
    )
    assert (
        admin_client.post(
            f"/api/batches/{soon_batch.id}/adjust",
            json={"quantity_delta": 0, "reason": "No change"},
        ).status_code
        == 422
    )
    assert (
        admin_client.post(
            "/api/stock/dispense",
            json={"quantity": 2, "reason": "Missing target"},
        ).status_code
        == 422
    )

    # Dispense by batch_id: 404, medicine mismatch 400, expired 409, allow_expired=True 201
    assert (
        admin_client.post(
            "/api/stock/dispense",
            json={"batch_id": 99999, "quantity": 1, "reason": "Missing"},
        ).status_code
        == 404
    )
    assert (
        admin_client.post(
            "/api/stock/dispense",
            json={"medicine_id": 99999, "quantity": 1, "reason": "Missing med"},
        ).status_code
        == 404
    )
    assert (
        admin_client.post(
            "/api/stock/dispense",
            json={
                "medicine_id": other_med.id,
                "batch_id": soon_batch.id,
                "quantity": 1,
                "reason": "Mismatch",
            },
        ).status_code
        == 400
    )
    assert (
        admin_client.post(
            "/api/stock/dispense",
            json={
                "batch_id": expired_batch.id,
                "quantity": 2,
                "reason": "Expired blocked",
                "reference_date": ref.isoformat(),
            },
        ).status_code
        == 409
    )
    direct_disp = admin_client.post(
        "/api/stock/dispense",
        json={
            "medicine_id": med.id,
            "batch_id": expired_batch.id,
            "quantity": 3,
            "reason": "Quarantine disposal",
            "reference": "   ",
            "allow_expired": True,
            "reference_date": ref.isoformat(),
        },
    )
    assert direct_disp.status_code == 201
    assert direct_disp.json()["total_dispensed"] == 3
    assert direct_disp.json()["movements"][0]["reference"] is None
    assert direct_disp.json()["movements"][0]["quantity_after"] == 7

    # Service-level validation on list_movements
    for kwargs in [
        {"page": 0},
        {"page_size": 0},
        {"page_size": 101},
        {"sort_dir": "sideways"},
        {"movement_type": "transfer"},
        {"date_from": date(2026, 12, 10), "date_to": date(2026, 12, 1)},
    ]:
        with pytest.raises(ValidationDomainError):
            stock_service.list_movements(db_session, **kwargs)  # type: ignore[arg-type]
