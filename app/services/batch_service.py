"""Batch service layer with ISO expiry classification, FEFO sorting, and ledger-safe creation."""

from __future__ import annotations

import math
from datetime import date

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.dates import classify_expiry, expiry_window_bounds
from app.core.exceptions import ConflictError, NotFoundError, ValidationDomainError
from app.core.limits import MAX_PAGE
from app.core.search import LIKE_ESCAPE_CHAR, build_ilike_pattern
from app.models import Batch, Medicine, StockMovement, Supplier, User
from app.schemas.batch import BatchCreateRequest, BatchResponse, BatchUpdateRequest
from app.schemas.common import PaginatedResponse
from app.services.audit_helper import record_audit


def _build_batch_base_query():
    return (
        select(
            Batch,
            Medicine.name.label("medicine_name"),
            Medicine.form.label("medicine_form"),
            Medicine.strength.label("medicine_strength"),
            Supplier.name.label("supplier_name"),
        )
        .join(Medicine, Batch.medicine_id == Medicine.id)
        .outerjoin(Supplier, Batch.supplier_id == Supplier.id)
    )


def _row_to_response(row, *, reference_date: date | None = None) -> BatchResponse:
    batch: Batch = row[0]
    medicine_name: str = row[1]
    medicine_form: str = row[2]
    medicine_strength: str | None = row[3]
    supplier_name: str | None = row[4]
    expiry_status, days_remaining = classify_expiry(
        batch.expiry_date, reference_date=reference_date
    )
    return BatchResponse(
        id=batch.id,
        medicine_id=batch.medicine_id,
        medicine_name=medicine_name,
        medicine_form=medicine_form,
        medicine_strength=medicine_strength,
        supplier_id=batch.supplier_id,
        supplier_name=supplier_name,
        batch_no=batch.batch_no,
        mfg_date=batch.mfg_date,
        expiry_date=batch.expiry_date,
        unit_price=batch.unit_price,
        quantity=batch.quantity,
        days_until_expiry=days_remaining,
        expiry_status=expiry_status,
        is_expired=expiry_status == "expired",
        created_at=batch.created_at,
        updated_at=batch.updated_at,
    )


def _validate_unique_batch_no(
    db: Session,
    *,
    medicine_id: int,
    batch_no: str,
    exclude_batch_id: int | None = None,
) -> None:
    stmt = select(Batch.id).where(
        Batch.medicine_id == medicine_id,
        func.lower(Batch.batch_no) == batch_no.lower(),
    )
    if exclude_batch_id is not None:
        stmt = stmt.where(Batch.id != exclude_batch_id)
    if db.scalar(stmt) is not None:
        raise ConflictError(
            f"Batch '{batch_no}' already exists for medicine {medicine_id}."
        )


def _validate_supplier_exists(db: Session, supplier_id: int | None) -> None:
    if supplier_id is not None and db.get(Supplier, supplier_id) is None:
        raise NotFoundError(f"Supplier {supplier_id} not found.")


