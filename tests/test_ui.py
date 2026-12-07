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


def test_alerts_page_filters_and_expired_write_off(
    admin_client: TestClient, db_session: Session, admin_user: User
) -> None:
    """Alerts page shows low-stock & expiry tables, filters via HTMX, and writes off expired batches."""
    supplier, _med, _batch = _seed_ui_sample_data(db_session, admin_user)
    expired_med = Medicine(
        name="Salbutamol",
        form="Inhaler",
        strength="100mcg",
        sku="UI-SLB-100",
        supplier_id=supplier.id,
        reorder_level=10,
        is_active=True,
    )
    db_session.add(expired_med)
    db_session.flush()
    expired_batch = Batch(
        medicine_id=expired_med.id,
        supplier_id=supplier.id,
        batch_no="SLB-EXP-01",
        mfg_date=date.today() - timedelta(days=400),
        expiry_date=date.today() - timedelta(days=5),
        unit_price=Decimal("15.00"),
        quantity=6,
    )
    db_session.add(expired_batch)
    db_session.commit()

    page = admin_client.get("/alerts")
    assert page.status_code == 200
    assert "Stock &amp; Expiry Alerts" in page.text
    assert "Metformin" in page.text
    assert "SLB-EXP-01" in page.text

    # HTMX bucket filter
    filtered = admin_client.get(
        "/alerts?bucket=expired&q=SLB",
        headers={"HX-Request": "true"},
    )
    assert filtered.status_code == 200
    assert "<html" not in filtered.text.lower()
    assert "SLB-EXP-01" in filtered.text
    assert "MET-001" not in filtered.text

    # Write off expired batch to 0 via ledger adjustment
    writeoff = admin_client.post(
        f"/alerts/batches/{expired_batch.id}/write-off",
        headers={"HX-Current-URL": "http://testserver/alerts?bucket=expired"},
    )
    assert writeoff.status_code == 200
    assert "Wrote off 6 expired units" in writeoff.headers["hx-trigger"]
    db_session.refresh(expired_batch)
    assert expired_batch.quantity == 0


def test_movements_page_dispense_and_adjust_drawers(
    admin_client: TestClient, db_session: Session, admin_user: User
) -> None:
    """Movements page supports filtering, FEFO dispense drawer, and batch adjust/receive drawer."""
    _supplier, med, batch = _seed_ui_sample_data(db_session, admin_user)

    full = admin_client.get("/movements")
    assert full.status_code == 200
    assert "Stock Movements Ledger" in full.text
    assert "AMX-001" in full.text

    # Invalid date range shows friendly banner
    bad_dates = admin_client.get("/movements?date_from=2026-12-10&date_to=2026-12-01")
    assert bad_dates.status_code == 200
    assert "cannot be after" in bad_dates.text

    # Open Dispense (FEFO) drawer and dispense 5 units of Amoxicillin
    disp_drawer = admin_client.get("/movements/dispense")
    assert disp_drawer.status_code == 200
    assert "Dispense Stock (FEFO)" in disp_drawer.text

    disp_resp = admin_client.post(
        "/movements/dispense",
        data={
            "medicine_id": str(med.id),
            "quantity": "5",
            "reason": "Outpatient Rx",
            "reference": "RX-1001",
        },
    )
    assert disp_resp.status_code == 200
    assert 'hx-swap-oob="innerHTML"' in disp_resp.text
    assert "RX-1001" in disp_resp.text
    assert "closeDrawer" in disp_resp.headers["hx-trigger"]

    # Open Adjust / Receive drawer and receive +15 units on AMX-001
    adj_drawer = admin_client.get("/movements/adjust")
    assert adj_drawer.status_code == 200
    assert "Adjust or Receive Batch Stock" in adj_drawer.text

    adj_resp = admin_client.post(
        "/movements/adjust",
        data={
            "batch_id": str(batch.id),
            "mode": "in",
            "quantity_value": "15",
            "reason": "Restock delivery",
            "reference": "PO-99",
        },
    )
    assert adj_resp.status_code == 200
    assert "PO-99" in adj_resp.text
    db_session.refresh(batch)
    assert batch.quantity == 50  # 40 - 5 + 15

    # HTMX filter for movement_type=out
    out_only = admin_client.get(
        "/movements?movement_type=out",
        headers={"HX-Request": "true"},
    )
    assert out_only.status_code == 200
    assert "Outpatient Rx" in out_only.text
    assert "Restock delivery" not in out_only.text


