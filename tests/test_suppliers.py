"""Tests for supplier service and /api/suppliers endpoints."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Batch, Medicine, Supplier, User


def test_supplier_crud_search_and_delete_constraints(
    admin_client: TestClient,
    db_session: Session,
    admin_user: User,
) -> None:
    """Verify supplier CRUD, duplicate-name conflict, and linked-record delete protection."""
    create_resp = admin_client.post(
        "/api/suppliers",
        json={
            "name": "BioCare Pharma",
            "contact_name": "A. Mehta",
            "phone": "+1-555-0100",
            "email": "orders@biocare.example",
            "address": "10 Pharma Way",
        },
    )
    assert create_resp.status_code == 201
    sup_data = create_resp.json()
    sup_id = sup_data["id"]
    assert sup_data["name"] == "BioCare Pharma"
    assert sup_data["medicine_count"] == 0

    # Duplicate name (case-insensitive) -> 409
    dup_resp = admin_client.post("/api/suppliers", json={"name": "biocare pharma"})
    assert dup_resp.status_code == 409

    # List & search
    list_resp = admin_client.get("/api/suppliers?q=BioCare")
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 1

    # Update
    patch_resp = admin_client.patch(
        f"/api/suppliers/{sup_id}",
        json={"phone": "+1-555-0199", "notes": "Cold-chain certified"},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["phone"] == "+1-555-0199"

    # Link a medicine + batch
    med = Medicine(name="Cephalexin", form="Capsule", supplier_id=sup_id, reorder_level=10)
    db_session.add(med)
    db_session.flush()
    db_session.add(
        Batch(
            medicine_id=med.id,
            supplier_id=sup_id,
            batch_no="CEPH-01",
            expiry_date=date.today() + timedelta(days=200),
            unit_price=Decimal("7.50"),
            quantity=25,
        )
    )
    db_session.commit()

    detail_resp = admin_client.get(f"/api/suppliers/{sup_id}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["medicine_count"] == 1
    assert detail_resp.json()["batch_count"] == 1

    # Hard delete blocked when linked -> 409
    assert admin_client.delete(f"/api/suppliers/{sup_id}").status_code == 409

    # Soft deactivate succeeds
    assert admin_client.delete(f"/api/suppliers/{sup_id}?soft=true").status_code == 204
    assert admin_client.get(f"/api/suppliers/{sup_id}").json()["is_active"] is False

    # Unlinked supplier can be hard-deleted
    unlinked = Supplier(name="Temp Vendor", is_active=True)
    db_session.add(unlinked)
    db_session.commit()
    assert admin_client.delete(f"/api/suppliers/{unlinked.id}").status_code == 204
    assert admin_client.get(f"/api/suppliers/{unlinked.id}").status_code == 404


def test_pharmacist_supplier_permissions(
    pharmacist_client: TestClient,
    db_session: Session,
) -> None:
    """Pharmacists can list/create/update suppliers, but receive 403 on delete."""
    created = pharmacist_client.post("/api/suppliers", json={"name": "CareLine Supply"})
    assert created.status_code == 201
    sup_id = created.json()["id"]

    assert pharmacist_client.delete(f"/api/suppliers/{sup_id}").status_code == 403
