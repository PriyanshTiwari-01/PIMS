"""Tests for Phase 9 CSV export/import and legacy inventory.db migration."""

from __future__ import annotations

import csv
import io
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import verify_password
from app.migrate_legacy import main as migrate_cli_main
from app.models import Batch, Medicine, StockMovement, Supplier, User
from app.services.legacy_migration import migrate_legacy_db, parse_legacy_date


def _create_legacy_inventory_db(db_path: Path) -> Path:
    """Create a clean legacy Tkinter-era inventory.db fixture for testing."""
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE USERS (
                ID INTEGER PRIMARY KEY AUTOINCREMENT,
                USERNAME TEXT UNIQUE NOT NULL,
                PASSWORD TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE MEDICINES (
                ID INTEGER PRIMARY KEY AUTOINCREMENT,
                NAME TEXT NOT NULL,
                BATCH_NO TEXT NOT NULL,
                FORM TEXT NOT NULL,
                MANUFACTURED_DATE TEXT,
                EXPIRY_DATE TEXT NOT NULL,
                PRICE REAL,
                QUANTITY INTEGER
            )
            """
        )
        conn.execute(
            "INSERT INTO USERS (USERNAME, PASSWORD) VALUES (?, ?)",
            ("legacy_admin", "admin123"),
        )
        conn.execute(
            "INSERT INTO USERS (USERNAME, PASSWORD) VALUES (?, ?)",
            ("dispense_user", "secret99"),
        )
        # Note: same (NAME, FORM) with two different batches, DD-MM-YYYY dates, plus one bad row
        rows = [
            ("Amoxicillin", "AMX-01", "Capsule", "10-01-2026", "10-01-2028", 12.5, 40),
            ("Amoxicillin", "AMX-02", "Capsule", None, "15-06-2027", 13.0, 15),
            ("Paracetamol", "PCM-09", "Tablet", "05-03-2026", "05-03-2029", 4.25, 0),
            ("Broken Med", "BAD-01", "Syrup", "01-01-2026", "not-a-date", 8.0, 10),
        ]
        conn.executemany(
            """
            INSERT INTO MEDICINES (NAME, BATCH_NO, FORM, MANUFACTURED_DATE, EXPIRY_DATE, PRICE, QUANTITY)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


def test_data_endpoints_enforce_auth_and_roles(client, pharmacist_user: User) -> None:
    """Data endpoints require auth; legacy migration endpoint requires admin role."""
    assert client.get("/api/data/export/csv").status_code == 401
    assert (
        client.post(
            "/api/data/import/csv",
            files={"file": ("inv.csv", b"name,form\n", "text/csv")},
        ).status_code
        == 401
    )

    assert (
        client.post(
            "/api/auth/login",
            json={"username": pharmacist_user.username, "password": "PharmPass!123"},
        ).status_code
        == 200
    )
    assert client.get("/api/data/export/csv").status_code == 200
    assert (
        client.post(
            "/api/data/migrate-legacy",
            files={"file": ("inventory.db", b"sqlite", "application/octet-stream")},
        ).status_code
        == 403
    )


def test_csv_import_validation_dry_run_and_ledger_safe_adjust(
    admin_client, db_session: Session
) -> None:
    """CSV import validates strictly, supports dry-run, and logs StockMovements on create/adjust."""
    # Strict rejection on legacy DD-MM-YYYY date rolls back everything
    bad_csv = (
        "name,form,strength,sku,supplier,reorder_level,batch_no,mfg_date,expiry_date,unit_price,quantity\n"
        "Ibuprofen,Tablet,400mg,CSV-IBU,MedLine CSV,15,IBU-01,2026-01-01,2028-01-01,5.50,30\n"
        "Cetirizine,Tablet,10mg,CSV-CTZ,MedLine CSV,10,CTZ-01,01-01-2026,31-12-2027,3.00,20\n"
    ).encode("utf-8")

    bad_resp = admin_client.post(
        "/api/data/import/csv",
        files={"file": ("inventory.csv", bad_csv, "text/csv")},
    )
    assert bad_resp.status_code == 400
    bad_body = bad_resp.json()
    assert len(bad_body["errors"]) == 1
    assert bad_body["errors"][0]["row_number"] == 3
    assert db_session.scalar(select(Medicine).where(Medicine.sku == "CSV-IBU")) is None

    # Valid CSV with dry_run=true does not persist
    good_csv = (
        "name,form,strength,sku,supplier,reorder_level,batch_no,mfg_date,expiry_date,unit_price,quantity\n"
        "Ibuprofen,Tablet,400mg,CSV-IBU,MedLine CSV,15,IBU-01,2026-01-01,2028-01-01,5.50,30\n"
        "Cetirizine,Tablet,10mg,CSV-CTZ,MedLine CSV,10,CTZ-01,2026-02-01,2028-02-01,3.00,0\n"
    ).encode("utf-8")

    dry_resp = admin_client.post(
        "/api/data/import/csv",
        params={"dry_run": True},
        files={"file": ("inventory.csv", good_csv, "text/csv")},
    )
    assert dry_resp.status_code == 200
    dry_data = dry_resp.json()
    assert dry_data["dry_run"] is True
    assert dry_data["medicines_created"] == 2
    assert dry_data["batches_created"] == 2
    assert dry_data["stock_movements_created"] == 1
    assert db_session.scalar(select(Medicine).where(Medicine.sku == "CSV-IBU")) is None

    # Real import persists medicines, supplier, batches, and 1 'in' movement (for qty=30)
    imp_resp = admin_client.post(
        "/api/data/import/csv",
        files={"file": ("batch1.csv", good_csv, "text/csv")},
    )
    assert imp_resp.status_code == 200
    imp_data = imp_resp.json()
    assert imp_data["suppliers_created"] == 1
    assert imp_data["medicines_created"] == 2
    assert imp_data["batches_created"] == 2
    assert imp_data["stock_movements_created"] == 1

    # Re-importing with updated quantity and on_duplicate_batch=adjust writes 'adjust' movement
    adj_csv = (
        "name,form,strength,sku,supplier,reorder_level,batch_no,mfg_date,expiry_date,unit_price,quantity\n"
        "Ibuprofen,Tablet,400mg,CSV-IBU,MedLine CSV,15,IBU-01,2026-01-01,2028-01-01,5.50,45\n"
    ).encode("utf-8")
    adj_resp = admin_client.post(
        "/api/data/import/csv",
        params={"on_duplicate_batch": "adjust"},
        files={"file": ("recount.csv", adj_csv, "text/csv")},
    )
    assert adj_resp.status_code == 200
    assert adj_resp.json()["batches_adjusted"] == 1
    assert adj_resp.json()["stock_movements_created"] == 1

    db_session.expire_all()
    ibu_batch = db_session.scalar(select(Batch).where(Batch.batch_no == "IBU-01"))
    assert ibu_batch is not None and ibu_batch.quantity == 45
    movements = list(
        db_session.scalars(
            select(StockMovement)
            .where(StockMovement.batch_id == ibu_batch.id)
            .order_by(StockMovement.id.asc())
        ).all()
    )
    assert [(m.movement_type, m.quantity_delta, m.quantity_after) for m in movements] == [
        ("in", 30, 30),
        ("adjust", 15, 45),
    ]


def test_csv_export_inventory_and_movements_roundtrip(
    admin_client, db_session: Session, admin_user: User
) -> None:
    """Exported CSVs contain expected ISO columns and movement ledger rows."""
    sup = Supplier(name="Export Pharma")
    db_session.add(sup)
    db_session.flush()
    med = Medicine(
        name="Azithromycin",
        form="Tablet",
        strength="500mg",
        sku="EXP-AZM",
        supplier_id=sup.id,
        reorder_level=10,
    )
    db_session.add(med)
    db_session.flush()
    batch = Batch(
        medicine_id=med.id,
        supplier_id=sup.id,
        batch_no="AZM-99",
        mfg_date=date(2026, 1, 15),
        expiry_date=date(2028, 1, 15),
        unit_price=Decimal("14.50"),
        quantity=25,
    )
    db_session.add(batch)
    db_session.flush()
    db_session.add(
        StockMovement(
            medicine_id=med.id,
            batch_id=batch.id,
            user_id=admin_user.id,
            movement_type="in",
            quantity_delta=25,
            quantity_after=25,
            reason="Opening",
            reference="REF-1",
        )
    )
    db_session.commit()

    inv_resp = admin_client.get("/api/data/export/csv", params={"scope": "inventory"})
    assert inv_resp.status_code == 200
    assert "text/csv" in inv_resp.headers["content-type"]
    inv_rows = list(csv.DictReader(io.StringIO(inv_resp.text)))
    assert len(inv_rows) == 1
    assert inv_rows[0]["name"] == "Azithromycin"
    assert inv_rows[0]["expiry_date"] == "2028-01-15"
    assert inv_rows[0]["unit_price"] == "14.50"
    assert inv_rows[0]["quantity"] == "25"

    mv_resp = admin_client.get("/api/data/export/csv", params={"scope": "movements"})
    assert mv_resp.status_code == 200
    mv_rows = list(csv.DictReader(io.StringIO(mv_resp.text)))
    assert len(mv_rows) == 1
    assert mv_rows[0]["batch_no"] == "AZM-99"
    assert mv_rows[0]["movement_type"] == "in"
    assert mv_rows[0]["quantity_delta"] == "25"


def test_legacy_inventory_db_migration_and_idempotency(
    tmp_path: Path, client, db_session: Session, admin_user: User
) -> None:
    """Legacy migration converts DD-MM-YYYY to ISO dates, hashes passwords with forced reset, and writes movements."""
    assert parse_legacy_date("15-03-2027") == date(2027, 3, 15)
    assert parse_legacy_date("") is None

    legacy_path = _create_legacy_inventory_db(tmp_path / "inventory.db")

    # Dry run does not mutate target database
    dry_report = migrate_legacy_db(db_session, legacy_path, actor=admin_user, dry_run=True)
    db_session.rollback()
    assert dry_report.users_migrated == 2
    assert dry_report.medicines_created == 2
    assert dry_report.batches_created == 3
    assert dry_report.stock_movements_created == 2
    assert len(dry_report.errors) == 1
    assert db_session.scalar(select(Medicine).where(Medicine.name == "Amoxicillin")) is None

    # Upload via admin API endpoint
    assert (
        client.post(
            "/api/auth/login",
            json={"username": admin_user.username, "password": "AdminPass!123"},
        ).status_code
        == 200
    )
    upload_resp = client.post(
        "/api/data/migrate-legacy",
        files={"file": ("inventory.db", legacy_path.read_bytes(), "application/octet-stream")},
    )
    assert upload_resp.status_code == 200
    rep = upload_resp.json()
    assert rep["users_migrated"] == 2
    assert rep["medicines_created"] == 2
    assert rep["batches_created"] == 3
    assert rep["stock_movements_created"] == 2
    assert len(rep["errors"]) == 1

    # Verify migrated users have Argon2id hashes and must_reset_password=True
    db_session.expire_all()
    migrated_user = db_session.scalar(select(User).where(User.username == "dispense_user"))
    assert migrated_user is not None
    assert migrated_user.must_reset_password is True
    assert migrated_user.role == "pharmacist"
    assert migrated_user.password_hash != "secret99"
    assert verify_password(migrated_user.password_hash, "secret99") is True

    # Migrated user can log in and receives must_reset_password=True
    login_resp = client.post(
        "/api/auth/login",
        json={"username": "dispense_user", "password": "secret99"},
    )
    assert login_resp.status_code == 200
    assert login_resp.json()["user"]["must_reset_password"] is True

    # Verify consolidated Medicine + ISO dates + StockMovements
    amox = db_session.scalar(select(Medicine).where(Medicine.name == "Amoxicillin"))
    assert amox is not None
    amox_batches = list(
        db_session.scalars(
            select(Batch).where(Batch.medicine_id == amox.id).order_by(Batch.batch_no.asc())
        ).all()
    )
    assert len(amox_batches) == 2
    assert amox_batches[0].mfg_date == date(2026, 1, 10)
    assert amox_batches[0].expiry_date == date(2028, 1, 10)
    assert amox_batches[1].mfg_date is None
    assert amox_batches[1].expiry_date == date(2027, 6, 15)

    # Idempotent re-run skips existing users and batches without duplicating movements
    rerun = migrate_legacy_db(db_session, legacy_path, actor=admin_user)
    assert rerun.users_migrated == 0
    assert rerun.users_skipped == 2
    assert rerun.batches_created == 0
    assert rerun.batches_skipped == 3
    assert rerun.stock_movements_created == 0

    # CLI missing file returns non-zero exit code
    assert migrate_cli_main([str(tmp_path / "does_not_exist.db")]) == 1