def test_suppliers_page_crud_drawers(
    admin_client: TestClient,
    db_session: Session,
    admin_user: User,
) -> None:
    """Suppliers page renders list, creates/edits via drawers, and handles deletes/deactivation."""
    supplier, _med, _batch = _seed_ui_sample_data(db_session, admin_user)

    page = admin_client.get("/suppliers")
    assert page.status_code == 200
    assert "Suppliers &amp; Distributors" in page.text
    assert "MedLine Pharma" in page.text

    # Open Add Supplier drawer & create
    new_drawer = admin_client.get("/suppliers/new")
    assert new_drawer.status_code == 200
    assert "Add Supplier" in new_drawer.text

    create_resp = admin_client.post(
        "/suppliers",
        data={
            "name": "Apex Distributors",
            "contact_name": "K. Verma",
            "phone": "+1-555-0222",
            "email": "sales@apex.example",
            "address": "42 Supply Ave",
            "notes": "",
        },
    )
    assert create_resp.status_code == 200
    assert "Apex Distributors" in create_resp.text
    assert "closeDrawer" in create_resp.headers["hx-trigger"]

    apex = db_session.query(Supplier).filter_by(name="Apex Distributors").one()

    # Edit supplier
    edit_drawer = admin_client.get(f"/suppliers/{apex.id}/edit")
    assert edit_drawer.status_code == 200
    edit_resp = admin_client.post(
        f"/suppliers/{apex.id}/edit",
        data={
            "name": "Apex Healthcare Distributors",
            "contact_name": "K. Verma",
            "phone": "+1-555-0299",
            "email": "sales@apex.example",
            "address": "42 Supply Ave",
            "notes": "Updated",
            "is_active": "true",
        },
    )
    assert edit_resp.status_code == 200
    assert "Apex Healthcare Distributors" in edit_resp.text

    # Admin deletes unlinked supplier & soft-deactivates linked supplier
    del_resp = admin_client.post(f"/suppliers/{apex.id}/delete")
    assert del_resp.status_code == 200
    assert "Apex Healthcare Distributors" not in del_resp.text

    deact_resp = admin_client.post(f"/suppliers/{supplier.id}/delete?soft=true")
    assert deact_resp.status_code == 200
    assert "MedLine Pharma" not in deact_resp.text


def test_pharmacist_settings_and_supplier_delete_rbac(
    pharmacist_client: TestClient,
    db_session: Session,
    pharmacist_user: User,
) -> None:
    """Pharmacists receive 403 on supplier delete and admin-only settings routes."""
    supplier, _med, _batch = _seed_ui_sample_data(db_session, pharmacist_user)

    assert pharmacist_client.post(f"/suppliers/{supplier.id}/delete").status_code == 403

    pharm_settings = pharmacist_client.get("/settings")
    assert pharm_settings.status_code == 200
    assert "Administrator tools hidden." in pharm_settings.text
    assert pharmacist_client.get("/settings/users/new").status_code == 403
    assert (
        pharmacist_client.post(
            "/settings/migrate-legacy",
            files={"file": ("inv.db", b"sqlite", "application/octet-stream")},
        ).status_code
        == 403
    )


