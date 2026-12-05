"""Tests for SQLAlchemy models, constraints, Alembic migrations, and seed script."""

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from argon2 import PasswordHasher
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.database import create_db_engine
from app.models import AuditLog, Batch, Medicine, StockMovement, Supplier, User
from app.seed import seed_database


def test_alembic_upgrade_and_downgrade(tmp_path: Path) -> None:
    """Initial Alembic migration cleanly upgrades, creates all tables, and downgrades."""
    db_path = tmp_path / "alembic_test.db"
    db_url = f"sqlite:///{db_path.as_posix()}"

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "head")

    eng = create_db_engine(db_url)
    try:
        tables = set(inspect(eng).get_table_names())
        expected = {
            "alembic_version",
            "users",
            "suppliers",
            "medicines",
            "batches",
            "stock_movements",
            "audit_log",
        }
        assert expected.issubset(tables)
    finally:
        eng.dispose()

    command.downgrade(cfg, "base")

    eng2 = create_db_engine(db_url)
    try:
        tables_after = set(inspect(eng2).get_table_names())
        assert tables_after == {"alembic_version"}
    finally:
        eng2.dispose()

    command.upgrade(cfg, "head")
    eng3 = create_db_engine(db_url)
    try:
        assert "medicines" in set(inspect(eng3).get_table_names())
    finally:
        eng3.dispose()


def test_model_relationships_and_iso_dates(db_session: Session) -> None:
    """Models persist relationships and store ISO dates properly."""
    supplier = Supplier(name="Test Pharma", email="info@testpharma.example")
    user = User(
        username="tester",
        full_name="Test Pharmacist",
        password_hash="hashed_placeholder",
        role="pharmacist",
    )
    db_session.add_all([supplier, user])
    db_session.flush()

    med = Medicine(
        name="Ibuprofen",
        form="Tablet",
        strength="400mg",
        sku="IBU-400",
        supplier_id=supplier.id,
        reorder_level=15,
    )
    db_session.add(med)
    db_session.flush()

    batch = Batch(
        medicine_id=med.id,
        supplier_id=supplier.id,
        batch_no="IBU-B1",
        mfg_date=date(2026, 1, 15),
        expiry_date=date(2028, 1, 15),
        unit_price=Decimal("7.50"),
        quantity=50,
    )
    db_session.add(batch)
    db_session.flush()

    movement = StockMovement(
        medicine_id=med.id,
        batch_id=batch.id,
        user_id=user.id,
        movement_type="in",
        quantity_delta=50,
        quantity_after=50,
        reason="Purchase receipt",
    )
    audit = AuditLog(
        user_id=user.id,
        action="batch.created",
        entity_type="batch",
        entity_id=str(batch.id),
    )
    db_session.add_all([movement, audit])
    db_session.commit()

    fetched_med = db_session.scalar(select(Medicine).where(Medicine.sku == "IBU-400"))
    assert fetched_med is not None
    assert fetched_med.supplier is not None
    assert fetched_med.supplier.name == "Test Pharma"
    assert len(fetched_med.batches) == 1
    assert fetched_med.batches[0].expiry_date == date(2028, 1, 15)
    assert fetched_med.batches[0].stock_movements[0].quantity_after == 50


def test_check_constraints_enforced(db_session: Session) -> None:
    """Database CHECK and UNIQUE constraints reject invalid roles, quantities, and movements."""
    bad_user = User(username="badrole", password_hash="x", role="superuser")
    db_session.add(bad_user)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    med = Medicine(name="Aspirin", form="Tablet", reorder_level=-1)
    db_session.add(med)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    good_med = Medicine(name="Aspirin", form="Tablet", reorder_level=5)
    db_session.add(good_med)
    db_session.commit()

    bad_batch = Batch(
        medicine_id=good_med.id,
        batch_no="ASP-1",
        expiry_date=date.today() + timedelta(days=90),
        unit_price=Decimal("2.00"),
        quantity=-5,
    )
    db_session.add(bad_batch)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    good_batch = Batch(
        medicine_id=good_med.id,
        batch_no="ASP-1",
        expiry_date=date.today() + timedelta(days=90),
        unit_price=Decimal("2.00"),
        quantity=10,
    )
    db_session.add(good_batch)
    db_session.commit()

    dup_batch = Batch(
        medicine_id=good_med.id,
        batch_no="ASP-1",
        expiry_date=date.today() + timedelta(days=120),
        unit_price=Decimal("2.50"),
        quantity=5,
    )
    db_session.add(dup_batch)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    bad_movement = StockMovement(
        medicine_id=good_med.id,
        batch_id=good_batch.id,
        movement_type="in",
        quantity_delta=0,
        quantity_after=10,
        reason="Zero delta should fail",
    )
    db_session.add(bad_movement)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_seed_database_is_idempotent_and_hashes_passwords(tmp_path: Path) -> None:
    """seed_database populates valid hashed users and ledger rows, and is safe to re-run."""
    db_path = tmp_path / "seed_test.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    eng = create_db_engine(db_url)
    session_factory = sessionmaker(bind=eng, autocommit=False, autoflush=False, expire_on_commit=False)
    seed_settings = Settings(
        _env_file=None,
        secret_key="test-only-session-signing-secret-key-at-least-32-chars",
        initial_admin_username="admin",
        initial_admin_password="SeedTest!AdminPass2026",
        initial_pharmacist_username="pharmacist",
        initial_pharmacist_password="SeedTest!PharmPass2026",
    )
    try:
        with session_factory() as db:
            with pytest.raises(ValueError, match="INITIAL_ADMIN_PASSWORD"):
                seed_database(
                    db,
                    app_settings=Settings(
                        _env_file=None,
                        secret_key="test-only-session-signing-secret-key-at-least-32-chars",
                        initial_admin_password="admin123",
                    ),
                )

            first_counts = seed_database(
                db, reference_date=date(2026, 12, 5), app_settings=seed_settings
            )
            assert first_counts["users"] == 2
            assert first_counts["suppliers"] == 3
            assert first_counts["medicines"] == 6
            assert first_counts["batches"] == 7
            assert first_counts["stock_movements"] == 7

            admin = db.scalar(select(User).where(User.username == "admin"))
            assert admin is not None
            assert admin.password_hash.startswith("$argon2")
            assert PasswordHasher().verify(admin.password_hash, "SeedTest!AdminPass2026")
            assert admin.must_reset_password is True

        with session_factory() as db:
            second_counts = seed_database(
                db, reference_date=date(2026, 12, 5), app_settings=seed_settings
            )
            assert second_counts == {
                "users": 0,
                "suppliers": 0,
                "medicines": 0,
                "batches": 0,
                "stock_movements": 0,
            }
    finally:
        eng.dispose()
