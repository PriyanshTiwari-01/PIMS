"""Medicine catalog service layer with aggregated stock, search, sort, and pagination."""

from __future__ import annotations

import math

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, NotFoundError, ValidationDomainError
from app.core.limits import MAX_PAGE
from app.core.search import LIKE_ESCAPE_CHAR, build_ilike_pattern
from app.models import Batch, Medicine, StockMovement, Supplier, User
from app.schemas.common import PaginatedResponse
from app.schemas.medicine import (
    MedicineCreateRequest,
    MedicineResponse,
    MedicineUpdateRequest,
)
from app.services.audit_helper import record_audit


def _build_medicine_base_query():
    """Build the core Medicine + Supplier + Batch-aggregation select statement."""
    batch_agg = (
        select(
            Batch.medicine_id.label("medicine_id"),
            func.coalesce(func.sum(Batch.quantity), 0).label("total_quantity"),
            func.count(Batch.id).label("batch_count"),
            func.min(
                case((Batch.quantity > 0, Batch.expiry_date), else_=None)
            ).label("earliest_active_expiry"),
            func.min(Batch.expiry_date).label("earliest_any_expiry"),
        )
        .group_by(Batch.medicine_id)
        .subquery()
    )

    total_qty = func.coalesce(batch_agg.c.total_quantity, 0).label("total_quantity")
    batch_count = func.coalesce(batch_agg.c.batch_count, 0).label("batch_count")
    earliest_expiry = func.coalesce(
        batch_agg.c.earliest_active_expiry,
        batch_agg.c.earliest_any_expiry,
    ).label("earliest_expiry")

    stmt = (
        select(
            Medicine,
            Supplier.name.label("supplier_name"),
            total_qty,
            batch_count,
            earliest_expiry,
        )
        .outerjoin(Supplier, Medicine.supplier_id == Supplier.id)
        .outerjoin(batch_agg, batch_agg.c.medicine_id == Medicine.id)
    )
    return stmt, total_qty, earliest_expiry


def _row_to_response(row) -> MedicineResponse:
    med: Medicine = row[0]
    supplier_name: str | None = row[1]
    total_quantity = int(row[2] or 0)
    batch_count = int(row[3] or 0)
    earliest_expiry = row[4]
    return MedicineResponse(
        id=med.id,
        name=med.name,
        generic_name=med.generic_name,
        form=med.form,
        strength=med.strength,
        sku=med.sku,
        supplier_id=med.supplier_id,
        supplier_name=supplier_name,
        reorder_level=med.reorder_level,
        notes=med.notes,
        is_active=med.is_active,
        total_quantity=total_quantity,
        batch_count=batch_count,
        earliest_expiry=earliest_expiry,
        is_low_stock=total_quantity <= med.reorder_level,
        created_at=med.created_at,
        updated_at=med.updated_at,
    )


def _validate_supplier_exists(db: Session, supplier_id: int | None) -> None:
    if supplier_id is not None and db.get(Supplier, supplier_id) is None:
        raise NotFoundError(f"Supplier {supplier_id} not found.")


def _validate_unique_sku(
    db: Session, sku: str | None, *, exclude_medicine_id: int | None = None
) -> None:
    if sku is None:
        return
    stmt = select(Medicine.id).where(func.lower(Medicine.sku) == sku.lower())
    if exclude_medicine_id is not None:
        stmt = stmt.where(Medicine.id != exclude_medicine_id)
    if db.scalar(stmt) is not None:
        raise ConflictError(f"A medicine with SKU '{sku}' already exists.")