def test_settings_csv_import_user_admin_and_legacy_migration(
    admin_client: TestClient,
    db_session: Session,
    tmp_path: Path,
) -> None:
    """Settings page supports CSV import, user management drawers, and legacy migration for admins."""
    import sqlite3

    admin_settings = admin_client.get("/settings")
    assert admin_settings.status_code == 200
    assert "User Accounts" in admin_settings.text
    assert "Legacy inventory.db Migration" in admin_settings.text

    # Create a new user via Settings drawer
    user_drawer = admin_client.get("/settings/users/new")
    assert user_drawer.status_code == 200
    create_user = admin_client.post(
        "/settings/users",
        data={
            "username": "night_pharm",
            "full_name": "Night Shift Pharmacist",
            "role": "pharmacist",
            "password": "TempUserPass!123",
            "must_reset_password": "true",
        },
    )
    assert create_user.status_code == 200
    assert "@night_pharm" in create_user.text
    assert "closeDrawer" in create_user.headers["hx-trigger"]

    # CSV import via Settings
    csv_payload = (
        "name,form,strength,sku,supplier,reorder_level,batch_no,mfg_date,expiry_date,unit_price,quantity\n"
        f"Azithromycin,Tablet,500mg,UI-AZM-500,MedLine Pharma,15,AZM-UI-1,2026-01-01,{(date.today() + timedelta(days=365)).isoformat()},9.50,30\n"
    ).encode("utf-8")
    csv_resp = admin_client.post(
        "/settings/import-csv",
        data={"on_duplicate_batch": "skip", "dry_run": "false"},
        files={"file": ("import.csv", csv_payload, "text/csv")},
    )
    assert csv_resp.status_code == 200
    assert "CSV Import Complete" in csv_resp.text
    assert "Batches created: 1" in csv_resp.text

    # Legacy DB migration via Settings
    legacy_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy_path)
    conn.execute("CREATE TABLE USERS (ID INTEGER PRIMARY KEY, USERNAME TEXT UNIQUE, PASSWORD TEXT)")
    conn.execute(
        "CREATE TABLE MEDICINES (ID INTEGER PRIMARY KEY, NAME TEXT, BATCH_NO TEXT, FORM TEXT, MANUFACTURED_DATE TEXT, EXPIRY_DATE TEXT, PRICE REAL, QUANTITY INTEGER)"
    )
    conn.execute("INSERT INTO USERS (USERNAME, PASSWORD) VALUES ('old_staff', 'pass123')")
    conn.execute(
        "INSERT INTO MEDICINES (NAME, BATCH_NO, FORM, MANUFACTURED_DATE, EXPIRY_DATE, PRICE, QUANTITY) VALUES ('Cetirizine', 'CTZ-99', 'Tablet', '01-02-2026', '01-02-2028', 2.5, 45)"
    )
    conn.commit()
    conn.close()

    mig_resp = admin_client.post(
        "/settings/migrate-legacy",
        data={"dry_run": "false"},
        files={"file": ("legacy.db", legacy_path.read_bytes(), "application/octet-stream")},
    )
    assert mig_resp.status_code == 200
    assert "Legacy Migration Complete" in mig_resp.text
    assert "Users migrated: 1" in mig_resp.text

    # Edit created user via Settings drawer
    created_user = db_session.query(User).filter_by(username="night_pharm").one()
    edit_user_drawer = admin_client.get(f"/settings/users/{created_user.id}/edit")
    assert edit_user_drawer.status_code == 200
    assert "Edit User @night_pharm" in edit_user_drawer.text

    edit_user_resp = admin_client.post(
        f"/settings/users/{created_user.id}/edit",
        data={
            "full_name": "Night Shift Lead",
            "role": "pharmacist",
            "is_active": "true",
            "must_reset_password": "false",
        },
    )
    assert edit_user_resp.status_code == 200
    assert "Night Shift Lead" in edit_user_resp.text

    # Invalid CSV triggers inline error banner without crashing
    bad_csv_resp = admin_client.post(
        "/settings/import-csv",
        data={"on_duplicate_batch": "skip", "dry_run": "true"},
        files={"file": ("bad.csv", b"\xff\xfe", "text/csv")},
    )
    assert bad_csv_resp.status_code == 200
    assert "UTF-8 encoded" in bad_csv_resp.text


