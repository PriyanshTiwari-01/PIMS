"""Tests for Phase 6 batches, ISO date validation, expiry classification, and FEFO."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.dates import classify_expiry, expiry_window_bounds, parse_iso_date
from app.models import Medicine, StockMovement, Supplier, User


def _create_med_and_supplier(db: Session) -> tuple[Medicine, Supplier]:
    supplier = Supplier(name="Batch Test Pharma")
    db.add(supplier)
    db.flush()

    med = Medicine(
        name="Ceftriaxone",
        form="Injection",
        strength="1g",
        sku="SKU-CEF-1G",
        supplier_id=supplier.id,
        reorder_level=10,
    )
    db.add(med)
    db.commit()
    db.refresh(med)
    db.refresh(supplier)
    return med, supplier


def test_iso_date_parsing_and_expiry_classification() -> None:
    """ISO dates parse strictly and classify_expiry maps 0/30/60/90/expired boundaries."""
    ref = date(2026, 12, 5)
    assert parse_iso_date("2027-01-15") == date(2027, 1, 15)
    assert parse_iso_date(ref) == ref

    for bad in ("15-01-2027", "2027/01/15", "2026-02-30", "not-a-date"):
        with pytest.raises(ValueError):
            parse_iso_date(bad)

    assert classify_expiry(ref - timedelta(days=1), reference_date=ref) == ("expired", -1)
    assert classify_expiry(ref, reference_date=ref) == ("expiring_30", 0)
    assert classify_expiry(ref + timedelta(days=30), reference_date=ref) == ("expiring_30", 30)
    assert classify_expiry(ref + timedelta(days=31), reference_date=ref) == ("expiring_60", 31)
    assert classify_expiry(ref + timedelta(days=60), reference_date=ref) == ("expiring_60", 60)
    assert classify_expiry(ref + timedelta(days=61), reference_date=ref) == ("expiring_90", 61)
    assert classify_expiry(ref + timedelta(days=90), reference_date=ref) == ("expiring_90", 90)
    assert classify_expiry(ref + timedelta(days=91), reference_date=ref) == ("ok", 91)

    with pytest.raises(ValueError):
        expiry_window_bounds("invalid_bucket", reference_date=ref)


def test_create_batch_iso_validation_and_initial_stock_movement(
    admin_client, db_session: Session
) -> None:
    """Creating a batch validates ISO dates and records an 'in' StockMovement when qty > 0."""
    med, supplier = _create_med_and_supplier(db_session)

    # Reject legacy DD-MM-YYYY format
    legacy_fmt = admin_client.post(
        "/api/batches",
        json={
            "medicine_id": med.id,
            "batch_no": "CEF-BAD-1",
            "mfg_date": "01-01-2026",
            "expiry_date": "31-12-2027",
            "unit_price": "15.00",
            "initial_quantity": 25,
        },
    )
    assert legacy_fmt.status_code == 422

    # Reject expiry_date <= mfg_date
    bad_order = admin_client.post(
        "/api/batches",
        json={
            "medicine_id": med.id,
            "batch_no": "CEF-BAD-2",
            "mfg_date": "2027-05-01",
            "expiry_date": "2027-05-01",
            "unit_price": "15.00",
            "initial_quantity": 10,
        },
    )
    assert bad_order.status_code == 422

    # Valid batch creation inherits supplier_id and writes StockMovement
    created = admin_client.post(
        "/api/batches",
        json={
            "medicine_id": med.id,
            "batch_no": "CEF-2026-A",
            "mfg_date": "2026-06-01",
            "expiry_date": "2028-06-01",
            "unit_price": "22.50",
            "initial_quantity": 40,
            "reason": "Supplier invoice #884",
            "reference": "INV-884",
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["supplier_id"] == supplier.id
    assert body["supplier_name"] == "Batch Test Pharma"
    assert body["quantity"] == 40
    assert body["expiry_date"] == "2028-06-01"

    movements = list(
        db_session.scalars(
            select(StockMovement).where(StockMovement.batch_id == body["id"])
        ).all()
    )
    assert len(movements) == 1
    assert movements[0].movement_type == "in"
    assert movements[0].quantity_delta == 40
    assert movements[0].quantity_after == 40
    assert movements[0].reference == "INV-884"

    # Duplicate batch number (case-insensitive) for same medicine fails with 409
    dup = admin_client.post(
        "/api/batches",
        json={
            "medicine_id": med.id,
            "batch_no": "cef-2026-a",
            "expiry_date": "2028-07-01",
            "unit_price": "22.50",
            "initial_quantity": 0,
        },
    )
    assert dup.status_code == 409

    # Medicine aggregated total_quantity reflects new batch
    med_resp = admin_client.get(f"/api/medicines/{med.id}")
    assert med_resp.status_code == 200
    assert med_resp.json()["total_quantity"] == 40
    assert med_resp.json()["is_low_stock"] is False


def test_batch_update_forbids_direct_quantity_and_validates_dates(
    admin_client, db_session: Session
) -> None:
    """PATCH /api/batches/{id} forbids overwriting quantity and validates ISO date order."""
    med, _ = _create_med_and_supplier(db_session)
    create_resp = admin_client.post(
        "/api/batches",
        json={
            "medicine_id": med.id,
            "batch_no": "CEF-EDIT-1",
            "mfg_date": "2026-01-10",
            "expiry_date": "2027-12-31",
            "unit_price": "18.00",
            "initial_quantity": 0,
        },
    )
    assert create_resp.status_code == 201
    batch_id = create_resp.json()["id"]

    # Direct quantity overwrite must be rejected (422 extra_forbidden)
    overwrite_qty = admin_client.patch(
        f"/api/batches/{batch_id}", json={"quantity": 999}
    )
    assert overwrite_qty.status_code == 422

    # Updating expiry_date to <= existing mfg_date rejected (400)
    bad_exp = admin_client.patch(
        f"/api/batches/{batch_id}", json={"expiry_date": "2026-01-10"}
    )
    assert bad_exp.status_code == 400

    # Valid metadata update succeeds
    ok_patch = admin_client.patch(
        f"/api/batches/{batch_id}",
        json={"unit_price": "19.50", "expiry_date": "2028-01-31"},
    )
    assert ok_patch.status_code == 200
    assert ok_patch.json()["unit_price"] == "19.50"
    assert ok_patch.json()["expiry_date"] == "2028-01-31"


def test_batch_fefo_listing_expiry_filters_and_delete_protection(
    client, db_session: Session, admin_user: User, pharmacist_user: User
) -> None:
    """Batches sort FEFO, filter accurately across expiry buckets, and enforce delete rules."""
    med, _ = _create_med_and_supplier(db_session)
    ref = date(2026, 12, 5)

    assert (
        client.post(
            "/api/auth/login",
            json={"username": pharmacist_user.username, "password": "PharmPass!123"},
        ).status_code
        == 200
    )

    specs = [
        ("LOT-EXP", ref - timedelta(days=5), 5),
        ("LOT-30", ref + timedelta(days=15), 10),
        ("LOT-60", ref + timedelta(days=45), 12),
        ("LOT-90", ref + timedelta(days=80), 0),
        ("LOT-OK", ref + timedelta(days=180), 30),
    ]
    ids_by_lot: dict[str, int] = {}
    for lot, exp, qty in specs:
        r = client.post(
            "/api/batches",
            json={
                "medicine_id": med.id,
                "batch_no": lot,
                "expiry_date": exp.isoformat(),
                "unit_price": "10.00",
                "initial_quantity": qty,
            },
        )
        assert r.status_code == 201
        ids_by_lot[lot] = r.json()["id"]

    # Default FEFO order on /api/medicines/{id}/batches
    fefo = client.get(
        f"/api/medicines/{med.id}/batches",
        params={"reference_date": ref.isoformat()},
    )
    assert fefo.status_code == 200
    assert [b["batch_no"] for b in fefo.json()["items"]] == [
        "LOT-EXP",
        "LOT-30",
        "LOT-60",
        "LOT-90",
        "LOT-OK",
    ]

    # Expiry bucket filters
    for status_name, expected in [
        ("expired", ["LOT-EXP"]),
        ("expiring_30", ["LOT-30"]),
        ("expiring_60", ["LOT-60"]),
        ("expiring_90", ["LOT-90"]),
        ("expiring_soon", ["LOT-30", "LOT-60", "LOT-90"]),
        ("ok", ["LOT-OK"]),
    ]:
        resp = client.get(
            "/api/batches",
            params={"expiry_status": status_name, "reference_date": ref.isoformat()},
        )
        assert resp.status_code == 200
        assert [b["batch_no"] for b in resp.json()["items"]] == expected

    # in_stock_only excludes LOT-90 (qty=0)
    in_stock = client.get(
        "/api/batches",
        params={"in_stock_only": True, "reference_date": ref.isoformat()},
    )
    assert [b["batch_no"] for b in in_stock.json()["items"]] == [
        "LOT-EXP",
        "LOT-30",
        "LOT-60",
        "LOT-OK",
    ]

    # Pharmacist cannot delete batch (403)
    assert client.delete(f"/api/batches/{ids_by_lot['LOT-90']}").status_code == 403

    # Admin cannot delete batch with stock/movements (409), can delete empty LOT-90 (204)
    assert (
        client.post(
            "/api/auth/login",
            json={"username": admin_user.username, "password": "AdminPass!123"},
        ).status_code
        == 200
    )
    assert client.delete(f"/api/batches/{ids_by_lot['LOT-30']}").status_code == 409
    assert client.delete(f"/api/batches/{ids_by_lot['LOT-90']}").status_code == 204
    assert client.get(f"/api/batches/{ids_by_lot['LOT-90']}").status_code == 404


def test_batch_edge_cases_and_service_validation(
    admin_client, db_session: Session, admin_user: User
) -> None:
    """Cover batch search/sort, schema validation, null guards, and zero-stock history delete protection."""
    from app.core.exceptions import NotFoundError, ValidationDomainError
    from app.services import batch_service

    med, supplier = _create_med_and_supplier(db_session)
    ref = date(2026, 12, 5)

    # Create batch with explicit supplier_id=None (overrides medicine's default supplier)
    create_resp = admin_client.post(
        "/api/batches",
        json={
            "medicine_id": med.id,
            "supplier_id": None,
            "batch_no": "  CEF-EDGE-1  ",
            "mfg_date": "2026-01-01",
            "expiry_date": "2028-01-01",
            "unit_price": "15.25",
            "initial_quantity": 5,
            "reference": "   ",
        },
    )
    assert create_resp.status_code == 201
    b1 = create_resp.json()
    assert b1["batch_no"] == "CEF-EDGE-1"
    assert b1["supplier_id"] is None

    # Create second batch for duplicate-rename & sort coverage
    b2_resp = admin_client.post(
        "/api/batches",
        json={
            "medicine_id": med.id,
            "batch_no": "CEF-EDGE-2",
            "expiry_date": "2029-01-01",
            "unit_price": "20.00",
            "initial_quantity": 0,
        },
    )
    assert b2_resp.status_code == 201
    b2_id = b2_resp.json()["id"]

    # Schema validation errors (422): blank batch_no/reason, invalid date types
    assert (
        admin_client.post(
            "/api/batches",
            json={
                "medicine_id": med.id,
                "batch_no": "   ",
                "expiry_date": "2028-01-01",
            },
        ).status_code
        == 422
    )
    assert (
        admin_client.post(
            "/api/batches",
            json={
                "medicine_id": med.id,
                "batch_no": "CEF-BAD-REASON",
                "expiry_date": "2028-01-01",
                "reason": "   ",
            },
        ).status_code
        == 422
    )
    assert (
        admin_client.post(
            "/api/batches",
            json={
                "medicine_id": med.id,
                "batch_no": "CEF-BAD-TYPE",
                "mfg_date": 20260101,
                "expiry_date": 20280101,
            },
        ).status_code
        == 422
    )

    # NotFound on nonexistent medicine/supplier/batch
    assert (
        admin_client.post(
            "/api/batches",
            json={
                "medicine_id": 99999,
                "batch_no": "NO-MED",
                "expiry_date": "2028-01-01",
            },
        ).status_code
        == 404
    )
    assert (
        admin_client.post(
            "/api/batches",
            json={
                "medicine_id": med.id,
                "supplier_id": 99999,
                "batch_no": "NO-SUP",
                "expiry_date": "2028-01-01",
            },
        ).status_code
        == 404
    )
    assert admin_client.get("/api/medicines/99999/batches").status_code == 404
    assert admin_client.patch("/api/batches/99999", json={"unit_price": "10.00"}).status_code == 404
    assert admin_client.delete("/api/batches/99999").status_code == 404

    # Search, supplier filter, and sorting on /api/batches
    search_res = admin_client.get(
        "/api/batches",
        params={"q": "CEF-EDGE-1", "sort_by": "unit_price", "sort_dir": "desc"},
    )
    assert search_res.status_code == 200
    assert [b["batch_no"] for b in search_res.json()["items"]] == ["CEF-EDGE-1"]

    sup_res = admin_client.get("/api/batches", params={"supplier_id": supplier.id})
    assert sup_res.status_code == 200
    assert [b["batch_no"] for b in sup_res.json()["items"]] == ["CEF-EDGE-2"]

    # Update edge cases: null guards, duplicate batch_no conflict, blank batch_no, clearing mfg_date, no-op
    for null_payload in [{"batch_no": None}, {"expiry_date": None}, {"unit_price": None}]:
        assert admin_client.patch(f"/api/batches/{b1['id']}", json=null_payload).status_code == 400

    assert (
        admin_client.patch(f"/api/batches/{b1['id']}", json={"batch_no": "CEF-EDGE-2"}).status_code
        == 409
    )
    assert (
        admin_client.patch(f"/api/batches/{b1['id']}", json={"batch_no": "   "}).status_code == 422
    )
    assert (
        admin_client.patch(
            f"/api/batches/{b1['id']}", json={"mfg_date": 20260101}
        ).status_code
        == 422
    )
    # Clear mfg_date via empty string, plus rename & reassign supplier
    cleared = admin_client.patch(
        f"/api/batches/{b1['id']}",
        json={"mfg_date": "", "supplier_id": supplier.id, "batch_no": "  CEF-EDGE-1R  "},
    )
    assert cleared.status_code == 200
    assert cleared.json()["mfg_date"] is None
    assert cleared.json()["batch_no"] == "CEF-EDGE-1R"
    assert cleared.json()["supplier_id"] == supplier.id

    # No-op patch
    assert admin_client.patch(f"/api/batches/{b2_id}", json={}).status_code == 200

    # Reduce b1 quantity to 0 via adjust, then verify delete still blocked by movement history (409)
    adj = admin_client.post(
        f"/api/batches/{b1['id']}/adjust",
        json={"new_quantity": 0, "reason": "Empty out"},
    )
    assert adj.status_code == 201
    assert admin_client.delete(f"/api/batches/{b1['id']}").status_code == 409

    # Service-level validation checks
    for kwargs in [
        {"page": 0},
        {"page_size": 0},
        {"page_size": 101},
        {"sort_dir": "bad"},
        {"expiry_status": "bogus"},
        {"sort_by": "invalid"},
    ]:
        with pytest.raises(ValidationDomainError):
            batch_service.list_batches(db_session, reference_date=ref, **kwargs)  # type: ignore[arg-type]

    with pytest.raises(NotFoundError):
        batch_service.list_medicine_batches(db_session, medicine_id=99999)
