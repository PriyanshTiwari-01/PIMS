"""CSV export and ledger-safe CSV import services."""

from __future__ import annotations

import csv
import io
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.dates import parse_iso_date
from app.core.exceptions import ValidationDomainError
from app.core.limits import MAX_QUANTITY
from app.models import Batch, Medicine, StockMovement, Supplier, User
from app.schemas.data import CsvImportResponse, CsvRowError, DuplicateBatchPolicy
from app.services.audit_helper import record_audit

INVENTORY_CSV_COLUMNS = [
    "medicine_id",
    "sku",
    "name",
    "generic_name",
    "form",
    "strength",
    "supplier",
    "reorder_level",
    "is_active",
    "batch_no",
    "mfg_date",
    "expiry_date",
    "unit_price",
    "quantity",
]

MOVEMENTS_CSV_COLUMNS = [
    "id",
    "created_at",
    "medicine_id",
    "medicine_name",
    "form",
    "batch_id",
    "batch_no",
    "movement_type",
    "quantity_delta",
    "quantity_after",
    "reason",
    "reference",
    "username",
]


class CsvImportValidationError(ValidationDomainError):
    """Raised when strict CSV import fails with row-level errors."""

    def __init__(self, message: str, report: CsvImportResponse) -> None:
        super().__init__(message)
        self.report = report


def export_inventory_csv(
    db: Session,
    *,
    include_empty_medicines: bool = True,
    active_only: bool | None = None,
) -> str:
    """Export medicines and their batches as UTF-8 CSV with ISO dates."""
    stmt = (
        select(Medicine, Supplier.name.label("supplier_name"), Batch)
        .outerjoin(Supplier, Medicine.supplier_id == Supplier.id)
        .outerjoin(Batch, Batch.medicine_id == Medicine.id)
        .order_by(func.lower(Medicine.name).asc(), Batch.expiry_date.asc(), Batch.id.asc())
    )
    if active_only is True:
        stmt = stmt.where(Medicine.is_active.is_(True))
    elif active_only is False:
        stmt = stmt.where(Medicine.is_active.is_(False))

    rows = db.execute(stmt).all()

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=INVENTORY_CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()

    for med, supplier_name, batch in rows:
        if batch is None and not include_empty_medicines:
            continue
        writer.writerow(
            {
                "medicine_id": med.id,
                "sku": med.sku or "",
                "name": med.name,
                "generic_name": med.generic_name or "",
                "form": med.form,
                "strength": med.strength or "",
                "supplier": supplier_name or "",
                "reorder_level": med.reorder_level,
                "is_active": "true" if med.is_active else "false",
                "batch_no": batch.batch_no if batch else "",
                "mfg_date": batch.mfg_date.isoformat() if (batch and batch.mfg_date) else "",
                "expiry_date": batch.expiry_date.isoformat() if batch else "",
                "unit_price": f"{Decimal(batch.unit_price):.2f}" if batch else "",
                "quantity": batch.quantity if batch else "",
            }
        )
    return buf.getvalue()


def export_movements_csv(
    db: Session,
    *,
    medicine_id: int | None = None,
    batch_id: int | None = None,
) -> str:
    """Export stock movement ledger entries as UTF-8 CSV."""
    stmt = (
        select(
            StockMovement,
            Medicine.name.label("medicine_name"),
            Medicine.form.label("medicine_form"),
            Batch.batch_no.label("batch_no"),
            User.username.label("username"),
        )
        .join(Medicine, StockMovement.medicine_id == Medicine.id)
        .join(Batch, StockMovement.batch_id == Batch.id)
        .outerjoin(User, StockMovement.user_id == User.id)
        .order_by(StockMovement.created_at.desc(), StockMovement.id.desc())
    )
    if medicine_id is not None:
        stmt = stmt.where(StockMovement.medicine_id == medicine_id)
    if batch_id is not None:
        stmt = stmt.where(StockMovement.batch_id == batch_id)

    rows = db.execute(stmt).all()
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=MOVEMENTS_CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()

    for mv, med_name, med_form, batch_no, username in rows:
        writer.writerow(
            {
                "id": mv.id,
                "created_at": mv.created_at.isoformat(),
                "medicine_id": mv.medicine_id,
                "medicine_name": med_name,
                "form": med_form,
                "batch_id": mv.batch_id,
                "batch_no": batch_no,
                "movement_type": mv.movement_type,
                "quantity_delta": mv.quantity_delta,
                "quantity_after": mv.quantity_after,
                "reason": mv.reason,
                "reference": mv.reference or "",
                "username": username or "",
            }
        )
    return buf.getvalue()


