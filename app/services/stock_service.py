"""Stock movement ledger service: receipts, FEFO dispensing, and atomic adjustments."""

from __future__ import annotations

import math
from datetime import date, datetime, time, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, NotFoundError, ValidationDomainError
from app.core.limits import MAX_PAGE
from app.core.search import LIKE_ESCAPE_CHAR, build_ilike_pattern
from app.models import Batch, Medicine, StockMovement, User
from app.schemas.common import PaginatedResponse
from app.schemas.stock import (
    StockAdjustRequest,
    StockDispenseRequest,
    StockDispenseResult,
    StockMovementCreateRequest,
    StockMovementResponse,
)
from app.services.audit_helper import record_audit


def _build_movement_base_query():
    return (
        select(
            StockMovement,
            Medicine.name.label("medicine_name"),
            Medicine.form.label("medicine_form"),
            Medicine.strength.label("medicine_strength"),
            Batch.batch_no.label("batch_no"),
            User.username.label("username"),
            User.full_name.label("user_full_name"),
        )
        .join(Medicine, StockMovement.medicine_id == Medicine.id)
        .join(Batch, StockMovement.batch_id == Batch.id)
        .outerjoin(User, StockMovement.user_id == User.id)
    )


def _row_to_response(row) -> StockMovementResponse:
    mv: StockMovement = row[0]
    return StockMovementResponse(
        id=mv.id,
        medicine_id=mv.medicine_id,
        medicine_name=row[1],
        medicine_form=row[2],
        medicine_strength=row[3],
        batch_id=mv.batch_id,
        batch_no=row[4],
        user_id=mv.user_id,
        username=row[5],
        user_full_name=row[6],
        movement_type=mv.movement_type,  # type: ignore[arg-type]
        quantity_delta=mv.quantity_delta,
        quantity_after=mv.quantity_after,
        reason=mv.reason,
        reference=mv.reference,
        created_at=mv.created_at,
    )


