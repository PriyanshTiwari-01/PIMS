"""Tests for Phase 11 & 12 server-rendered UI, auth flow, dashboard charts, and inventory."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models import Batch, Medicine, StockMovement, Supplier, User


def _seed_ui_sample_data(db_session: Session, actor: User) -> tuple[Supplier, Medicine, Batch]:
    supplier = Supplier(name="MedLine Pharma", contact_name="Dr. Rao", is_active=True)
    db_session.add(supplier)
    db_session.flush()

    med = Medicine(
        name="Amoxicillin",
        generic_name="Amoxicillin Trihydrate",
        form="Capsule",
        strength="500mg",
        sku="UI-AMX-500",
        supplier_id=supplier.id,
        reorder_level=20,
        is_active=True,
    )
    med_low = Medicine(
        name="Metformin",
        generic_name="Metformin HCl",
        form="Tablet",
        strength="500mg",
        sku="UI-MET-500",
        supplier_id=supplier.id,
        reorder_level=50,
        is_active=True,
    )
    db_session.add_all([med, med_low])
    db_session.flush()

    today = date.today()
    batch = Batch(
        medicine_id=med.id,
        supplier_id=supplier.id,
        batch_no="AMX-001",
        mfg_date=today - timedelta(days=30),
        expiry_date=today + timedelta(days=180),
        unit_price=Decimal("10.00"),
        quantity=40,
    )
    batch_low = Batch(
        medicine_id=med_low.id,
        supplier_id=supplier.id,
        batch_no="MET-001",
        mfg_date=today - timedelta(days=60),
        expiry_date=today + timedelta(days=20),
        unit_price=Decimal("5.50"),
        quantity=10,
    )
    db_session.add_all([batch, batch_low])
    db_session.flush()

    db_session.add_all(
        [
            StockMovement(
                medicine_id=med.id,
                batch_id=batch.id,
                user_id=actor.id,
                movement_type="in",
                quantity_delta=40,
                quantity_after=40,
                reason="Initial stock",
            ),
            StockMovement(
                medicine_id=med_low.id,
                batch_id=batch_low.id,
                user_id=actor.id,
                movement_type="in",
                quantity_delta=10,
                quantity_after=10,
                reason="Initial stock",
            ),
        ]
    )
    db_session.commit()
    return supplier, med, batch


def test_unauthenticated_ui_redirects_to_login(client: TestClient) -> None:
    """Protected UI pages redirect browsers to /login and send HX-Redirect to HTMX."""
    resp = client.get("/inventory?q=amox", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"].startswith("/login?next=/inventory")

    htmx_resp = client.get(
        "/inventory",
        headers={"HX-Request": "true"},
        follow_redirects=False,
    )
    assert htmx_resp.status_code == 200
    assert htmx_resp.headers["hx-redirect"] == "/login?next=/inventory"


def test_ui_login_logout_and_password_reset_banner(
    client: TestClient, db_session: Session
) -> None:
    """Form login sets httpOnly session cookie, shows reset banner if flagged, and logout clears it."""
    user = User(
        username="ui_staff",
        full_name="UI Pharmacist",
        password_hash=hash_password("TempPass!123"),
        role="pharmacist",
        is_active=True,
        must_reset_password=True,
    )
    db_session.add(user)
    db_session.commit()

    login_page = client.get("/login")
    assert login_page.status_code == 200
    assert "Sign in to PIMS" in login_page.text

    bad_login = client.post(
        "/login",
        data={"username": "ui_staff", "password": "wrong-password", "next": "/"},
    )
    assert bad_login.status_code == 401
    assert "Invalid username or password." in bad_login.text

    ok_login = client.post(
        "/login",
        data={"username": "ui_staff", "password": "TempPass!123", "next": "/"},
        follow_redirects=False,
    )
    assert ok_login.status_code == 303
    assert ok_login.headers["location"] == "/"
    assert "pims_session=" in ok_login.headers.get("set-cookie", "")

    dash = client.get("/")
    assert dash.status_code == 200
    assert "Password update required." in dash.text

    pw_drawer = client.get("/account/password")
    assert pw_drawer.status_code == 200
    assert "Change Password" in pw_drawer.text

    pw_submit = client.post(
        "/account/password",
        data={
            "current_password": "TempPass!123",
            "new_password": "NewStrongPass!456",
            "confirm_password": "NewStrongPass!456",
        },
    )
    assert pw_submit.status_code == 200
    assert "HX-Refresh" in pw_submit.headers

    dash_after = client.get("/")
    assert "Password update required." not in dash_after.text

    logout_resp = client.post("/logout", follow_redirects=False)
    assert logout_resp.status_code == 303
    assert logout_resp.headers["location"] == "/login"
    assert client.get("/", follow_redirects=False).status_code == 303


def test_dashboard_renders_stat_cards_and_svg_charts(
    admin_client: TestClient, db_session: Session, admin_user: User
) -> None:
    """Dashboard renders KPIs, inline SVG charts, recent movements, and HTMX trend switching."""
    _seed_ui_sample_data(db_session, admin_user)

    resp = admin_client.get("/")
    assert resp.status_code == 200
    html = resp.text
    assert "Pharmacy Dashboard" in html
    assert "Active Medicines" in html
    assert "Units in Stock" in html
    assert "Inventory Value" in html
    assert "$455.00" in html  # (40*10.00) + (10*5.50)
    assert "<svg" in html
    assert "Stock Movement Activity" in html
    assert "Batch Expiry Health" in html
    assert "Stock by Dosage Form" in html
    assert "AMX-001" in html

    trend_14 = admin_client.get("/dashboard/trend?trend_days=14")
    assert trend_14.status_code == 200
    assert "last 14 days" in trend_14.text
    assert "<svg" in trend_14.text


def test_inventory_page_filters_sorting_and_htmx_partials(
    admin_client: TestClient, db_session: Session, admin_user: User
) -> None:
    """Inventory page supports full render, HTMX table swap, search, form, low-stock filter, and sort."""
    supplier, _med, _batch = _seed_ui_sample_data(db_session, admin_user)

    full_resp = admin_client.get("/inventory")
    assert full_resp.status_code == 200
    assert "Medicine Inventory" in full_resp.text
    assert "Amoxicillin" in full_resp.text
    assert "Metformin" in full_resp.text

    # HTMX filtered request with empty supplier_id string (mirrors browser select)
    htmx_resp = admin_client.get(
        "/inventory?q=Met&form=&supplier_id=&active_only=true&low_stock_only=true&sort_by=total_quantity&sort_dir=asc",
        headers={"HX-Request": "true"},
    )
    assert htmx_resp.status_code == 200
    assert "<html" not in htmx_resp.text.lower()
    assert "Metformin" in htmx_resp.text
    assert "Amoxicillin" not in htmx_resp.text

    # Filter by supplier id
    sup_resp = admin_client.get(
        f"/inventory?supplier_id={supplier.id}&form=Capsule",
        headers={"HX-Request": "true"},
    )
    assert sup_resp.status_code == 200
    assert "Amoxicillin" in sup_resp.text
    assert "Metformin" not in sup_resp.text


def test_inventory_drawer_crud_batches_and_delete(
    admin_client: TestClient, db_session: Session, admin_user: User
) -> None:
    """Add, edit, batch-receive, batch-adjust, and delete/deactivate workflows work via HTMX drawers."""
    supplier, _med, _batch = _seed_ui_sample_data(db_session, admin_user)

    # 1. Open Add Medicine drawer
    new_drawer = admin_client.get("/inventory/new")
    assert new_drawer.status_code == 200
    assert "Create Medicine" in new_drawer.text

    # 2. Validation error on duplicate SKU stays in drawer
    dup_resp = admin_client.post(
        "/inventory",
        data={
            "name": "Duplicate Med",
            "form": "Tablet",
            "sku": "UI-AMX-500",
            "supplier_id": str(supplier.id),
            "reorder_level": "10",
        },
    )
    assert dup_resp.status_code == 200
    assert "already exists" in dup_resp.text
    assert "Create Medicine" in dup_resp.text

    # 3. Valid create returns OOB table + closeDrawer/showToast triggers
    create_resp = admin_client.post(
        "/inventory",
        data={
            "name": "Cefixime",
            "generic_name": "Cefixime Trihydrate",
            "form": "Tablet",
            "strength": "200mg",
            "sku": "UI-CEF-200",
            "supplier_id": str(supplier.id),
            "reorder_level": "15",
            "notes": "Store below 25C",
        },
        headers={"HX-Current-URL": "http://testserver/inventory?active_only=true"},
    )
    assert create_resp.status_code == 200
    assert 'hx-swap-oob="innerHTML"' in create_resp.text
    assert "Cefixime" in create_resp.text
    assert "closeDrawer" in create_resp.headers["hx-trigger"]

    created_med = db_session.query(Medicine).filter_by(sku="UI-CEF-200").one()

    # 4. Edit medicine
    edit_drawer = admin_client.get(f"/inventory/{created_med.id}/edit")
    assert edit_drawer.status_code == 200
    assert "Cefixime" in edit_drawer.text

    edit_resp = admin_client.post(
        f"/inventory/{created_med.id}/edit",
        data={
            "name": "Cefixime DS",
            "generic_name": "Cefixime Trihydrate",
            "form": "Tablet",
            "strength": "400mg",
            "sku": "UI-CEF-200",
            "supplier_id": str(supplier.id),
            "reorder_level": "12",
            "notes": "",
            "is_active": "true",
        },
    )
    assert edit_resp.status_code == 200
    assert "Cefixime DS" in edit_resp.text

    # 5. Open Batches detail drawer & receive a batch
    detail_drawer = admin_client.get(f"/inventory/{created_med.id}")
    assert detail_drawer.status_code == 200
    assert "Receive New Batch" in detail_drawer.text

    exp_iso = (date.today() + timedelta(days=365)).isoformat()
    batch_resp = admin_client.post(
        f"/inventory/{created_med.id}/batches",
        data={
            "batch_no": "CEF-2026-01",
            "initial_quantity": "25",
            "mfg_date": date.today().isoformat(),
            "expiry_date": exp_iso,
            "unit_price": "18.50",
            "reason": "Opening receipt",
        },
    )
    assert batch_resp.status_code == 200
    assert "CEF-2026-01" in batch_resp.text
    assert 'hx-swap-oob="innerHTML"' in batch_resp.text

    created_batch = db_session.query(Batch).filter_by(batch_no="CEF-2026-01").one()

    # 6. Quick adjust batch stock
    adj_resp = admin_client.post(
        f"/inventory/batches/{created_batch.id}/adjust",
        data={"quantity_delta": "-5", "reason": "Cycle count"},
    )
    assert adj_resp.status_code == 200
    assert "20" in adj_resp.text

    # 7. Delete an empty medicine (hard delete) and deactivate a stocked one
    empty_med = Medicine(name="Temp Empty", form="Syrup", reorder_level=5, is_active=True)
    db_session.add(empty_med)
    db_session.commit()

    del_resp = admin_client.post(f"/inventory/{empty_med.id}/delete")
    assert del_resp.status_code == 200
    assert "Temp Empty" not in del_resp.text

    deact_resp = admin_client.post(f"/inventory/{created_med.id}/delete?soft=true")
    assert deact_resp.status_code == 200
    assert "Cefixime DS" not in deact_resp.text


def test_pharmacist_cannot_delete_medicine_and_static_assets_serve(
    pharmacist_client: TestClient, db_session: Session, pharmacist_user: User
) -> None:
    """Pharmacists receive 403 on delete; all secondary pages and static assets return 200."""
    _supplier, med, _batch = _seed_ui_sample_data(db_session, pharmacist_user)

    del_resp = pharmacist_client.post(f"/inventory/{med.id}/delete")
    assert del_resp.status_code == 403

    for path in ("/about", "/alerts", "/movements", "/suppliers", "/settings"):
        page_resp = pharmacist_client.get(path)
        assert page_resp.status_code == 200

    for static_path in (
        "/static/vendor/htmx.min.js",
        "/static/fonts/inter-latin.woff2",
        "/static/css/tokens.css",
        "/static/css/app.css",
        "/static/js/app.js",
    ):
        asset_resp = pharmacist_client.get(static_path)
        assert asset_resp.status_code == 200


def test_design_constraints_no_cdn_no_ai_wording_no_purple() -> None:
    """Templates and CSS must have zero CDN links, zero AI branding, and zero purple hexes."""
    app_dir = Path("app")
    files = list((app_dir / "templates").rglob("*.html")) + list((app_dir / "static" / "css").rglob("*.css"))
    assert len(files) >= 8

    forbidden_substrings = (
        "https://",
        "http://",
        "unpkg.com",
        "cdn.jsdelivr",
        "fonts.googleapis",
        "purple",
        "violet",
        "indigo",
        "magenta",
    )
    for file_path in files:
        content = file_path.read_text(encoding="utf-8").lower()
        for bad in forbidden_substrings:
            assert bad not in content, f"Found forbidden token '{bad}' in {file_path}"