def list_batches(
    db: Session,
    *,
    medicine_id: int | None = None,
    supplier_id: int | None = None,
    q: str | None = None,
    expiry_status: str | None = None,
    in_stock_only: bool = False,
    sort_by: str = "expiry_date",
    sort_dir: str = "asc",
    page: int = 1,
    page_size: int = 20,
    reference_date: date | None = None,
) -> PaginatedResponse[BatchResponse]:
    """List batches with FEFO default ordering, expiry bucket filters, and pagination."""
    if page < 1 or page > MAX_PAGE:
        raise ValidationDomainError(f"Page must be between 1 and {MAX_PAGE}.")
    if page_size < 1 or page_size > 100:
        raise ValidationDomainError("Page size must be between 1 and 100.")
    if sort_dir not in ("asc", "desc"):
        raise ValidationDomainError("sort_dir must be 'asc' or 'desc'.")

    stmt = _build_batch_base_query()

    if medicine_id is not None:
        stmt = stmt.where(Batch.medicine_id == medicine_id)

    if supplier_id is not None:
        stmt = stmt.where(Batch.supplier_id == supplier_id)

    if q is not None and q.strip():
        term = build_ilike_pattern(q)
        stmt = stmt.where(
            or_(
                Batch.batch_no.ilike(term, escape=LIKE_ESCAPE_CHAR),
                Medicine.name.ilike(term, escape=LIKE_ESCAPE_CHAR),
                Medicine.sku.ilike(term, escape=LIKE_ESCAPE_CHAR),
            )
        )

    if in_stock_only:
        stmt = stmt.where(Batch.quantity > 0)

    if expiry_status is not None:
        try:
            min_date, max_date = expiry_window_bounds(
                expiry_status, reference_date=reference_date
            )
        except ValueError as exc:
            raise ValidationDomainError(str(exc)) from exc
        if min_date is not None:
            stmt = stmt.where(Batch.expiry_date >= min_date)
        if max_date is not None:
            stmt = stmt.where(Batch.expiry_date <= max_date)

    sort_columns = {
        "expiry_date": Batch.expiry_date,
        "batch_no": func.lower(Batch.batch_no),
        "quantity": Batch.quantity,
        "unit_price": Batch.unit_price,
        "created_at": Batch.created_at,
    }
    if sort_by not in sort_columns:
        raise ValidationDomainError(f"Unsupported sort field '{sort_by}'.")

    sort_col = sort_columns[sort_by]
    primary_order = sort_col.asc() if sort_dir == "asc" else sort_col.desc()

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    rows = db.execute(
        stmt.order_by(primary_order, Batch.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return PaginatedResponse[BatchResponse](
        items=[_row_to_response(row, reference_date=reference_date) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def list_medicine_batches(
    db: Session,
    *,
    medicine_id: int,
    in_stock_only: bool = False,
    page: int = 1,
    page_size: int = 50,
    reference_date: date | None = None,
) -> PaginatedResponse[BatchResponse]:
    """List batches for a specific medicine ordered by FEFO (earliest expiry first)."""
    if db.get(Medicine, medicine_id) is None:
        raise NotFoundError(f"Medicine {medicine_id} not found.")
    return list_batches(
        db,
        medicine_id=medicine_id,
        in_stock_only=in_stock_only,
        sort_by="expiry_date",
        sort_dir="asc",
        page=page,
        page_size=page_size,
        reference_date=reference_date,
    )


def get_batch(
    db: Session, batch_id: int, *, reference_date: date | None = None
) -> BatchResponse:
    """Fetch a single batch with computed expiry status."""
    stmt = _build_batch_base_query().where(Batch.id == batch_id)
    row = db.execute(stmt).first()
    if row is None:
        raise NotFoundError(f"Batch {batch_id} not found.")
    return _row_to_response(row, reference_date=reference_date)


def create_batch(
    db: Session,
    *,
    payload: BatchCreateRequest,
    actor: User,
    ip_address: str | None = None,
    reference_date: date | None = None,
) -> BatchResponse:
    """Create a batch and record a stock_movement row if initial_quantity > 0."""
    medicine = db.get(Medicine, payload.medicine_id)
    if medicine is None:
        raise NotFoundError(f"Medicine {payload.medicine_id} not found.")

    effective_supplier_id = (
        payload.supplier_id if "supplier_id" in payload.model_fields_set else medicine.supplier_id
    )
    _validate_supplier_exists(db, effective_supplier_id)
    _validate_unique_batch_no(
        db, medicine_id=payload.medicine_id, batch_no=payload.batch_no
    )

    batch = Batch(
        medicine_id=payload.medicine_id,
        supplier_id=effective_supplier_id,
        batch_no=payload.batch_no,
        mfg_date=payload.mfg_date,
        expiry_date=payload.expiry_date,
        unit_price=payload.unit_price,
        quantity=payload.initial_quantity,
    )
    db.add(batch)
    db.flush()

    if payload.initial_quantity > 0:
        db.add(
            StockMovement(
                medicine_id=batch.medicine_id,
                batch_id=batch.id,
                user_id=actor.id,
                movement_type="in",
                quantity_delta=payload.initial_quantity,
                quantity_after=payload.initial_quantity,
                reason=payload.reason,
                reference=payload.reference,
            )
        )

    record_audit(
        db,
        user_id=actor.id,
        action="batch.created",
        entity_type="batch",
        entity_id=str(batch.id),
        details={
            "medicine_id": batch.medicine_id,
            "batch_no": batch.batch_no,
            "expiry_date": batch.expiry_date.isoformat(),
            "initial_quantity": batch.quantity,
        },
        ip_address=ip_address,
    )
    db.commit()
    return get_batch(db, batch.id, reference_date=reference_date)


def update_batch(
    db: Session,
    *,
    batch_id: int,
    payload: BatchUpdateRequest,
    actor: User,
    ip_address: str | None = None,
    reference_date: date | None = None,
) -> BatchResponse:
    """Update batch metadata (never modifies quantity directly)."""
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise NotFoundError(f"Batch {batch_id} not found.")

    fields = payload.model_fields_set
    if "supplier_id" in fields:
        _validate_supplier_exists(db, payload.supplier_id)
    if "batch_no" in fields:
        if payload.batch_no is None:
            raise ValidationDomainError("Field 'batch_no' cannot be null.")
        _validate_unique_batch_no(
            db,
            medicine_id=batch.medicine_id,
            batch_no=payload.batch_no,
            exclude_batch_id=batch.id,
        )
    if "expiry_date" in fields and payload.expiry_date is None:
        raise ValidationDomainError("Field 'expiry_date' cannot be null.")
    if "unit_price" in fields and payload.unit_price is None:
        raise ValidationDomainError("Field 'unit_price' cannot be null.")

    final_mfg = payload.mfg_date if "mfg_date" in fields else batch.mfg_date
    final_exp = payload.expiry_date if "expiry_date" in fields else batch.expiry_date
    if final_mfg is not None and final_exp is not None and final_exp <= final_mfg:
        raise ValidationDomainError("expiry_date must be after mfg_date.")

    changes: dict[str, object] = {}
    for field_name in ("supplier_id", "batch_no", "mfg_date", "expiry_date", "unit_price"):
        if field_name in fields:
            new_val = getattr(payload, field_name)
            if getattr(batch, field_name) != new_val:
                changes[field_name] = new_val
                setattr(batch, field_name, new_val)

    if changes:
        record_audit(
            db,
            user_id=actor.id,
            action="batch.updated",
            entity_type="batch",
            entity_id=str(batch.id),
            details=changes,
            ip_address=ip_address,
        )
        db.commit()

    return get_batch(db, batch.id, reference_date=reference_date)


def delete_batch(
    db: Session,
    *,
    batch_id: int,
    actor: User,
    ip_address: str | None = None,
) -> None:
    """Delete an empty batch with no stock movement history."""
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise NotFoundError(f"Batch {batch_id} not found.")

    if batch.quantity > 0:
        raise ConflictError(
            "Cannot delete batch with remaining stock; adjust stock to 0 instead."
        )

    movement_count = int(
        db.scalar(
            select(func.count(StockMovement.id)).where(StockMovement.batch_id == batch.id)
        )
        or 0
    )
    if movement_count > 0:
        raise ConflictError(
            "Cannot delete batch with stock movement history."
        )

    batch_no = batch.batch_no
    medicine_id = batch.medicine_id
    db.delete(batch)
    record_audit(
        db,
        user_id=actor.id,
        action="batch.deleted",
        entity_type="batch",
        entity_id=str(batch_id),
        details={"medicine_id": medicine_id, "batch_no": batch_no},
        ip_address=ip_address,
    )
    db.commit()