def _normalize_row(raw_row: dict[str | None, str | None]) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for key, value in raw_row.items():
        if key is None:
            continue
        clean_key = key.strip().lower().replace(" ", "_")
        normalized[clean_key] = (value or "").strip()

    # Friendly column aliases
    if "name" not in normalized and "medicine_name" in normalized:
        normalized["name"] = normalized["medicine_name"]
    if "supplier" not in normalized and "supplier_name" in normalized:
        normalized["supplier"] = normalized["supplier_name"]
    if "unit_price" not in normalized and "price" in normalized:
        normalized["unit_price"] = normalized["price"]
    return normalized


def _parse_bool(raw: str, default: bool = True) -> bool:
    if not raw:
        return default
    lowered = raw.lower()
    if lowered in ("true", "1", "yes", "y"):
        return True
    if lowered in ("false", "0", "no", "n"):
        return False
    raise ValueError(f"Invalid boolean value '{raw}'.")


def _get_or_create_supplier(db: Session, supplier_name: str) -> tuple[Supplier, bool]:
    existing = db.scalar(
        select(Supplier).where(func.lower(Supplier.name) == supplier_name.lower())
    )
    if existing is not None:
        return existing, False
    supplier = Supplier(name=supplier_name)
    db.add(supplier)
    db.flush()
    return supplier, True


def _find_existing_medicine(
    db: Session,
    *,
    sku: str | None,
    name: str,
    form: str,
    strength: str | None,
) -> Medicine | None:
    if sku:
        by_sku = db.scalar(select(Medicine).where(func.lower(Medicine.sku) == sku.lower()))
        if by_sku is not None:
            return by_sku
    stmt = select(Medicine).where(
        func.lower(Medicine.name) == name.lower(),
        func.lower(Medicine.form) == form.lower(),
    )
    if strength is not None:
        stmt = stmt.where(func.lower(func.coalesce(Medicine.strength, "")) == strength.lower())
    else:
        stmt = stmt.where(func.coalesce(Medicine.strength, "") == "")
    return db.scalar(stmt)


