"""Adversarial edge-case, validation, RBAC, and injection tests for PIMS."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models import Batch, Medicine, StockMovement, Supplier, User


def _seed_adversarial_data(
    db: Session, actor: User
) -> tuple[Supplier, Medicine, Batch, Medicine]:
    sup = Supplier(name="Adv Pharma", email="adv@pharma.example")
    db.add(sup)
    db.flush()

    med_with_mov = Medicine(
        name="Amoxicillin",
        generic_name="Amoxicillin Trihydrate",
        form="Capsule",
        strength="500mg",
        sku="ADV-AMX-500",
        supplier_id=sup.id,
        reorder_level=10,
        is_active=True,
    )
    med_empty = Medicine(
        name="Paracetamol",
        generic_name="Acetaminophen",
        form="Tablet",
        strength="650mg",
        sku="ADV-PCM-650",
        supplier_id=sup.id,
        reorder_level=10,
        is_active=True,
    )
    db.add_all([med_with_mov, med_empty])
    db.flush()

    today = date.today()
    batch = Batch(
        medicine_id=med_with_mov.id,
        supplier_id=sup.id,
        batch_no="ADV-LOT-1",
        mfg_date=today - timedelta(days=30),
        expiry_date=today + timedelta(days=180),
        unit_price=Decimal("10.00"),
        quantity=20,
    )
    db.add(batch)
    db.flush()

    db.add(
        StockMovement(
            medicine_id=med_with_mov.id,
            batch_id=batch.id,
            user_id=actor.id,
            movement_type="in",
            quantity_delta=20,
            quantity_after=20,
            reason="Initial adversarial stock",
        )
    )
    db.commit()
    return sup, med_with_mov, batch, med_empty


def test_invalid_dates_across_api_and_ui(
    admin_client: TestClient, db_session: Session, admin_user: User
) -> None:
    """Invalid date formats, impossible calendar dates, and reversed ranges are rejected cleanly."""
    _, med, batch, _ = _seed_adversarial_data(db_session, admin_user)

    bad_dates = [
        "31-12-2027",
        "2027/12/31",
        "2026-02-29",  # 2026 is not a leap year
        "2026-04-31",
        "2026-13-01",
        "2027-01-01T10:00:00",
        "not-a-date",
        1700000000,
    ]
    for bad in bad_dates:
        resp = admin_client.post(
            "/api/batches",
            json={
                "medicine_id": med.id,
                "batch_no": f"BAD-DT-{str(bad)[:10]}",
                "expiry_date": bad,
                "unit_price": "5.00",
                "initial_quantity": 5,
            },
        )
        assert resp.status_code == 422, f"Expected 422 for expiry_date={bad!r}, got {resp.status_code}"

        patch_resp = admin_client.patch(
            f"/api/batches/{batch.id}",
            json={"mfg_date": bad},
        )
        assert patch_resp.status_code == 422, f"Expected 422 for mfg_date={bad!r}, got {patch_resp.status_code}"

    # StockDispenseRequest.reference_date rejects non-ISO / datetime strings
    for bad_ref in ("15-01-2027", "2026-02-30", "2026-01-01T12:00:00", 1700000000):
        disp = admin_client.post(
            "/api/stock/dispense",
            json={
                "medicine_id": med.id,
                "quantity": 1,
                "reason": "Test",
                "reference_date": bad_ref,
            },
        )
        assert disp.status_code == 422, f"Expected 422 for reference_date={bad_ref!r}, got {disp.status_code}"

    # Reversed date range on movements API -> 400
    rev = admin_client.get(
        "/api/stock/movements",
        params={"date_from": "2026-12-10", "date_to": "2026-12-01"},
    )
    assert rev.status_code == 400

    # UI batch creation with invalid date renders error in drawer (no 500)
    ui_bad = admin_client.post(
        f"/inventory/{med.id}/batches",
        data={
            "batch_no": "UI-BAD-DT",
            "initial_quantity": "5",
            "mfg_date": "2026-02-29",
            "expiry_date": "2028-01-01",
            "unit_price": "5.00",
        },
    )
    assert ui_bad.status_code == 200
    assert "banner-danger" in ui_bad.text

    # UI HTMX movements filter with reversed date range shows error banner in partial
    ui_rev = admin_client.get(
        "/movements?date_from=2026-12-10&date_to=2026-12-01",
        headers={"HX-Request": "true"},
    )
    assert ui_rev.status_code == 200
    assert "cannot be after" in ui_rev.text


def test_expiry_before_or_equal_manufacture_date(
    admin_client: TestClient, db_session: Session, admin_user: User
) -> None:
    """Expiry date before or equal to manufacture date is rejected on create, update, UI, and CSV."""
    _, med, batch, _ = _seed_adversarial_data(db_session, admin_user)

    for exp in ("2026-05-01", "2026-04-30"):
        resp = admin_client.post(
            "/api/batches",
            json={
                "medicine_id": med.id,
                "batch_no": f"EXP-ORD-{exp}",
                "mfg_date": "2026-05-01",
                "expiry_date": exp,
                "unit_price": "5.00",
                "initial_quantity": 5,
            },
        )
        assert resp.status_code == 422

    # Update mfg_date to >= existing expiry_date -> 400
    bad_mfg = admin_client.patch(
        f"/api/batches/{batch.id}",
        json={"mfg_date": batch.expiry_date.isoformat()},
    )
    assert bad_mfg.status_code == 400

    # Update both to invalid order -> 400 or 422
    bad_both = admin_client.patch(
        f"/api/batches/{batch.id}",
        json={"mfg_date": "2028-05-01", "expiry_date": "2028-04-01"},
    )
    assert bad_both.status_code in (400, 422)

    # UI drawer rejects expiry <= mfg_date cleanly
    ui_resp = admin_client.post(
        f"/inventory/{med.id}/batches",
        data={
            "batch_no": "UI-EXP-BEFORE-MFG",
            "initial_quantity": "5",
            "mfg_date": "2027-06-01",
            "expiry_date": "2027-05-01",
            "unit_price": "5.00",
        },
    )
    assert ui_resp.status_code == 200
    assert "expiry_date must be after mfg_date" in ui_resp.text


def test_negative_zero_and_overflow_quantities(
    admin_client: TestClient, db_session: Session, admin_user: User
) -> None:
    """Negative, zero, over-stock, and huge overflow integer quantities are rejected cleanly."""
    _, med, batch, _ = _seed_adversarial_data(db_session, admin_user)

    # Negative initial_quantity / unit_price / reorder_level
    assert (
        admin_client.post(
            "/api/batches",
            json={
                "medicine_id": med.id,
                "batch_no": "NEG-QTY",
                "expiry_date": (date.today() + timedelta(days=90)).isoformat(),
                "initial_quantity": -1,
            },
        ).status_code
        == 422
    )
    assert (
        admin_client.post(
            "/api/batches",
            json={
                "medicine_id": med.id,
                "batch_no": "NEG-PRICE",
                "expiry_date": (date.today() + timedelta(days=90)).isoformat(),
                "unit_price": "-0.01",
            },
        ).status_code
        == 422
    )
    assert (
        admin_client.post(
            "/api/medicines",
            json={"name": "NegReorder", "form": "Tablet", "reorder_level": -1},
        ).status_code
        == 422
    )

    # Zero or negative dispense quantity -> 422
    for qty in (0, -5):
        assert (
            admin_client.post(
                "/api/stock/dispense",
                json={"medicine_id": med.id, "quantity": qty, "reason": "Test"},
            ).status_code
            == 422
        )

    # Zero or wrong-sign movement -> 422
    assert (
        admin_client.post(
            "/api/stock/movements",
            json={"batch_id": batch.id, "movement_type": "adjust", "quantity_delta": 0, "reason": "Zero"},
        ).status_code
        == 422
    )

    # UI quick adjust below zero in medicine detail drawer shows error banner (not 500 or raw JSON 409)
    ui_over_adj = admin_client.post(
        f"/inventory/batches/{batch.id}/adjust",
        data={"quantity_delta": "-999", "reason": "Too negative"},
    )
    assert ui_over_adj.status_code == 200
    assert "Insufficient stock" in ui_over_adj.text

    # UI movements/adjust with mode="in" and qty=0 or negative
    ui_in_zero = admin_client.post(
        "/movements/adjust",
        data={"batch_id": str(batch.id), "mode": "in", "quantity_value": "0", "reason": "Zero"},
    )
    assert ui_in_zero.status_code == 200
    assert "banner-danger" in ui_in_zero.text

    # Huge integers (> 64-bit SQLite INTEGER) must fail with 400/422, never 500 OverflowError
    huge_int = 10**20
    assert (
        admin_client.post(
            "/api/medicines",
            json={"name": "HugeReorder", "form": "Tablet", "reorder_level": huge_int},
        ).status_code
        == 422
    )
    assert (
        admin_client.post(
            "/api/batches",
            json={
                "medicine_id": med.id,
                "batch_no": "HUGE-QTY",
                "expiry_date": (date.today() + timedelta(days=90)).isoformat(),
                "initial_quantity": huge_int,
            },
        ).status_code
        == 422
    )
    assert (
        admin_client.post(
            "/api/stock/dispense",
            json={"medicine_id": med.id, "quantity": huge_int, "reason": "Huge"},
        ).status_code
        == 422
    )
    assert (
        admin_client.post(
            f"/api/batches/{batch.id}/adjust",
            json={"new_quantity": huge_int, "reason": "Huge"},
        ).status_code
        == 422
    )
    assert (
        admin_client.post(
            "/api/stock/movements",
            json={
                "batch_id": batch.id,
                "movement_type": "in",
                "quantity_delta": huge_int,
                "reason": "Huge",
            },
        ).status_code
        == 422
    )
    assert admin_client.get(f"/api/medicines/{huge_int}").status_code in (404, 422)
    assert admin_client.get("/api/medicines", params={"page": huge_int}).status_code == 422
    assert admin_client.get("/inventory", params={"supplier_id": str(huge_int)}).status_code == 200
    assert admin_client.get("/inventory", params={"page": huge_int}).status_code == 422

    # Huge integers in CSV import fail row validation cleanly (400), never 500
    huge_csv = (
        "name,form,reorder_level,batch_no,expiry_date,quantity\n"
        f"HugeCsvMed,Tablet,{huge_int},HC-1,2028-01-01,{huge_int}\n"
    ).encode("utf-8")
    assert (
        admin_client.post(
            "/api/data/import/csv",
            files={"file": ("huge.csv", huge_csv, "text/csv")},
        ).status_code
        == 400
    )


def test_blank_names_and_required_fields(
    admin_client: TestClient, db_session: Session, admin_user: User
) -> None:
    """Blank or whitespace-only names, forms, batch numbers, and reasons are rejected."""
    _, med, batch, _ = _seed_adversarial_data(db_session, admin_user)

    for blank in ("", "   ", "\t\n"):
        assert (
            admin_client.post(
                "/api/medicines", json={"name": blank, "form": "Tablet"}
            ).status_code
            == 422
        )
        assert (
            admin_client.post(
                "/api/medicines", json={"name": "Valid", "form": blank}
            ).status_code
            == 422
        )
        assert (
            admin_client.post("/api/suppliers", json={"name": blank}).status_code == 422
        )
        assert (
            admin_client.post(
                "/api/batches",
                json={
                    "medicine_id": med.id,
                    "batch_no": blank,
                    "expiry_date": (date.today() + timedelta(days=90)).isoformat(),
                },
            ).status_code
            == 422
        )
        assert (
            admin_client.post(
                f"/api/batches/{batch.id}/adjust",
                json={"quantity_delta": 1, "reason": blank},
            ).status_code
            == 422
        )

    # UI blank medicine name stays in drawer with error
    ui_blank_med = admin_client.post(
        "/inventory",
        data={"name": "   ", "form": "Tablet", "reorder_level": "10"},
    )
    assert ui_blank_med.status_code == 200
    assert "must not be blank" in ui_blank_med.text


def test_very_long_strings_across_endpoints(
    admin_client: TestClient, db_session: Session, admin_user: User
) -> None:
    """Overlong fields are rejected at schema/CSV boundaries and long search/notes do not 500."""
    _, med, batch, _ = _seed_adversarial_data(db_session, admin_user)

    # Exceeding column max lengths -> 422
    assert (
        admin_client.post(
            "/api/medicines", json={"name": "A" * 161, "form": "Tablet"}
        ).status_code
        == 422
    )
    assert (
        admin_client.post(
            "/api/medicines", json={"name": "Ok", "form": "F" * 61}
        ).status_code
        == 422
    )
    assert (
        admin_client.post(
            "/api/medicines", json={"name": "Ok", "form": "Tab", "sku": "S" * 65}
        ).status_code
        == 422
    )
    assert (
        admin_client.post("/api/suppliers", json={"name": "S" * 151}).status_code == 422
    )
    assert (
        admin_client.post(
            "/api/batches",
            json={
                "medicine_id": med.id,
                "batch_no": "B" * 81,
                "expiry_date": (date.today() + timedelta(days=90)).isoformat(),
            },
        ).status_code
        == 422
    )
    assert (
        admin_client.post(
            f"/api/batches/{batch.id}/adjust",
            json={"quantity_delta": 1, "reason": "R" * 256},
        ).status_code
        == 422
    )
    assert (
        admin_client.post(
            "/api/medicines",
            json={"name": "LongNotes", "form": "Tablet", "notes": "N" * 2001},
        ).status_code
        == 422
    )
    assert (
        admin_client.post(
            "/api/suppliers",
            json={"name": "LongAddrSup", "address": "A" * 2001},
        ).status_code
        == 422
    )

    # CSV import supplier > 150 chars must fail row validation (matches Supplier.name String(150))
    long_sup = "X" * 155
    csv_body = (
        "name,form,supplier,batch_no,expiry_date,quantity\n"
        f"LongSupMed,Tablet,{long_sup},LS-1,2028-01-01,10\n"
    ).encode("utf-8")
    csv_resp = admin_client.post(
        "/api/data/import/csv",
        files={"file": ("long_sup.csv", csv_body, "text/csv")},
    )
    assert csv_resp.status_code == 400
    assert any("150" in err["message"] for err in csv_resp.json()["errors"])

    # Very long search query does not crash
    long_q = "x" * 5000
    assert admin_client.get("/api/medicines", params={"q": long_q}).status_code == 200
    assert admin_client.get("/api/batches", params={"q": long_q}).status_code == 200
    assert admin_client.get("/api/stock/movements", params={"q": long_q}).status_code == 200
    assert admin_client.get("/api/suppliers", params={"q": long_q}).status_code == 200
    assert admin_client.get("/api/alerts", params={"q": long_q}).status_code == 200


def test_duplicate_batch_numbers_and_delete_medicine_with_movements(
    admin_client: TestClient, db_session: Session, admin_user: User
) -> None:
    """Duplicate batch numbers conflict per medicine (409) and movement history blocks hard delete."""
    _, med_with_mov, batch, med_empty = _seed_adversarial_data(db_session, admin_user)
    future_exp = (date.today() + timedelta(days=365)).isoformat()

    # Duplicate batch_no (case & whitespace insensitive) on same medicine -> 409
    for dup_no in ("ADV-LOT-1", "adv-lot-1", "  adv-lot-1  "):
        dup = admin_client.post(
            "/api/batches",
            json={
                "medicine_id": med_with_mov.id,
                "batch_no": dup_no,
                "expiry_date": future_exp,
                "initial_quantity": 0,
            },
        )
        assert dup.status_code == 409

    # Same batch_no on DIFFERENT medicine succeeds -> 201
    other = admin_client.post(
        "/api/batches",
        json={
            "medicine_id": med_empty.id,
            "batch_no": "ADV-LOT-1",
            "expiry_date": future_exp,
            "initial_quantity": 0,
        },
    )
    assert other.status_code == 201

    # Deleting medicine with stock > 0 -> 409
    assert admin_client.delete(f"/api/medicines/{med_with_mov.id}").status_code == 409

    # Dispense all 20 units so stock == 0, still cannot hard delete because of movements -> 409
    disp = admin_client.post(
        "/api/stock/dispense",
        json={"medicine_id": med_with_mov.id, "quantity": 20, "reason": "Clear stock"},
    )
    assert disp.status_code == 201
    assert admin_client.delete(f"/api/medicines/{med_with_mov.id}").status_code == 409

    # UI delete of medicine with stock movements returns warning toast and preserves medicine
    ui_del = admin_client.post(f"/inventory/{med_with_mov.id}/delete")
    assert ui_del.status_code == 200
    assert "Amoxicillin" in ui_del.text
    assert "Cannot hard-delete" in ui_del.headers["hx-trigger"]

    # Clean up empty batch on med_empty (qty=0, 0 movements), then hard-delete med_empty -> 204
    assert admin_client.delete(f"/api/medicines/{med_empty.id}").status_code == 204
    assert admin_client.get(f"/api/medicines/{med_empty.id}").status_code == 404
    assert batch.id is not None


def test_pharmacist_blocked_from_all_admin_actions(
    pharmacist_client: TestClient,
    db_session: Session,
    pharmacist_user: User,
    tmp_path: Path,
) -> None:
    """Pharmacists receive 403 on all admin-only API and UI endpoints."""
    sup, med, batch, _ = _seed_adversarial_data(db_session, pharmacist_user)

    # Admin-only API endpoints
    assert pharmacist_client.get("/api/users").status_code == 403
    assert (
        pharmacist_client.post(
            "/api/users",
            json={
                "username": "rogue_admin",
                "full_name": "Rogue",
                "password": "StrongPass!2026",
                "role": "admin",
            },
        ).status_code
        == 403
    )
    assert (
        pharmacist_client.patch(
            f"/api/users/{pharmacist_user.id}", json={"role": "admin"}
        ).status_code
        == 403
    )
    assert pharmacist_client.delete(f"/api/medicines/{med.id}").status_code == 403
    assert pharmacist_client.delete(f"/api/medicines/{med.id}?soft=true").status_code == 403
    assert pharmacist_client.delete(f"/api/batches/{batch.id}").status_code == 403
    assert pharmacist_client.delete(f"/api/suppliers/{sup.id}").status_code == 403
    assert pharmacist_client.delete(f"/api/suppliers/{sup.id}?soft=true").status_code == 403

    legacy_file = tmp_path / "dummy.db"
    conn = sqlite3.connect(legacy_file)
    conn.execute("CREATE TABLE USERS (ID INTEGER PRIMARY KEY, USERNAME TEXT, PASSWORD TEXT)")
    conn.commit()
    conn.close()
    assert (
        pharmacist_client.post(
            "/api/data/migrate-legacy",
            files={"file": ("dummy.db", legacy_file.read_bytes(), "application/octet-stream")},
        ).status_code
        == 403
    )

    # Admin-only UI endpoints
    assert pharmacist_client.post(f"/inventory/{med.id}/delete").status_code == 403
    assert pharmacist_client.post(f"/suppliers/{sup.id}/delete").status_code == 403
    assert pharmacist_client.get("/settings/users/new").status_code == 403
    assert (
        pharmacist_client.post(
            "/settings/users",
            data={
                "username": "rogue_ui",
                "full_name": "Rogue",
                "role": "admin",
                "password": "StrongPass!2026",
            },
        ).status_code
        == 403
    )
    assert pharmacist_client.get(f"/settings/users/{pharmacist_user.id}/edit").status_code == 403
    assert (
        pharmacist_client.post(
            f"/settings/users/{pharmacist_user.id}/edit",
            data={"full_name": "Hacked", "role": "admin", "is_active": "true"},
        ).status_code
        == 403
    )
    assert (
        pharmacist_client.post(
            "/settings/migrate-legacy",
            files={"file": ("dummy.db", legacy_file.read_bytes(), "application/octet-stream")},
        ).status_code
        == 403
    )


def test_sql_injection_and_like_wildcard_inputs_in_search(
    admin_client: TestClient, db_session: Session, admin_user: User
) -> None:
    """SQLi payloads and SQL LIKE wildcards (% / _) are treated literally and safely."""
    _seed_adversarial_data(db_session, admin_user)

    sqli_payloads = [
        "' OR '1'='1",
        "'; DROP TABLE medicines; --",
        "\" OR \"1\"=\"1\" --",
        "1 UNION SELECT username, password_hash FROM users --",
        "Amoxicillin' AND 1=1 --",
        "%",
        "%%%",
        "____",
        "\\",
        "<script>alert(1)</script>",
    ]

    for payload in sqli_payloads:
        meds = admin_client.get("/api/medicines", params={"q": payload})
        assert meds.status_code == 200
        assert meds.json()["total"] == 0, f"Unexpected match for q={payload!r}"

        batches = admin_client.get("/api/batches", params={"q": payload})
        assert batches.status_code == 200
        assert batches.json()["total"] == 0, f"Unexpected batch match for q={payload!r}"

        mvs = admin_client.get("/api/stock/movements", params={"q": payload})
        assert mvs.status_code == 200
        assert mvs.json()["total"] == 0, f"Unexpected movement match for q={payload!r}"

        sups = admin_client.get("/api/suppliers", params={"q": payload})
        assert sups.status_code == 200
        assert sups.json()["total"] == 0, f"Unexpected supplier match for q={payload!r}"

        alerts = admin_client.get("/api/alerts", params={"q": payload})
        assert alerts.status_code == 200
        assert len(alerts.json()["low_stock"]) == 0
        assert len(alerts.json()["expiry"]) == 0

    # Verify XSS payload in UI search is HTML-escaped
    xss_ui = admin_client.get("/inventory", params={"q": "<script>alert(1)</script>"})
    assert xss_ui.status_code == 200
    assert "<script>alert(1)</script>" not in xss_ui.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in xss_ui.text

    # Literal % and _ in stored names match only matching items when escaped
    db_session.add(
        Medicine(
            name="Hydrocortisone 1% Cream",
            form="Cream",
            sku="HYD_1_PCT",
            reorder_level=5,
            is_active=True,
        )
    )
    db_session.commit()

    pct_match = admin_client.get("/api/medicines", params={"q": "1%"})
    assert pct_match.status_code == 200
    assert [m["name"] for m in pct_match.json()["items"]] == ["Hydrocortisone 1% Cream"]

    underscore_match = admin_client.get("/api/medicines", params={"q": "HYD_1"})
    assert underscore_match.status_code == 200
    assert [m["name"] for m in underscore_match.json()["items"]] == ["Hydrocortisone 1% Cream"]

    # Verify tables are intact after SQLi attempts
    count = db_session.execute(text("SELECT COUNT(*) FROM medicines")).scalar_one()
    assert count == 3
