"""Supplier directory service layer with linked catalog counts and audit logging."""

from __future__ import annotations

import math

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, NotFoundError, ValidationDomainError
from app.core.limits import MAX_PAGE
from app.core.search import LIKE_ESCAPE_CHAR, build_ilike_pattern
from app.models import Batch, Medicine, Supplier, User
from app.schemas.common import PaginatedResponse
from app.schemas.supplier import (
    SupplierCreateRequest,
    SupplierResponse,
    SupplierUpdateRequest,
)
from app.services.audit_helper import record_audit


def _build_supplier_base_query():
    med_agg = (
        select(
            Medicine.supplier_id.label("supplier_id"),
            func.count(Medicine.id).label("medicine_count"),
        )
        .where(Medicine.supplier_id.is_not(None))
        .group_by(Medicine.supplier_id)
        .subquery()
    )
    batch_agg = (
        select(
            Batch.supplier_id.label("supplier_id"),
            func.count(Batch.id).label("batch_count"),
        )
        .where(Batch.supplier_id.is_not(None))
        .group_by(Batch.supplier_id)
        .subquery()
    )

    med_count = func.coalesce(med_agg.c.medicine_count, 0).label("medicine_count")
    batch_count = func.coalesce(batch_agg.c.batch_count, 0).label("batch_count")

    stmt = (
        select(Supplier, med_count, batch_count)
        .outerjoin(med_agg, med_agg.c.supplier_id == Supplier.id)
        .outerjoin(batch_agg, batch_agg.c.supplier_id == Supplier.id)
    )
    return stmt


def _row_to_response(row) -> SupplierResponse:
    sup: Supplier = row[0]
    return SupplierResponse(
        id=sup.id,
        name=sup.name,
        contact_name=sup.contact_name,
        phone=sup.phone,
        email=sup.email,
        address=sup.address,
        notes=sup.notes,
        is_active=sup.is_active,
        medicine_count=int(row[1] or 0),
        batch_count=int(row[2] or 0),
        created_at=sup.created_at,
        updated_at=sup.updated_at,
    )


def _validate_unique_name(
    db: Session, name: str, *, exclude_supplier_id: int | None = None
) -> None:
    stmt = select(Supplier.id).where(func.lower(Supplier.name) == name.lower())
    if exclude_supplier_id is not None:
        stmt = stmt.where(Supplier.id != exclude_supplier_id)
    if db.scalar(stmt) is not None:
        raise ConflictError(f"A supplier named '{name}' already exists.")


def list_suppliers(
    db: Session,
    *,
    q: str | None = None,
    active_only: bool | None = True,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedResponse[SupplierResponse]:
    """List suppliers with search, active status filter, and pagination."""
    if page < 1 or page > MAX_PAGE:
        raise ValidationDomainError(f"Page must be between 1 and {MAX_PAGE}.")
    if page_size < 1 or page_size > 100:
        raise ValidationDomainError("Page size must be between 1 and 100.")

    stmt = _build_supplier_base_query()
    if active_only is not None:
        stmt = stmt.where(Supplier.is_active.is_(active_only))

    if q is not None and q.strip():
        term = build_ilike_pattern(q)
        stmt = stmt.where(
            or_(
                Supplier.name.ilike(term, escape=LIKE_ESCAPE_CHAR),
                Supplier.contact_name.ilike(term, escape=LIKE_ESCAPE_CHAR),
                Supplier.phone.ilike(term, escape=LIKE_ESCAPE_CHAR),
                Supplier.email.ilike(term, escape=LIKE_ESCAPE_CHAR),
                Supplier.address.ilike(term, escape=LIKE_ESCAPE_CHAR),
            )
        )

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    rows = db.execute(
        stmt.order_by(func.lower(Supplier.name).asc(), Supplier.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return PaginatedResponse[SupplierResponse](
        items=[_row_to_response(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def get_supplier(db: Session, supplier_id: int) -> SupplierResponse:
    """Return a single supplier with linked medicine and batch counts."""
    row = db.execute(
        _build_supplier_base_query().where(Supplier.id == supplier_id)
    ).first()
    if row is None:
        raise NotFoundError(f"Supplier {supplier_id} not found.")
    return _row_to_response(row)


def create_supplier(
    db: Session,
    *,
    payload: SupplierCreateRequest,
    actor: User,
    ip_address: str | None = None,
) -> SupplierResponse:
    """Create a new supplier and record an audit log entry."""
    _validate_unique_name(db, payload.name)

    supplier = Supplier(
        name=payload.name,
        contact_name=payload.contact_name,
        phone=payload.phone,
        email=payload.email,
        address=payload.address,
        notes=payload.notes,
        is_active=payload.is_active,
    )
    db.add(supplier)
    db.flush()

    record_audit(
        db,
        user_id=actor.id,
        action="supplier.created",
        entity_type="supplier",
        entity_id=str(supplier.id),
        details={"name": supplier.name},
        ip_address=ip_address,
    )
    db.commit()
    return get_supplier(db, supplier.id)


def update_supplier(
    db: Session,
    *,
    supplier_id: int,
    payload: SupplierUpdateRequest,
    actor: User,
    ip_address: str | None = None,
) -> SupplierResponse:
    """Update supplier details and record changed fields in audit_log."""
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise NotFoundError(f"Supplier {supplier_id} not found.")

    updates = payload.model_dump(exclude_unset=True)
    if "name" in updates and updates["name"] is not None:
        _validate_unique_name(db, updates["name"], exclude_supplier_id=supplier.id)

    changes: dict[str, object] = {}
    for field_name, new_value in updates.items():
        if getattr(supplier, field_name) != new_value:
            changes[field_name] = new_value
            setattr(supplier, field_name, new_value)

    if changes:
        record_audit(
            db,
            user_id=actor.id,
            action="supplier.updated",
            entity_type="supplier",
            entity_id=str(supplier.id),
            details=changes,
            ip_address=ip_address,
        )
        db.commit()
    return get_supplier(db, supplier.id)


def delete_supplier(
    db: Session,
    *,
    supplier_id: int,
    actor: User,
    soft: bool = False,
    ip_address: str | None = None,
) -> None:
    """Soft-deactivate or hard-delete a supplier when unlinked."""
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise NotFoundError(f"Supplier {supplier_id} not found.")

    if soft:
        if supplier.is_active:
            supplier.is_active = False
            record_audit(
                db,
                user_id=actor.id,
                action="supplier.deactivated",
                entity_type="supplier",
                entity_id=str(supplier.id),
                details={"name": supplier.name},
                ip_address=ip_address,
            )
            db.commit()
        return

    linked_medicines = int(
        db.scalar(select(func.count(Medicine.id)).where(Medicine.supplier_id == supplier.id))
        or 0
    )
    linked_batches = int(
        db.scalar(select(func.count(Batch.id)).where(Batch.supplier_id == supplier.id))
        or 0
    )
    if linked_medicines > 0 or linked_batches > 0:
        raise ConflictError(
            "Cannot delete supplier with linked medicines or batches; deactivate it instead."
        )

    supplier_name = supplier.name
    db.delete(supplier)
    record_audit(
        db,
        user_id=actor.id,
        action="supplier.deleted",
        entity_type="supplier",
        entity_id=str(supplier_id),
        details={"name": supplier_name},
        ip_address=ip_address,
    )
    db.commit()