def import_inventory_csv(
    db: Session,
    *,
    csv_text: str,
    actor: User,
    filename: str | None = None,
    dry_run: bool = False,
    on_duplicate_batch: DuplicateBatchPolicy = "skip",
    strict: bool = True,
    ip_address: str | None = None,
) -> CsvImportResponse:
    """Import medicines and batches from CSV, recording StockMovements for all stock changes."""
    cleaned_text = csv_text.lstrip("\ufeff")
    if not cleaned_text.strip():
        raise ValidationDomainError("CSV file is empty.")

    reader = csv.DictReader(io.StringIO(cleaned_text))
    if not reader.fieldnames:
        raise ValidationDomainError("CSV file is missing a header row.")

    normalized_headers = {h.strip().lower().replace(" ", "_") for h in reader.fieldnames if h}
    has_name = "name" in normalized_headers or "medicine_name" in normalized_headers
    has_form = "form" in normalized_headers
    if not (has_name and has_form):
        raise ValidationDomainError("CSV header must include 'name' and 'form' columns.")

    rows_processed = 0
    suppliers_created = 0
    medicines_created = 0
    medicines_updated = 0
    batches_created = 0
    batches_skipped = 0
    batches_adjusted = 0
    stock_movements_created = 0
    errors: list[CsvRowError] = []

    ref_label = (filename or "CSV_IMPORT")[:100]

    savepoint = db.begin_nested()
    try:
        for row_idx, raw_row in enumerate(reader, start=2):
            row = _normalize_row(raw_row)
            if not any(row.values()):
                continue
            rows_processed += 1

            row_sp = db.begin_nested()
            try:
                name = row.get("name", "")
                form = row.get("form", "")
                if not name:
                    raise ValueError("Missing required 'name'.")
                if len(name) > 160:
                    raise ValueError("'name' exceeds 160 characters.")
                if not form:
                    raise ValueError("Missing required 'form'.")
                if len(form) > 60:
                    raise ValueError("'form' exceeds 60 characters.")

                generic_name = row.get("generic_name") or None
                if generic_name and len(generic_name) > 160:
                    raise ValueError("'generic_name' exceeds 160 characters.")
                strength = row.get("strength") or None
                if strength and len(strength) > 60:
                    raise ValueError("'strength' exceeds 60 characters.")
                sku = row.get("sku") or None
                if sku and len(sku) > 64:
                    raise ValueError("'sku' exceeds 64 characters.")
                supplier_name = row.get("supplier") or None
                if supplier_name and len(supplier_name) > 150:
                    raise ValueError("'supplier' exceeds 150 characters.")

                reorder_raw = row.get("reorder_level", "")
                reorder_level = int(reorder_raw) if reorder_raw else 10
                if reorder_level < 0 or reorder_level > MAX_QUANTITY:
                    raise ValueError(f"reorder_level must be between 0 and {MAX_QUANTITY}.")

                is_active = _parse_bool(row.get("is_active", ""), default=True)

                batch_no = row.get("batch_no") or ""
                if len(batch_no) > 80:
                    raise ValueError("'batch_no' exceeds 80 characters.")
                mfg_raw = row.get("mfg_date") or ""
                exp_raw = row.get("expiry_date") or ""
                price_raw = row.get("unit_price") or ""
                qty_raw = row.get("quantity") or ""

                if price_raw:
                    try:
                        parsed_price = Decimal(price_raw)
                        if not parsed_price.is_finite():
                            raise ValueError("unit_price must be finite.")
                        unit_price = parsed_price.quantize(Decimal("0.01"))
                    except (InvalidOperation, ValueError) as exc:
                        raise ValueError(f"Invalid unit_price '{price_raw}'.") from exc
                    if unit_price < Decimal("0.00"):
                        raise ValueError("unit_price must be >= 0.")
                else:
                    unit_price = Decimal("0.00")

                if qty_raw:
                    quantity = int(qty_raw)
                    if quantity < 0 or quantity > MAX_QUANTITY:
                        raise ValueError(f"quantity must be between 0 and {MAX_QUANTITY}.")
                else:
                    quantity = 0

                has_batch_info = bool(batch_no or exp_raw)
                if has_batch_info and not (batch_no and exp_raw):
                    raise ValueError("Both 'batch_no' and 'expiry_date' are required for batch rows.")
                if not has_batch_info and (mfg_raw or quantity > 0):
                    raise ValueError(
                        "Both 'batch_no' and 'expiry_date' are required when 'mfg_date' or 'quantity' is provided."
                    )

                mfg_date = parse_iso_date(mfg_raw) if mfg_raw else None
                expiry_date = parse_iso_date(exp_raw) if exp_raw else None
                if mfg_date is not None and expiry_date is not None and expiry_date <= mfg_date:
                    raise ValueError("expiry_date must be after mfg_date.")

                supplier_obj: Supplier | None = None
                if supplier_name:
                    supplier_obj, sup_created = _get_or_create_supplier(db, supplier_name)
                    if sup_created:
                        suppliers_created += 1

                medicine = _find_existing_medicine(
                    db, sku=sku, name=name, form=form, strength=strength
                )
                if medicine is None:
                    medicine = Medicine(
                        name=name,
                        generic_name=generic_name,
                        form=form,
                        strength=strength,
                        sku=sku,
                        supplier_id=supplier_obj.id if supplier_obj else None,
                        reorder_level=reorder_level,
                        is_active=is_active,
                    )
                    db.add(medicine)
                    db.flush()
                    medicines_created += 1
                else:
                    updated = False
                    if generic_name is not None and medicine.generic_name != generic_name:
                        medicine.generic_name = generic_name
                        updated = True
                    if supplier_obj is not None and medicine.supplier_id != supplier_obj.id:
                        medicine.supplier_id = supplier_obj.id
                        updated = True
                    if reorder_raw and medicine.reorder_level != reorder_level:
                        medicine.reorder_level = reorder_level
                        updated = True
                    if row.get("is_active") and medicine.is_active != is_active:
                        medicine.is_active = is_active
                        updated = True
                    if updated:
                        medicines_updated += 1

                if has_batch_info:
                    assert expiry_date is not None
                    existing_batch = db.scalar(
                        select(Batch).where(
                            Batch.medicine_id == medicine.id,
                            func.lower(Batch.batch_no) == batch_no.lower(),
                        )
                    )
                    if existing_batch is None:
                        batch = Batch(
                            medicine_id=medicine.id,
                            supplier_id=supplier_obj.id if supplier_obj else medicine.supplier_id,
                            batch_no=batch_no,
                            mfg_date=mfg_date,
                            expiry_date=expiry_date,
                            unit_price=unit_price,
                            quantity=quantity,
                        )
                        db.add(batch)
                        db.flush()
                        batches_created += 1
                        if quantity > 0:
                            db.add(
                                StockMovement(
                                    medicine_id=medicine.id,
                                    batch_id=batch.id,
                                    user_id=actor.id,
                                    movement_type="in",
                                    quantity_delta=quantity,
                                    quantity_after=quantity,
                                    reason="CSV import",
                                    reference=ref_label,
                                )
                            )
                            stock_movements_created += 1
                    else:
                        if on_duplicate_batch == "adjust" and qty_raw:
                            delta = quantity - existing_batch.quantity
                            if delta != 0:
                                existing_batch.quantity = quantity
                                db.add(
                                    StockMovement(
                                        medicine_id=medicine.id,
                                        batch_id=existing_batch.id,
                                        user_id=actor.id,
                                        movement_type="adjust",
                                        quantity_delta=delta,
                                        quantity_after=quantity,
                                        reason="CSV import adjustment",
                                        reference=ref_label,
                                    )
                                )
                                batches_adjusted += 1
                                stock_movements_created += 1
                            else:
                                batches_skipped += 1
                        else:
                            batches_skipped += 1

                row_sp.commit()
            except ValueError as exc:
                row_sp.rollback()
                errors.append(CsvRowError(row_number=row_idx, message=str(exc)))

        report = CsvImportResponse(
            dry_run=dry_run,
            rows_processed=rows_processed,
            suppliers_created=suppliers_created,
            medicines_created=medicines_created,
            medicines_updated=medicines_updated,
            batches_created=batches_created,
            batches_skipped=batches_skipped,
            batches_adjusted=batches_adjusted,
            stock_movements_created=stock_movements_created,
            errors=errors,
        )

        if dry_run:
            savepoint.rollback()
            return report

        if errors and strict:
            savepoint.rollback()
            raise CsvImportValidationError(
                f"CSV import failed validation on {len(errors)} row(s).",
                report=report,
            )

        savepoint.commit()
        record_audit(
            db,
            user_id=actor.id,
            action="data.csv_imported",
            entity_type="system",
            entity_id=None,
            details=report.model_dump(),
            ip_address=ip_address,
        )
        db.commit()
        return report
    except Exception:
        if savepoint.is_active:
            savepoint.rollback()
        raise
