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


def test_csv_export_and_import_edge_cases(
    admin_client, db_session: Session, admin_user: User
) -> None:
    """Cover CSV export filters, non-UTF8/empty/malformed CSVs, aliases, updates, and strict=False."""
    import pytest

    from app.core.exceptions import ValidationDomainError
    from app.services import data_service

    # Seed active medicine with batch, active empty medicine, and inactive medicine
    sup = Supplier(name="Edge Supplier")
    db_session.add(sup)
    db_session.flush()
    m_with_batch = Medicine(name="ActiveWithBatch", form="Tablet", sku="EDGE-1", is_active=True)
    m_empty = Medicine(name="ActiveEmpty", form="Syrup", sku="EDGE-2", is_active=True)
    m_inactive = Medicine(name="InactiveMed", form="Capsule", sku="EDGE-3", is_active=False)
    db_session.add_all([m_with_batch, m_empty, m_inactive])
    db_session.flush()
    b = Batch(
        medicine_id=m_with_batch.id,
        supplier_id=sup.id,
        batch_no="EDG-B1",
        expiry_date=date(2028, 5, 1),
        unit_price=Decimal("7.00"),
        quantity=10,
    )
    db_session.add(b)
    db_session.flush()
    db_session.add(
        StockMovement(
            medicine_id=m_with_batch.id,
            batch_id=b.id,
            user_id=admin_user.id,
            movement_type="in",
            quantity_delta=10,
            quantity_after=10,
            reason="Opening",
        )
    )
    db_session.commit()

    # Export inventory filters: include_empty_medicines=false & active_only=true/false
    active_non_empty = admin_client.get(
        "/api/data/export/csv",
        params={"include_empty_medicines": False, "active_only": True},
    )
    assert active_non_empty.status_code == 200
    rows_ane = list(csv.DictReader(io.StringIO(active_non_empty.text)))
    assert [r["name"] for r in rows_ane] == ["ActiveWithBatch"]

    inactive_only = admin_client.get(
        "/api/data/export/csv",
        params={"active_only": False},
    )
    assert inactive_only.status_code == 200
    rows_inact = list(csv.DictReader(io.StringIO(inactive_only.text)))
    assert [r["name"] for r in rows_inact] == ["InactiveMed"]

    # Export movements filtered by medicine_id & batch_id
    mv_filtered = admin_client.get(
        "/api/data/export/csv",
        params={"scope": "movements", "medicine_id": m_with_batch.id, "batch_id": b.id},
    )
    assert mv_filtered.status_code == 200
    assert len(list(csv.DictReader(io.StringIO(mv_filtered.text)))) == 1

    # Non-UTF-8 upload -> 400
    bad_bytes = admin_client.post(
        "/api/data/import/csv",
        files={"file": ("bad.csv", b"\xff\xfe\x00\x00", "text/csv")},
    )
    assert bad_bytes.status_code == 400

    # Empty CSV and missing required header columns -> 400
    assert (
        admin_client.post(
            "/api/data/import/csv",
            files={"file": ("empty.csv", b"   \n", "text/csv")},
        ).status_code
        == 400
    )
    assert (
        admin_client.post(
            "/api/data/import/csv",
            files={"file": ("nohdr.csv", b"sku,quantity\nX,5\n", "text/csv")},
        ).status_code
        == 400
    )
    with pytest.raises(ValidationDomainError):
        data_service.import_inventory_csv(
            db_session, csv_text="", actor=admin_user
        )

    # BOM + aliases (medicine_name, supplier_name, price) + blank row + update existing medicine + strict=False errors
    mixed_csv = (
        "\ufeffmedicine_name,form,generic_name,sku,supplier_name,reorder_level,is_active,batch_no,mfg_date,expiry_date,price,quantity\n"
        ",,,,,,,,,,,\n"
        # Updates ActiveWithBatch (generic_name, supplier, reorder_level, is_active=false) + skips unchanged duplicate batch on adjust
        "ActiveWithBatch,Tablet,Updated Generic,EDGE-1,New CSV Supplier,25,false,EDG-B1,,2028-05-01,7.00,10\n"
        # Creates new medicine with alias columns and valid batch
        "Loratadine,Tablet,Loratadine,EDGE-LOR,Edge Supplier,15,yes,LOR-01,2026-01-01,2028-06-01,4.50,20\n"
        # Row errors (when strict=False, these are recorded & rolled back per-row):
        ",Tablet,,,,,,,,,,\n"  # missing name
        "NoForm,,,,,,,,,,,\n"  # missing form
        "BadBool,Tablet,,,,,maybe,,,,,\n"  # invalid bool
        "BadReorder,Tablet,,,,-5,,,,,,\n"  # negative reorder_level
        "PartialBatch,Tablet,,,,,,B-ONLY,,,,\n"  # missing expiry_date
        "OrphanQty,Tablet,,,,,,,, ,5.00,10\n"  # qty without batch_no/expiry_date
        "BadDateOrder,Tablet,,,,,,B-ORD,2028-01-01,2027-01-01,5.00,5\n"  # expiry <= mfg
        "BadPrice,Tablet,,,,,,B-PRC,,2028-01-01,NaN,5\n"  # NaN price
        "NegPrice,Tablet,,,,,,B-NPRC,,2028-01-01,-1.00,5\n"  # negative price
        "NegQty,Tablet,,,,,,B-NQTY,,2028-01-01,2.00,-3\n"  # negative quantity
        + ("A" * 161)
        + ",Tablet,,,,,,,,,,\n"  # name > 160
        "LongForm," + ("F" * 61) + ",,,,,,,,,,\n"  # form > 60
        "LongSKU,Tablet,," + ("S" * 65) + ",,,,,,,,\n"  # sku > 64
    ).encode("utf-8")

    lenient_resp = admin_client.post(
        "/api/data/import/csv",
        params={"strict": False, "on_duplicate_batch": "adjust"},
        files={"file": ("mixed.csv", mixed_csv, "text/csv")},
    )
    assert lenient_resp.status_code == 200
    rep = lenient_resp.json()
    assert rep["medicines_updated"] == 1
    assert rep["medicines_created"] == 1
    assert rep["batches_created"] == 1
    assert rep["batches_skipped"] == 1  # EDG-B1 unchanged qty=10
    assert rep["stock_movements_created"] == 1  # LOR-01 qty=20
    assert len(rep["errors"]) == 13

    db_session.expire_all()
    updated_med = db_session.scalar(select(Medicine).where(Medicine.sku == "EDGE-1"))
    assert updated_med is not None
    assert updated_med.generic_name == "Updated Generic"
    assert updated_med.reorder_level == 25
    assert updated_med.is_active is False


