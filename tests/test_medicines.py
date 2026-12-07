"""Tests for Phase 5 medicine service layer and CRUD/search/sort/pagination API."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import Batch, Medicine, StockMovement, Supplier, User


def _seed_catalog(db: Session, actor: User) -> tuple[Supplier, Supplier]:
    sup1 = Supplier(name="MedLine Pharma", email="orders@medline.example")
    sup2 = Supplier(name="Apex Supply", email="sales@apex.example")
    db.add_all([sup1, sup2])
    db.flush()

    today = date(2026, 12, 5)
    m1 = Medicine(
        name="Amoxicillin",
        generic_name="Amoxicillin Trihydrate",
        form="Capsule",
        strength="500mg",
        sku="SKU-AMX-500",
        supplier_id=sup1.id,
        reorder_level=20,
    )
    m2 = Medicine(
        name="Paracetamol",
        generic_name="Acetaminophen",
        form="Tablet",
        strength="650mg",
        sku="SKU-PCM-650",
        supplier_id=sup2.id,
        reorder_level=50,
    )
    m3 = Medicine(
        name="Metformin",
        generic_name="Metformin HCl",
        form="Tablet",
        strength="500mg",
        sku="SKU-MET-500",
        supplier_id=sup1.id,
        reorder_level=30,
    )
    m4 = Medicine(
        name="Cetirizine",
        generic_name="Cetirizine Hydrochloride",
        form="Tablet",
        strength="10mg",
        sku="SKU-CTZ-10",
        supplier_id=sup2.id,
        reorder_level=10,
        is_active=False,
    )
    db.add_all([m1, m2, m3, m4])
    db.flush()

    b1 = Batch(
        medicine_id=m1.id,
        supplier_id=sup1.id,
        batch_no="B-AMX-1",
        expiry_date=today + timedelta(days=90),
        unit_price=Decimal("10.00"),
        quantity=15,  # <= reorder_level 20 (low stock)
    )
    b2 = Batch(
        medicine_id=m2.id,
        supplier_id=sup2.id,
        batch_no="B-PCM-1",
        expiry_date=today + timedelta(days=180),
        unit_price=Decimal("4.00"),
        quantity=100,  # > reorder_level 50
    )
    b3 = Batch(
        medicine_id=m2.id,
        supplier_id=sup2.id,
        batch_no="B-PCM-0",
        expiry_date=today + timedelta(days=10),
        unit_price=Decimal("3.80"),
        quantity=0,  # 0 stock so earliest_expiry should prefer active batch B-PCM-1
    )
    db.add_all([b1, b2, b3])
    db.flush()

    db.add_all(
        [
            StockMovement(
                medicine_id=m1.id,
                batch_id=b1.id,
                user_id=actor.id,
                movement_type="in",
                quantity_delta=15,
                quantity_after=15,
                reason="Initial stock",
            ),
            StockMovement(
                medicine_id=m2.id,
                batch_id=b2.id,
                user_id=actor.id,
                movement_type="in",
                quantity_delta=100,
                quantity_after=100,
                reason="Initial stock",
            ),
        ]
    )
    db.commit()
    return sup1, sup2


def test_medicines_require_authentication(client) -> None:
    """Unauthenticated requests to /api/medicines return 401."""
    assert client.get("/api/medicines").status_code == 401
    assert (
        client.post("/api/medicines", json={"name": "Test", "form": "Tablet"}).status_code
        == 401
    )


def test_medicine_crud_and_role_permissions(
    client, db_session: Session, admin_user: User, pharmacist_user: User
) -> None:
    """Pharmacists can create/read/update medicines; only admins can delete."""
    sup1, _ = _seed_catalog(db_session, admin_user)

    # Pharmacist login
    assert (
        client.post(
            "/api/auth/login",
            json={"username": pharmacist_user.username, "password": "PharmPass!123"},
        ).status_code
        == 200
    )

    create_resp = client.post(
        "/api/medicines",
        json={
            "name": "  Ibuprofen  ",
            "generic_name": "Ibuprofen",
            "form": "Tablet",
            "strength": "400mg",
            "sku": "SKU-IBU-400",
            "supplier_id": sup1.id,
            "reorder_level": 12,
        },
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["name"] == "Ibuprofen"
    assert created["supplier_name"] == "MedLine Pharma"
    assert created["total_quantity"] == 0
    assert created["is_low_stock"] is True

    # Duplicate SKU rejected (case-insensitive)
    dup = client.post(
        "/api/medicines",
        json={"name": "Dup", "form": "Tablet", "sku": "sku-ibu-400"},
    )
    assert dup.status_code == 409

    # Non-existent supplier rejected
    bad_sup = client.post(
        "/api/medicines",
        json={"name": "BadSup", "form": "Tablet", "supplier_id": 9999},
    )
    assert bad_sup.status_code == 404

    # Update clears nullable fields when explicitly set to null
    patch_resp = client.patch(
        f"/api/medicines/{created['id']}",
        json={"reorder_level": 0, "sku": None, "supplier_id": None},
    )
    assert patch_resp.status_code == 200
    patched = patch_resp.json()
    assert patched["reorder_level"] == 0
    assert patched["sku"] is None
    assert patched["supplier_id"] is None
    assert patched["supplier_name"] is None
    assert patched["is_low_stock"] is True  # 0 <= 0

    # Pharmacist cannot delete
    assert client.delete(f"/api/medicines/{created['id']}").status_code == 403

    # Admin can delete empty medicine without movements
    assert (
        client.post(
            "/api/auth/login",
            json={"username": admin_user.username, "password": "AdminPass!123"},
        ).status_code
        == 200
    )
    del_resp = client.delete(f"/api/medicines/{created['id']}")
    assert del_resp.status_code == 204
    assert client.get(f"/api/medicines/{created['id']}").status_code == 404


def test_medicine_search_filter_sort_and_pagination(
    admin_client, db_session: Session, admin_user: User
) -> None:
    """Search, filters, sorting, and pagination return accurate totals and ordering."""
    sup1, sup2 = _seed_catalog(db_session, admin_user)

    # Search by generic name / supplier / SKU
    by_generic = admin_client.get("/api/medicines", params={"q": "acetaminophen"})
    assert by_generic.status_code == 200
    assert [m["name"] for m in by_generic.json()["items"]] == ["Paracetamol"]

    by_supplier = admin_client.get("/api/medicines", params={"q": "MedLine"})
    assert by_supplier.status_code == 200
    assert [m["name"] for m in by_supplier.json()["items"]] == [
        "Amoxicillin",
        "Metformin",
    ]

    # Filter by form & low_stock_only & active_only
    tablets = admin_client.get("/api/medicines", params={"form": "tablet"})
    assert tablets.status_code == 200
    assert [m["name"] for m in tablets.json()["items"]] == [
        "Metformin",
        "Paracetamol",
    ]

    inactive = admin_client.get("/api/medicines", params={"active_only": False})
    assert inactive.status_code == 200
    assert [m["name"] for m in inactive.json()["items"]] == ["Cetirizine"]

    low_stock = admin_client.get("/api/medicines", params={"low_stock_only": True})
    assert low_stock.status_code == 200
    assert [m["name"] for m in low_stock.json()["items"]] == [
        "Amoxicillin",
        "Metformin",
    ]

    # Sort by total_quantity desc
    by_qty = admin_client.get(
        "/api/medicines", params={"sort_by": "total_quantity", "sort_dir": "desc"}
    )
    assert by_qty.status_code == 200
    assert [(m["name"], m["total_quantity"]) for m in by_qty.json()["items"]] == [
        ("Paracetamol", 100),
        ("Amoxicillin", 15),
        ("Metformin", 0),
    ]

    # Sort by earliest_expiry asc: Amoxicillin (90d) -> Paracetamol (180d active batch) -> Metformin (None)
    by_exp = admin_client.get(
        "/api/medicines", params={"sort_by": "earliest_expiry", "sort_dir": "asc"}
    )
    assert by_exp.status_code == 200
    items_exp = by_exp.json()["items"]
    assert [m["name"] for m in items_exp] == ["Amoxicillin", "Paracetamol", "Metformin"]
    assert items_exp[1]["earliest_expiry"] == (
        date(2026, 12, 5) + timedelta(days=180)
    ).isoformat()

    # Pagination
    page1 = admin_client.get("/api/medicines", params={"page": 1, "page_size": 2})
    assert page1.status_code == 200
    p1 = page1.json()
    assert p1["total"] == 3
    assert p1["total_pages"] == 2
    assert [m["name"] for m in p1["items"]] == ["Amoxicillin", "Metformin"]

    page2 = admin_client.get("/api/medicines", params={"page": 2, "page_size": 2})
    assert page2.status_code == 200
    assert [m["name"] for m in page2.json()["items"]] == ["Paracetamol"]

    # Filter by supplier_id
    sup2_items = admin_client.get("/api/medicines", params={"supplier_id": sup2.id})
    assert [m["name"] for m in sup2_items.json()["items"]] == ["Paracetamol"]
    assert sup1.id != sup2.id


def test_medicine_delete_protects_stock_and_history(
    admin_client, db_session: Session, admin_user: User
) -> None:
    """Hard delete fails when stock or movement history exists; soft=true deactivates."""
    _seed_catalog(db_session, admin_user)
    items = admin_client.get("/api/medicines", params={"q": "Amoxicillin"}).json()["items"]
    amox_id = items[0]["id"]

    # Has stock > 0 -> 409
    resp = admin_client.delete(f"/api/medicines/{amox_id}")
    assert resp.status_code == 409

    # Even if batch quantity becomes 0, movement history blocks hard delete
    batch = db_session.query(Batch).filter(Batch.medicine_id == amox_id).one()
    batch.quantity = 0
    db_session.commit()
    resp2 = admin_client.delete(f"/api/medicines/{amox_id}")
    assert resp2.status_code == 409

    # Soft delete succeeds
    soft_resp = admin_client.delete(f"/api/medicines/{amox_id}", params={"soft": True})
    assert soft_resp.status_code == 204
    fetched = admin_client.get(f"/api/medicines/{amox_id}").json()
    assert fetched["is_active"] is False

    # Idempotent soft-delete on already inactive medicine returns 204
    assert admin_client.delete(f"/api/medicines/{amox_id}", params={"soft": True}).status_code == 204
    assert admin_client.delete("/api/medicines/99999").status_code == 404


def test_medicine_validation_and_sort_edge_cases(
    admin_client, db_session: Session, admin_user: User
) -> None:
    """Cover service validation, null guards on update, blank fields, and all sort fields."""
    import pytest

    from app.core.exceptions import ValidationDomainError
    from app.services import medicine_service

    _seed_catalog(db_session, admin_user)

    # Service-level pagination and sort validation
    for kwargs in [
        {"page": 0},
        {"page_size": 0},
        {"page_size": 101},
        {"sort_dir": "sideways"},
        {"sort_by": "unknown_col"},
    ]:
        with pytest.raises(ValidationDomainError):
            medicine_service.list_medicines(db_session, **kwargs)  # type: ignore[arg-type]

    # active_only=None returns both active and inactive (4 total)
    all_res = medicine_service.list_medicines(db_session, active_only=None)
    assert all_res.total == 4

    # All sort options work cleanly
    for sort_by in ("form", "reorder_level", "created_at", "updated_at", "earliest_expiry"):
        resp = admin_client.get(
            "/api/medicines", params={"sort_by": sort_by, "sort_dir": "desc"}
        )
        assert resp.status_code == 200

    # Blank required strings rejected on create & update (422)
    assert (
        admin_client.post(
            "/api/medicines", json={"name": "   ", "form": "Tablet"}
        ).status_code
        == 422
    )
    first_id = all_res.items[0].id
    assert (
        admin_client.patch(
            f"/api/medicines/{first_id}", json={"name": "   "}
        ).status_code
        == 422
    )
    assert (
        admin_client.patch(
            f"/api/medicines/{first_id}", json={"form": "   "}
        ).status_code
        == 422
    )

    # Updating nonexistent medicine -> 404; setting non-nullable fields to null -> 400
    assert (
        admin_client.patch("/api/medicines/99999", json={"name": "Missing"}).status_code
        == 404
    )
    for field in ("name", "form", "reorder_level", "is_active"):
        null_resp = admin_client.patch(
            f"/api/medicines/{first_id}", json={field: None}
        )
        assert null_resp.status_code == 400

    # No-op update returns 200 without errors
    noop = admin_client.patch(f"/api/medicines/{first_id}", json={})
    assert noop.status_code == 200
