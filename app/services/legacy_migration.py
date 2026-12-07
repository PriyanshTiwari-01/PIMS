"""Legacy SQLite inventory.db migration utility (DD-MM-YYYY -> ISO dates, forced password reset)."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError, ValidationDomainError
from app.core.security import hash_password
from app.models import Batch, Medicine, StockMovement, User
from app.schemas.data import LegacyMigrationIssue, LegacyMigrationReport
from app.services.audit_helper import record_audit

_LEGACY_DATE_FORMATS = ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d")


def parse_legacy_date(raw: str | None) -> date | None:
    """Parse legacy DD-MM-YYYY (or fallback DD/MM/YYYY, YYYY-MM-DD) text into an ISO date."""
    if raw is None:
        return None
    cleaned = str(raw).strip()
    if not cleaned:
        return None
    for fmt in _LEGACY_DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Unrecognized legacy date '{cleaned}'; expected DD-MM-YYYY.")


def _connect_readonly(path: Path) -> sqlite3.Connection:
    uri = f"file:{path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _get_table_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()
    return {str(row[0]).upper() for row in rows}


def migrate_legacy_db(
    db: Session,
    legacy_db_path: str | Path,
    *,
    actor: User | None = None,
    dry_run: bool = False,
    ip_address: str | None = None,
) -> LegacyMigrationReport:
    """Migrate USERS and MEDICINES from a legacy inventory.db into the modern PIMS schema.

    - Legacy plaintext passwords are hashed with Argon2id and flagged `must_reset_password=True`.
    - Legacy DD-MM-YYYY dates are converted to ISO `date` objects.
    - Every non-zero batch quantity writes an `'in'` `StockMovement` row.
    - Safe to re-run idempotently: existing usernames and `(medicine, batch_no)` pairs are skipped.
    """
    path = Path(legacy_db_path).resolve()
    if not path.exists() or not path.is_file():
        raise NotFoundError(f"Legacy database file not found: {path}")

    try:
        conn = _connect_readonly(path)
    except sqlite3.Error as exc:
        raise ValidationDomainError(f"Unable to open legacy SQLite database: {exc}") from exc

    try:
        try:
            tables = _get_table_names(conn)
        except sqlite3.Error as exc:
            raise ValidationDomainError(f"Unable to open legacy SQLite database: {exc}") from exc
        if "USERS" not in tables and "MEDICINES" not in tables:
            raise ValidationDomainError(
                "Legacy database does not contain USERS or MEDICINES tables."
            )

        users_migrated = 0
        users_skipped = 0
        medicines_created = 0
        medicines_reused = 0
        batches_created = 0
        batches_skipped = 0
        stock_movements_created = 0
        warnings: list[LegacyMigrationIssue] = []
        errors: list[LegacyMigrationIssue] = []

        savepoint = db.begin_nested()
        try:
            if "USERS" in tables:
                user_rows = conn.execute(
                    "SELECT ID, USERNAME, PASSWORD FROM USERS ORDER BY ID ASC"
                ).fetchall()
                for row in user_rows:
                    row_id = int(row["ID"]) if row["ID"] is not None else None
                    username = str(row["USERNAME"] or "").strip()
                    raw_password = str(row["PASSWORD"] or "")
                    if not username or not raw_password:
                        warnings.append(
                            LegacyMigrationIssue(
                                table="USERS",
                                row_id=row_id,
                                message="Skipped legacy user with blank username or password.",
                            )
                        )
                        users_skipped += 1
                        continue

                    existing_user = db.scalar(
                        select(User).where(func.lower(User.username) == username.lower())
                    )
                    if existing_user is not None:
                        users_skipped += 1
                        continue

                    role = "admin" if username.lower() == "admin" else "pharmacist"
                    migrated_user = User(
                        username=username[:64],
                        full_name=f"Migrated ({username[:64]})",
                        password_hash=hash_password(raw_password),
                        role=role,
                        is_active=True,
                        must_reset_password=True,
                    )
                    db.add(migrated_user)
                    db.flush()
                    users_migrated += 1

            if "MEDICINES" in tables:
                med_rows = conn.execute(
                    """
                    SELECT ID, NAME, BATCH_NO, FORM, MANUFACTURED_DATE, EXPIRY_DATE, PRICE, QUANTITY
                    FROM MEDICINES
                    ORDER BY ID ASC
                    """
                ).fetchall()
                seen_med_keys: set[tuple[str, str]] = set()

                for row in med_rows:
                    row_id = int(row["ID"]) if row["ID"] is not None else None
                    name = str(row["NAME"] or "").strip()
                    batch_no = str(row["BATCH_NO"] or "").strip()
                    form = str(row["FORM"] or "").strip()

                    if not name or not batch_no or not form:
                        errors.append(
                            LegacyMigrationIssue(
                                table="MEDICINES",
                                row_id=row_id,
                                message="Missing required NAME, BATCH_NO, or FORM.",
                            )
                        )
                        continue

                    try:
                        expiry_date = parse_legacy_date(row["EXPIRY_DATE"])
                        if expiry_date is None:
                            raise ValueError("Missing EXPIRY_DATE.")
                    except ValueError as exc:
                        errors.append(
                            LegacyMigrationIssue(
                                table="MEDICINES",
                                row_id=row_id,
                                message=str(exc),
                            )
                        )
                        continue

                    try:
                        mfg_date = parse_legacy_date(row["MANUFACTURED_DATE"])
                    except ValueError as exc:
                        warnings.append(
                            LegacyMigrationIssue(
                                table="MEDICINES",
                                row_id=row_id,
                                message=f"Cleared invalid MANUFACTURED_DATE ({exc}).",
                            )
                        )
                        mfg_date = None

                    if mfg_date is not None and expiry_date <= mfg_date:
                        warnings.append(
                            LegacyMigrationIssue(
                                table="MEDICINES",
                                row_id=row_id,
                                message=(
                                    f"Cleared mfg_date {mfg_date.isoformat()} because it was not "
                                    f"before expiry_date {expiry_date.isoformat()}."
                                ),
                            )
                        )
                        mfg_date = None

                    try:
                        if row["PRICE"] is not None:
                            parsed_price = Decimal(str(row["PRICE"]))
                            if not parsed_price.is_finite():
                                raise ValueError("Non-finite price")
                            price_val = parsed_price.quantize(Decimal("0.01"))
                        else:
                            price_val = Decimal("0.00")
                    except (InvalidOperation, ValueError):
                        errors.append(
                            LegacyMigrationIssue(
                                table="MEDICINES",
                                row_id=row_id,
                                message=f"Invalid PRICE '{row['PRICE']}'.",
                            )
                        )
                        continue

                    if price_val < Decimal("0.00"):
                        errors.append(
                            LegacyMigrationIssue(
                                table="MEDICINES",
                                row_id=row_id,
                                message=f"Negative PRICE '{price_val}' is not allowed.",
                            )
                        )
                        continue

                    try:
                        qty_val = int(row["QUANTITY"]) if row["QUANTITY"] is not None else 0
                    except (TypeError, ValueError):
                        errors.append(
                            LegacyMigrationIssue(
                                table="MEDICINES",
                                row_id=row_id,
                                message=f"Invalid QUANTITY '{row['QUANTITY']}'.",
                            )
                        )
                        continue

                    if qty_val < 0:
                        errors.append(
                            LegacyMigrationIssue(
                                table="MEDICINES",
                                row_id=row_id,
                                message=f"Negative QUANTITY '{qty_val}' is not allowed.",
                            )
                        )
                        continue

                    med_key = (name.lower(), form.lower())
                    medicine = db.scalar(
                        select(Medicine).where(
                            func.lower(Medicine.name) == med_key[0],
                            func.lower(Medicine.form) == med_key[1],
                        )
                    )
                    if medicine is None:
                        medicine = Medicine(
                            name=name[:160],
                            form=form[:60],
                            reorder_level=10,
                            is_active=True,
                        )
                        db.add(medicine)
                        db.flush()
                        medicines_created += 1
                        seen_med_keys.add(med_key)
                    else:
                        if med_key not in seen_med_keys:
                            medicines_reused += 1
                            seen_med_keys.add(med_key)

                    existing_batch = db.scalar(
                        select(Batch).where(
                            Batch.medicine_id == medicine.id,
                            func.lower(Batch.batch_no) == batch_no.lower(),
                        )
                    )
                    if existing_batch is not None:
                        batches_skipped += 1
                        continue

                    batch = Batch(
                        medicine_id=medicine.id,
                        batch_no=batch_no[:80],
                        mfg_date=mfg_date,
                        expiry_date=expiry_date,
                        unit_price=price_val,
                        quantity=qty_val,
                    )
                    db.add(batch)
                    db.flush()
                    batches_created += 1

                    if qty_val > 0:
                        db.add(
                            StockMovement(
                                medicine_id=medicine.id,
                                batch_id=batch.id,
                                user_id=actor.id if actor else None,
                                movement_type="in",
                                quantity_delta=qty_val,
                                quantity_after=qty_val,
                                reason="Legacy inventory.db migration",
                                reference=f"LEGACY-MED-{row_id}" if row_id is not None else "LEGACY",
                            )
                        )
                        stock_movements_created += 1

            report = LegacyMigrationReport(
                source_path=str(path),
                dry_run=dry_run,
                users_migrated=users_migrated,
                users_skipped=users_skipped,
                medicines_created=medicines_created,
                medicines_reused=medicines_reused,
                batches_created=batches_created,
                batches_skipped=batches_skipped,
                stock_movements_created=stock_movements_created,
                warnings=warnings,
                errors=errors,
            )

            if dry_run:
                savepoint.rollback()
                return report

            savepoint.commit()
            record_audit(
                db,
                user_id=actor.id if actor else None,
                action="data.legacy_migrated",
                entity_type="system",
                entity_id=None,
                details={
                    "source_path": str(path),
                    "users_migrated": users_migrated,
                    "medicines_created": medicines_created,
                    "batches_created": batches_created,
                    "stock_movements_created": stock_movements_created,
                    "error_count": len(errors),
                },
                ip_address=ip_address,
            )
            db.commit()
            return report
        except sqlite3.Error as exc:
            if savepoint.is_active:
                savepoint.rollback()
            raise ValidationDomainError(f"Failed to read legacy SQLite schema: {exc}") from exc
        except Exception:
            if savepoint.is_active:
                savepoint.rollback()
            raise
    finally:
        conn.close()