def test_legacy_migration_edge_cases_and_cli(
    tmp_path: Path, admin_client, db_session: Session, admin_user: User, monkeypatch
) -> None:
    """Cover corrupt/empty legacy DBs, warnings, row errors, dry_run API, and CLI output modes."""
    import json

    from sqlalchemy.orm import sessionmaker

    from app import migrate_legacy

    # Empty upload -> 400
    assert (
        admin_client.post(
            "/api/data/migrate-legacy",
            files={"file": ("empty.db", b"", "application/octet-stream")},
        ).status_code
        == 400
    )

    # Corrupt non-SQLite file -> 400 (not 500)
    assert (
        admin_client.post(
            "/api/data/migrate-legacy",
            files={"file": ("corrupt.db", b"not a sqlite file at all", "application/octet-stream")},
        ).status_code
        == 400
    )

    # Valid SQLite file lacking USERS and MEDICINES tables -> 400
    empty_sqlite = tmp_path / "no_tables.db"
    c0 = sqlite3.connect(empty_sqlite)
    c0.execute("CREATE TABLE OTHER (ID INTEGER PRIMARY KEY)")
    c0.commit()
    c0.close()
    assert (
        admin_client.post(
            "/api/data/migrate-legacy",
            files={"file": ("no_tables.db", empty_sqlite.read_bytes(), "application/octet-stream")},
        ).status_code
        == 400
    )

    # Build a legacy DB full of edge-case warnings and errors
    edge_db = tmp_path / "edge_legacy.db"
    conn = sqlite3.connect(edge_db)
    conn.execute("CREATE TABLE USERS (ID INTEGER PRIMARY KEY, USERNAME TEXT, PASSWORD TEXT)")
    conn.execute(
        """
        CREATE TABLE MEDICINES (
            ID INTEGER PRIMARY KEY,
            NAME TEXT,
            BATCH_NO TEXT,
            FORM TEXT,
            MANUFACTURED_DATE TEXT,
            EXPIRY_DATE TEXT,
            PRICE TEXT,
            QUANTITY TEXT
        )
        """
    )
    conn.execute("INSERT INTO USERS VALUES (1, '', 'pw')")  # blank username -> warning
    conn.execute("INSERT INTO USERS VALUES (2, 'admin', 'legacyAdmin')")  # collides with admin_user -> skipped
    conn.execute("INSERT INTO USERS VALUES (3, 'legacy_pharm', 'legacyPharm1')")  # migrated -> 1
    conn.executemany(
        "INSERT INTO MEDICINES VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (1, "", "B1", "Tablet", "01-01-2026", "01-01-2028", "5.00", "10"),  # missing NAME -> err
            (2, "MedNoExp", "B2", "Tablet", "01-01-2026", "", "5.00", "10"),  # missing EXPIRY -> err
            (3, "MedBadMfg", "B3", "Tablet", "bad-mfg", "01-01-2028", "5.00", "10"),  # bad mfg -> warn, ok
            (4, "MedSwapped", "B4", "Tablet", "01-01-2029", "01-01-2028", "5.00", "5"),  # mfg>=exp -> warn, ok
            (5, "MedBadPrice", "B5", "Tablet", "01-01-2026", "01-01-2028", "abc", "5"),  # bad price -> err
            (6, "MedNegPrice", "B6", "Tablet", "01-01-2026", "01-01-2028", "-2.00", "5"),  # neg price -> err
            (7, "MedBadQty", "B7", "Tablet", "01-01-2026", "01-01-2028", "5.00", "abc"),  # bad qty -> err
            (8, "MedNegQty", "B8", "Tablet", "01-01-2026", "01-01-2028", "5.00", "-4"),  # neg qty -> err
            (9, "MedNaNPrice", "B9", "Tablet", "01-01-2026", "01-01-2028", "NaN", "5"),  # NaN price -> err
        ],
    )
    conn.commit()
    conn.close()

    # Dry run via API returns report without persisting
    dry_api = admin_client.post(
        "/api/data/migrate-legacy",
        params={"dry_run": True},
        files={"file": ("edge.db", edge_db.read_bytes(), "application/octet-stream")},
    )
    assert dry_api.status_code == 200
    rep = dry_api.json()
    assert rep["dry_run"] is True
    assert rep["users_migrated"] == 1
    assert rep["users_skipped"] == 2
    assert rep["batches_created"] == 2
    assert len(rep["warnings"]) == 3  # blank user + bad mfg + mfg>=exp
    assert len(rep["errors"]) == 7
    assert db_session.scalar(select(Medicine).where(Medicine.name == "MedBadMfg")) is None

    # CLI test with --json (returns 2 because errors exist) and clean DB (returns 0)
    session_factory = sessionmaker(
        bind=db_session.get_bind(), autocommit=False, autoflush=False, expire_on_commit=False
    )
    monkeypatch.setattr(migrate_legacy, "SessionLocal", session_factory)

    exit_code_err = migrate_cli_main([str(edge_db), "--dry-run", "--json"])
    assert exit_code_err == 2

    clean_db = _create_legacy_inventory_db(tmp_path / "clean_cli.db")
    # Remove the intentionally broken row so CLI returns 0
    c_clean = sqlite3.connect(clean_db)
    c_clean.execute("DELETE FROM MEDICINES WHERE BATCH_NO = 'BAD-01'")
    c_clean.commit()
    c_clean.close()
    assert migrate_cli_main([str(clean_db)]) == 0
    assert json.loads(json.dumps({"ok": True}))["ok"] is True