def test_error_pages_empty_states_and_accessibility_landmarks(
    admin_client: TestClient,
    db_session: Session,
    admin_user: User,
) -> None:
    """Browser routes render HTML error pages, empty states, and accessibility landmarks."""
    # HTML 404 vs API JSON 404
    html_404 = admin_client.get("/nonexistent-pharmacy-route")
    assert html_404.status_code == 404
    assert "Page Not Found" in html_404.text
    assert "Go to Dashboard" in html_404.text

    api_404 = admin_client.get("/api/nonexistent-endpoint")
    assert api_404.status_code == 404
    assert api_404.json() == {"detail": "Not Found"}

    # Empty states on empty DB
    for path, expected_phrase in (
        ("/inventory?q=doesnotexist", "No medicines match these filters"),
        ("/alerts?q=doesnotexist", "No low-stock alerts"),
        ("/movements?q=doesnotexist", "No stock movements found"),
        ("/suppliers?q=doesnotexist", "No suppliers match these filters"),
    ):
        resp = admin_client.get(path)
        assert resp.status_code == 200
        assert expected_phrase in resp.text

    # Accessibility landmarks across core pages
    for path in ("/", "/inventory", "/alerts", "/movements", "/suppliers", "/settings", "/about"):
        resp = admin_client.get(path)
        assert resp.status_code == 200
        assert 'class="skip-link"' in resp.text
        assert 'id="main-content"' in resp.text
        assert 'aria-current="page"' in resp.text

    _seed_ui_sample_data(db_session, admin_user)
    inv = admin_client.get("/inventory")
    assert 'aria-sort="ascending"' in inv.text
    assert "/api/data/export/csv?scope=inventory" in inv.text

    # Ensure zero AI wording or sparkle glyphs in templates
    import re

    for tpl in Path("app/templates").rglob("*.html"):
        text = tpl.read_text(encoding="utf-8")
        assert not re.search(r"\bAI\b", text), f"Found standalone AI wording in {tpl}"
        assert "✨" not in text and "sparkle" not in text.lower()


def test_ui_admin_forced_password_change_on_default_password(
    client: TestClient, db_session: Session
) -> None:
    """Admin logging in with an obvious default password is forced onto /account/force-password."""
    admin = User(
        username="default_admin",
        full_name="Default Admin",
        password_hash=hash_password("admin123"),
        role="admin",
        is_active=True,
        must_reset_password=False,
    )
    db_session.add(admin)
    db_session.commit()

    # Default cookie_secure is False so Secure is not set on local HTTP login
    login_resp = client.post(
        "/login",
        data={"username": "default_admin", "password": "admin123", "next": "/"},
        follow_redirects=False,
    )
    assert login_resp.status_code == 303
    assert login_resp.headers["location"] == "/account/force-password"
    set_cookie = login_resp.headers.get("set-cookie", "")
    assert "HttpOnly" in set_cookie
    assert "Secure" not in set_cookie

    # Attempting to visit / or /inventory redirects to /account/force-password
    assert client.get("/", follow_redirects=False).headers["location"] == "/account/force-password"
    assert (
        client.get("/inventory", follow_redirects=False).headers["location"]
        == "/account/force-password"
    )
    htmx_redir = client.get("/inventory", headers={"HX-Request": "true"})
    assert htmx_redir.headers.get("hx-redirect") == "/account/force-password"

    force_page = client.get("/account/force-password")
    assert force_page.status_code == 200
    assert "Update Administrator Password" in force_page.text

    # Obvious default replacement rejected
    bad_reset = client.post(
        "/account/force-password",
        data={
            "current_password": "admin123",
            "new_password": "password123",
            "confirm_password": "password123",
        },
        follow_redirects=False,
    )
    assert bad_reset.status_code == 400
    assert "obvious default" in bad_reset.text

    # Valid strong password unlocks dashboard
    ok_reset = client.post(
        "/account/force-password",
        data={
            "current_password": "admin123",
            "new_password": "StrongAdminPass!2026",
            "confirm_password": "StrongAdminPass!2026",
        },
        follow_redirects=False,
    )
    assert ok_reset.status_code == 303
    assert ok_reset.headers["location"] == "/"

    dash = client.get("/")
    assert dash.status_code == 200
    assert "Pharmacy Dashboard" in dash.text


