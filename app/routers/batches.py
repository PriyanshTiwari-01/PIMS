"""Batch API endpoints with ISO expiry status and FEFO ordering."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Path, Query, Response, status
from sqlalchemy.orm import Session

from app.core.limits import MAX_PAGE, MAX_SQLITE_INT

from app.database import get_db
from app.dependencies import get_client_ip, require_admin, require_staff
from app.models import User
from app.schemas.batch import (
    BatchCreateRequest,
    BatchResponse,
    BatchSortField,
    BatchUpdateRequest,
    ExpiryFilter,
)
from app.schemas.common import PaginatedResponse
from app.schemas.medicine import SortDirection
from app.services import batch_service

router = APIRouter(tags=["batches"])


@router.get("/api/batches", response_model=PaginatedResponse[BatchResponse])
def list_batches(
    medicine_id: int | None = Query(default=None, ge=1, le=MAX_SQLITE_INT),
    supplier_id: int | None = Query(default=None, ge=1, le=MAX_SQLITE_INT),
    q: str | None = Query(default=None, description="Search batch number, medicine name, or SKU"),
    expiry_status: ExpiryFilter | None = Query(default=None),
    in_stock_only: bool = Query(default=False),
    sort_by: BatchSortField = Query(default="expiry_date"),
    sort_dir: SortDirection = Query(default="asc"),
    page: int = Query(default=1, ge=1, le=MAX_PAGE),
    page_size: int = Query(default=20, ge=1, le=100),
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
    _user: User = Depends(require_staff),
) -> PaginatedResponse[BatchResponse]:
    """List batches with FEFO default sort, expiry bucket filtering, and pagination."""
    return batch_service.list_batches(
        db,
        medicine_id=medicine_id,
        supplier_id=supplier_id,
        q=q,
        expiry_status=expiry_status,
        in_stock_only=in_stock_only,
        sort_by=sort_by,
        sort_dir=sort_dir,
        page=page,
        page_size=page_size,
        reference_date=reference_date,
    )


@router.get(
    "/api/medicines/{medicine_id}/batches",
    response_model=PaginatedResponse[BatchResponse],
)
def list_medicine_batches(
    medicine_id: int = Path(..., ge=1, le=MAX_SQLITE_INT),
    in_stock_only: bool = Query(default=False),
    page: int = Query(default=1, ge=1, le=MAX_PAGE),
    page_size: int = Query(default=50, ge=1, le=100),
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
    _user: User = Depends(require_staff),
) -> PaginatedResponse[BatchResponse]:
    """List batches for a given medicine in FEFO (earliest expiry first) order."""
    return batch_service.list_medicine_batches(
        db,
        medicine_id=medicine_id,
        in_stock_only=in_stock_only,
        page=page,
        page_size=page_size,
        reference_date=reference_date,
    )


@router.get("/api/batches/{batch_id}", response_model=BatchResponse)
def get_batch(
    batch_id: int = Path(..., ge=1, le=MAX_SQLITE_INT),
    reference_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
    _user: User = Depends(require_staff),
) -> BatchResponse:
    """Get a single batch with ISO dates and expiry classification."""
    return batch_service.get_batch(db, batch_id, reference_date=reference_date)


@router.post(
    "/api/batches",
    response_model=BatchResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_batch(
    payload: BatchCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
    client_ip: str = Depends(get_client_ip),
) -> BatchResponse:
    """Register a new batch (and record an initial 'in' stock movement if initial_quantity > 0)."""
    return batch_service.create_batch(
        db, payload=payload, actor=current_user, ip_address=client_ip
    )


@router.patch("/api/batches/{batch_id}", response_model=BatchResponse)
def update_batch(
    payload: BatchUpdateRequest,
    batch_id: int = Path(..., ge=1, le=MAX_SQLITE_INT),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
    client_ip: str = Depends(get_client_ip),
) -> BatchResponse:
    """Update batch metadata (quantity cannot be modified directly)."""
    return batch_service.update_batch(
        db,
        batch_id=batch_id,
        payload=payload,
        actor=current_user,
        ip_address=client_ip,
    )


@router.delete("/api/batches/{batch_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_batch(
    batch_id: int = Path(..., ge=1, le=MAX_SQLITE_INT),
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_admin),
    client_ip: str = Depends(get_client_ip),
) -> Response:
    """Delete an empty batch with no movement history (admin only)."""
    batch_service.delete_batch(
        db, batch_id=batch_id, actor=current_admin, ip_address=client_ip
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