def list_movements(
    db: Session,
    *,
    medicine_id: int | None = None,
    batch_id: int | None = None,
    user_id: int | None = None,
    movement_type: str | None = None,
    q: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    sort_dir: str = "desc",
    page: int = 1,
    page_size: int = 20,
) -> PaginatedResponse[StockMovementResponse]:
    """List stock movements with filters, search, date bounds, and pagination."""
    if page < 1 or page > MAX_PAGE:
        raise ValidationDomainError(f"Page must be between 1 and {MAX_PAGE}.")
    if page_size < 1 or page_size > 100:
        raise ValidationDomainError("Page size must be between 1 and 100.")
    if sort_dir not in ("asc", "desc"):
        raise ValidationDomainError("sort_dir must be 'asc' or 'desc'.")
    if movement_type is not None and movement_type not in ("in", "out", "adjust"):
        raise ValidationDomainError("movement_type must be 'in', 'out', or 'adjust'.")
    if date_from is not None and date_to is not None and date_from > date_to:
        raise ValidationDomainError("date_from must not be after date_to.")

    stmt = _build_movement_base_query()

    if medicine_id is not None:
        stmt = stmt.where(StockMovement.medicine_id == medicine_id)
    if batch_id is not None:
        stmt = stmt.where(StockMovement.batch_id == batch_id)
    if user_id is not None:
        stmt = stmt.where(StockMovement.user_id == user_id)
    if movement_type is not None:
        stmt = stmt.where(StockMovement.movement_type == movement_type)
    if date_from is not None:
        start_dt = datetime.combine(date_from, time.min, tzinfo=timezone.utc)
        stmt = stmt.where(StockMovement.created_at >= start_dt)
    if date_to is not None:
        end_dt = datetime.combine(date_to, time.max, tzinfo=timezone.utc)
        stmt = stmt.where(StockMovement.created_at <= end_dt)
    if q is not None and q.strip():
        term = build_ilike_pattern(q)
        stmt = stmt.where(
            or_(
                Medicine.name.ilike(term, escape=LIKE_ESCAPE_CHAR),
                Batch.batch_no.ilike(term, escape=LIKE_ESCAPE_CHAR),
                StockMovement.reason.ilike(term, escape=LIKE_ESCAPE_CHAR),
                StockMovement.reference.ilike(term, escape=LIKE_ESCAPE_CHAR),
                User.username.ilike(term, escape=LIKE_ESCAPE_CHAR),
            )
        )

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    order_clauses = (
        (StockMovement.created_at.asc(), StockMovement.id.asc())
        if sort_dir == "asc"
        else (StockMovement.created_at.desc(), StockMovement.id.desc())
    )
    rows = db.execute(
        stmt.order_by(*order_clauses)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return PaginatedResponse[StockMovementResponse](
        items=[_row_to_response(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def get_movement(db: Session, movement_id: int) -> StockMovementResponse:
    """Return a single stock movement ledger row."""
    row = db.execute(_build_movement_base_query().where(StockMovement.id == movement_id)).first()
    if row is None:
        raise NotFoundError(f"Stock movement {movement_id} not found.")
    return _row_to_response(row)


def _apply_batch_movement(
    db: Session,
    *,
    batch: Batch,
    movement_type: str,
    quantity_delta: int,
    reason: str,
    reference: str | None,
    actor: User,
) -> StockMovement:
    """Mutate batch quantity and append a StockMovement row in the active transaction."""
    new_qty = batch.quantity + quantity_delta
    if new_qty < 0:
        raise ConflictError(
            f"Insufficient stock in batch '{batch.batch_no}' "
            f"(available {batch.quantity}, change {quantity_delta})."
        )
    batch.quantity = new_qty
    movement = StockMovement(
        medicine_id=batch.medicine_id,
        batch_id=batch.id,
        user_id=actor.id,
        movement_type=movement_type,
        quantity_delta=quantity_delta,
        quantity_after=new_qty,
        reason=reason,
        reference=reference,
    )
    db.add(movement)
    return movement


def record_movement(
    db: Session,
    *,
    payload: StockMovementCreateRequest,
    actor: User,
    ip_address: str | None = None,
    reference_date: date | None = None,
) -> StockMovementResponse:
    """Record a stock movement ('in', 'out', or 'adjust') and update batch quantity atomically."""
    batch = db.get(Batch, payload.batch_id)
    if batch is None:
        raise NotFoundError(f"Batch {payload.batch_id} not found.")

    today = reference_date or date.today()
    if payload.movement_type == "out" and not payload.allow_expired and batch.expiry_date < today:
        raise ConflictError(
            f"Batch '{batch.batch_no}' expired on {batch.expiry_date.isoformat()}; cannot dispense."
        )

    movement = _apply_batch_movement(
        db,
        batch=batch,
        movement_type=payload.movement_type,
        quantity_delta=payload.quantity_delta,
        reason=payload.reason,
        reference=payload.reference,
        actor=actor,
    )
    db.flush()

    record_audit(
        db,
        user_id=actor.id,
        action="stock.movement",
        entity_type="batch",
        entity_id=str(batch.id),
        details={
            "movement_id": movement.id,
            "medicine_id": batch.medicine_id,
            "batch_no": batch.batch_no,
            "movement_type": payload.movement_type,
            "quantity_delta": payload.quantity_delta,
            "quantity_after": movement.quantity_after,
            "reason": payload.reason,
            "reference": payload.reference,
        },
        ip_address=ip_address,
    )
    db.commit()
    return get_movement(db, movement.id)


def adjust_batch_stock(
    db: Session,
    *,
    batch_id: int,
    payload: StockAdjustRequest,
    actor: User,
    ip_address: str | None = None,
) -> StockMovementResponse:
    """Adjust a batch quantity via delta or physical count and write an 'adjust' movement row."""
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise NotFoundError(f"Batch {batch_id} not found.")

    if payload.new_quantity is not None:
        delta = payload.new_quantity - batch.quantity
        if delta == 0:
            raise ValidationDomainError(
                f"Batch '{batch.batch_no}' already has quantity {batch.quantity}; no adjustment needed."
            )
    else:
        assert payload.quantity_delta is not None
        delta = payload.quantity_delta

    movement = _apply_batch_movement(
        db,
        batch=batch,
        movement_type="adjust",
        quantity_delta=delta,
        reason=payload.reason,
        reference=payload.reference,
        actor=actor,
    )
    db.flush()

    record_audit(
        db,
        user_id=actor.id,
        action="stock.adjusted",
        entity_type="batch",
        entity_id=str(batch.id),
        details={
            "movement_id": movement.id,
            "medicine_id": batch.medicine_id,
            "batch_no": batch.batch_no,
            "quantity_delta": delta,
            "quantity_after": movement.quantity_after,
            "reason": payload.reason,
            "reference": payload.reference,
        },
        ip_address=ip_address,
    )
    db.commit()
    return get_movement(db, movement.id)


def dispense_stock(
    db: Session,
    *,
    payload: StockDispenseRequest,
    actor: User,
    ip_address: str | None = None,
) -> StockDispenseResult:
    """Dispense stock from a specific batch or across non-expired batches in FEFO order."""
    today = payload.reference_date or date.today()
    created_movements: list[StockMovement] = []

    if payload.batch_id is not None:
        batch = db.get(Batch, payload.batch_id)
        if batch is None:
            raise NotFoundError(f"Batch {payload.batch_id} not found.")
        if payload.medicine_id is not None and batch.medicine_id != payload.medicine_id:
            raise ValidationDomainError(
                f"Batch {payload.batch_id} does not belong to medicine {payload.medicine_id}."
            )
        if not payload.allow_expired and batch.expiry_date < today:
            raise ConflictError(
                f"Batch '{batch.batch_no}' expired on {batch.expiry_date.isoformat()}; cannot dispense."
            )
        mv = _apply_batch_movement(
            db,
            batch=batch,
            movement_type="out",
            quantity_delta=-payload.quantity,
            reason=payload.reason,
            reference=payload.reference,
            actor=actor,
        )
        created_movements.append(mv)
        target_medicine_id = batch.medicine_id
    else:
        assert payload.medicine_id is not None
        medicine = db.get(Medicine, payload.medicine_id)
        if medicine is None:
            raise NotFoundError(f"Medicine {payload.medicine_id} not found.")

        stmt = select(Batch).where(
            Batch.medicine_id == medicine.id,
            Batch.quantity > 0,
        )
        if not payload.allow_expired:
            stmt = stmt.where(Batch.expiry_date >= today)

        batches = list(db.scalars(stmt.order_by(Batch.expiry_date.asc(), Batch.id.asc())).all())
        available = sum(b.quantity for b in batches)
        if available < payload.quantity:
            raise ConflictError(
                f"Insufficient non-expired stock for '{medicine.name}' "
                f"(available {available}, requested {payload.quantity})."
            )

        remaining = payload.quantity
        for batch in batches:
            if remaining == 0:
                break
            take = min(batch.quantity, remaining)
            mv = _apply_batch_movement(
                db,
                batch=batch,
                movement_type="out",
                quantity_delta=-take,
                reason=payload.reason,
                reference=payload.reference,
                actor=actor,
            )
            created_movements.append(mv)
            remaining -= take
        target_medicine_id = medicine.id

    db.flush()
    record_audit(
        db,
        user_id=actor.id,
        action="stock.dispensed",
        entity_type="medicine",
        entity_id=str(target_medicine_id),
        details={
            "total_dispensed": payload.quantity,
            "movement_ids": [m.id for m in created_movements],
            "reason": payload.reason,
            "reference": payload.reference,
        },
        ip_address=ip_address,
    )
    db.commit()

    return StockDispenseResult(
        medicine_id=target_medicine_id,
        total_dispensed=payload.quantity,
        movements=[get_movement(db, m.id) for m in created_movements],
    )
