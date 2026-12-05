"""Stock movement ledger, FEFO dispensing, and batch adjustment API endpoints."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.core.limits import MAX_PAGE, MAX_SQLITE_INT
from app.database import get_db
from app.dependencies import get_client_ip, require_staff
from app.models import Batch, Medicine, User
from app.schemas.common import PaginatedResponse
from app.schemas.medicine import SortDirection
from app.schemas.stock import (
    MovementType,
    StockAdjustRequest,
    StockDispenseRequest,
    StockDispenseResult,
    StockMovementCreateRequest,
    StockMovementResponse,
)
from app.services import stock_service

router = APIRouter(tags=["stock"])


@router.get("/api/stock/movements", response_model=PaginatedResponse[StockMovementResponse])
def list_movements(
    medicine_id: int | None = Query(default=None, ge=1, le=MAX_SQLITE_INT),
    batch_id: int | None = Query(default=None, ge=1, le=MAX_SQLITE_INT),
    user_id: int | None = Query(default=None, ge=1, le=MAX_SQLITE_INT),
    movement_type: MovementType | None = Query(default=None),
    q: str | None = Query(default=None, description="Search medicine, batch, reason, reference, or user"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    sort_dir: SortDirection = Query(default="desc"),
    page: int = Query(default=1, ge=1, le=MAX_PAGE),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    _user: User = Depends(require_staff),
) -> PaginatedResponse[StockMovementResponse]:
    """List stock movements with filters and pagination."""
    return stock_service.list_movements(
        db,
        medicine_id=medicine_id,
        batch_id=batch_id,
        user_id=user_id,
        movement_type=movement_type,
        q=q,
        date_from=date_from,
        date_to=date_to,
        sort_dir=sort_dir,
        page=page,
        page_size=page_size,
    )


@router.get("/api/stock/movements/{movement_id}", response_model=StockMovementResponse)
def get_movement(
    movement_id: int = Path(..., ge=1, le=MAX_SQLITE_INT),
    db: Session = Depends(get_db),
    _user: User = Depends(require_staff),
) -> StockMovementResponse:
    """Retrieve a single stock movement ledger entry."""
    return stock_service.get_movement(db, movement_id)


@router.post(
    "/api/stock/movements",
    response_model=StockMovementResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_movement(
    payload: StockMovementCreateRequest,
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
    client_ip: str = Depends(get_client_ip),
) -> StockMovementResponse:
    """Record a stock movement ('in', 'out', or 'adjust') and update batch quantity."""
    return stock_service.record_movement(
        db,
        payload=payload,
        actor=current_user,
        ip_address=client_ip,
        reference_date=reference_date,
    )


@router.post(
    "/api/stock/dispense",
    response_model=StockDispenseResult,
    status_code=status.HTTP_201_CREATED,
)
def dispense_stock(
    payload: StockDispenseRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
    client_ip: str = Depends(get_client_ip),
) -> StockDispenseResult:
    """Dispense stock from a specific batch or automatically via FEFO."""
    return stock_service.dispense_stock(
        db, payload=payload, actor=current_user, ip_address=client_ip
    )


@router.post(
    "/api/batches/{batch_id}/adjust",
    response_model=StockMovementResponse,
    status_code=status.HTTP_201_CREATED,
)
def adjust_batch_stock(
    payload: StockAdjustRequest,
    batch_id: int = Path(..., ge=1, le=MAX_SQLITE_INT),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
    client_ip: str = Depends(get_client_ip),
) -> StockMovementResponse:
    """Adjust a batch quantity via delta or physical count and record an 'adjust' movement."""
    return stock_service.adjust_batch_stock(
        db,
        batch_id=batch_id,
        payload=payload,
        actor=current_user,
        ip_address=client_ip,
    )


@router.get(
    "/api/batches/{batch_id}/movements",
    response_model=PaginatedResponse[StockMovementResponse],
)
def list_batch_movements(
    batch_id: int = Path(..., ge=1, le=MAX_SQLITE_INT),
    sort_dir: SortDirection = Query(default="desc"),
    page: int = Query(default=1, ge=1, le=MAX_PAGE),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    _user: User = Depends(require_staff),
) -> PaginatedResponse[StockMovementResponse]:
    """List stock movement history for a specific batch."""
    if db.get(Batch, batch_id) is None:
        raise NotFoundError(f"Batch {batch_id} not found.")
    return stock_service.list_movements(
        db, batch_id=batch_id, sort_dir=sort_dir, page=page, page_size=page_size
    )


@router.get(
    "/api/medicines/{medicine_id}/movements",
    response_model=PaginatedResponse[StockMovementResponse],
)
def list_medicine_movements(
    medicine_id: int = Path(..., ge=1, le=MAX_SQLITE_INT),
    sort_dir: SortDirection = Query(default="desc"),
    page: int = Query(default=1, ge=1, le=MAX_PAGE),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    _user: User = Depends(require_staff),
) -> PaginatedResponse[StockMovementResponse]:
    """List stock movement history for a specific medicine across all batches."""
    if db.get(Medicine, medicine_id) is None:
        raise NotFoundError(f"Medicine {medicine_id} not found.")
    return stock_service.list_movements(
        db, medicine_id=medicine_id, sort_dir=sort_dir, page=page, page_size=page_size
    )