def list_medicines(
    db: Session,
    *,
    q: str | None = None,
    form: str | None = None,
    supplier_id: int | None = None,
    active_only: bool | None = True,
    low_stock_only: bool = False,
    sort_by: str = "name",
    sort_dir: str = "asc",
    page: int = 1,
    page_size: int = 20,
) -> PaginatedResponse[MedicineResponse]:
    """Search, filter, sort, and paginate medicines with aggregated batch quantities."""
    if page < 1 or page > MAX_PAGE:
        raise ValidationDomainError(f"Page must be between 1 and {MAX_PAGE}.")
    if page_size < 1 or page_size > 100:
        raise ValidationDomainError("Page size must be between 1 and 100.")
    if sort_dir not in ("asc", "desc"):
        raise ValidationDomainError("sort_dir must be 'asc' or 'desc'.")

    stmt, total_qty, earliest_expiry = _build_medicine_base_query()

    if q is not None and q.strip():
        term = build_ilike_pattern(q)
        stmt = stmt.where(
            or_(
                Medicine.name.ilike(term, escape=LIKE_ESCAPE_CHAR),
                Medicine.generic_name.ilike(term, escape=LIKE_ESCAPE_CHAR),
                Medicine.sku.ilike(term, escape=LIKE_ESCAPE_CHAR),
                Medicine.form.ilike(term, escape=LIKE_ESCAPE_CHAR),
                Medicine.strength.ilike(term, escape=LIKE_ESCAPE_CHAR),
                Supplier.name.ilike(term, escape=LIKE_ESCAPE_CHAR),
            )
        )

    if form is not None and form.strip():
        stmt = stmt.where(func.lower(Medicine.form) == form.strip().lower())

    if supplier_id is not None:
        stmt = stmt.where(Medicine.supplier_id == supplier_id)

    if active_only is True:
        stmt = stmt.where(Medicine.is_active.is_(True))
    elif active_only is False:
        stmt = stmt.where(Medicine.is_active.is_(False))

    if low_stock_only:
        stmt = stmt.where(total_qty <= Medicine.reorder_level)

    sort_columns = {
        "name": func.lower(Medicine.name),
        "form": func.lower(Medicine.form),
        "reorder_level": Medicine.reorder_level,
        "total_quantity": total_qty,
        "earliest_expiry": earliest_expiry,
        "created_at": Medicine.created_at,
        "updated_at": Medicine.updated_at,
    }
    if sort_by not in sort_columns:
        raise ValidationDomainError(f"Unsupported sort field '{sort_by}'.")

    sort_col = sort_columns[sort_by]
    primary_order = sort_col.asc() if sort_dir == "asc" else sort_col.desc()
    if sort_by == "earliest_expiry":
        primary_order = primary_order.nullslast()

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    rows = db.execute(
        stmt.order_by(primary_order, Medicine.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return PaginatedResponse[MedicineResponse](
        items=[_row_to_response(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def get_medicine(db: Session, medicine_id: int) -> MedicineResponse:
    """Return a single medicine with aggregated stock details, or raise NotFoundError."""
    stmt, _, _ = _build_medicine_base_query()
    row = db.execute(stmt.where(Medicine.id == medicine_id)).first()
    if row is None:
        raise NotFoundError(f"Medicine {medicine_id} not found.")
    return _row_to_response(row)


def create_medicine(
    db: Session,
    *,
    payload: MedicineCreateRequest,
    actor: User,
    ip_address: str | None = None,
) -> MedicineResponse:
    """Create a medicine catalog entry and write an audit log row."""
    _validate_supplier_exists(db, payload.supplier_id)
    _validate_unique_sku(db, payload.sku)

    medicine = Medicine(
        name=payload.name,
        generic_name=payload.generic_name,
        form=payload.form,
        strength=payload.strength,
        sku=payload.sku,
        supplier_id=payload.supplier_id,
        reorder_level=payload.reorder_level,
        notes=payload.notes,
        is_active=payload.is_active,
    )
    db.add(medicine)
    db.flush()

    record_audit(
        db,
        user_id=actor.id,
        action="medicine.created",
        entity_type="medicine",
        entity_id=str(medicine.id),
        details={"name": medicine.name, "sku": medicine.sku, "form": medicine.form},
        ip_address=ip_address,
    )
    db.commit()
    return get_medicine(db, medicine.id)


def update_medicine(
    db: Session,
    *,
    medicine_id: int,
    payload: MedicineUpdateRequest,
    actor: User,
    ip_address: str | None = None,
) -> MedicineResponse:
    """Update medicine fields using explicit fields_set semantics."""
    medicine = db.get(Medicine, medicine_id)
    if medicine is None:
        raise NotFoundError(f"Medicine {medicine_id} not found.")

    fields = payload.model_fields_set
    if "supplier_id" in fields:
        _validate_supplier_exists(db, payload.supplier_id)
    if "sku" in fields:
        _validate_unique_sku(db, payload.sku, exclude_medicine_id=medicine.id)

    changes: dict[str, object] = {}
    updatable = (
        "name",
        "generic_name",
        "form",
        "strength",
        "sku",
        "supplier_id",
        "reorder_level",
        "notes",
        "is_active",
    )
    for field_name in updatable:
        if field_name in fields:
            new_val = getattr(payload, field_name)
            if new_val is None and field_name in ("name", "form", "reorder_level", "is_active"):
                raise ValidationDomainError(f"Field '{field_name}' cannot be null.")
            if getattr(medicine, field_name) != new_val:
                changes[field_name] = new_val
                setattr(medicine, field_name, new_val)

    if changes:
        record_audit(
            db,
            user_id=actor.id,
            action="medicine.updated",
            entity_type="medicine",
            entity_id=str(medicine.id),
            details=changes,
            ip_address=ip_address,
        )
        db.commit()

    return get_medicine(db, medicine.id)


def delete_medicine(
    db: Session,
    *,
    medicine_id: int,
    actor: User,
    soft: bool = False,
    ip_address: str | None = None,
) -> None:
    """Delete or soft-deactivate a medicine while protecting stock/ledger integrity."""
    medicine = db.get(Medicine, medicine_id)
    if medicine is None:
        raise NotFoundError(f"Medicine {medicine_id} not found.")

    if soft:
        if medicine.is_active:
            medicine.is_active = False
            record_audit(
                db,
                user_id=actor.id,
                action="medicine.deactivated",
                entity_type="medicine",
                entity_id=str(medicine.id),
                details={"name": medicine.name},
                ip_address=ip_address,
            )
            db.commit()
        return

    remaining_stock = int(
        db.scalar(
            select(func.coalesce(func.sum(Batch.quantity), 0)).where(
                Batch.medicine_id == medicine.id
            )
        )
        or 0
    )
    if remaining_stock > 0:
        raise ConflictError(
            "Cannot delete medicine with remaining stock on hand; adjust stock to 0 or deactivate it."
        )

    movement_count = int(
        db.scalar(
            select(func.count(StockMovement.id)).where(
                StockMovement.medicine_id == medicine.id
            )
        )
        or 0
    )
    if movement_count > 0:
        raise ConflictError(
            "Cannot hard-delete medicine with stock movement history; deactivate it with soft=true."
        )

    med_name = medicine.name
    db.delete(medicine)
    record_audit(
        db,
        user_id=actor.id,
        action="medicine.deleted",
        entity_type="medicine",
        entity_id=str(medicine_id),
        details={"name": med_name},
        ip_address=ip_address,
    )
    db.commit()
