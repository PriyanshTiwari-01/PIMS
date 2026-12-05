"""Supplier directory API endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query, Response, status
from sqlalchemy.orm import Session

from app.core.limits import MAX_PAGE, MAX_SQLITE_INT

from app.database import get_db
from app.dependencies import get_client_ip, require_admin, require_staff
from app.models import User
from app.schemas.common import PaginatedResponse
from app.schemas.supplier import (
    SupplierCreateRequest,
    SupplierResponse,
    SupplierUpdateRequest,
)
from app.services import supplier_service

router = APIRouter(prefix="/api/suppliers", tags=["suppliers"])


@router.get("", response_model=PaginatedResponse[SupplierResponse])
def list_suppliers(
    q: str | None = Query(default=None),
    active_only: bool | None = Query(default=True),
    page: int = Query(default=1, ge=1, le=MAX_PAGE),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    _user: User = Depends(require_staff),
) -> PaginatedResponse[SupplierResponse]:
    """List suppliers with search, status filtering, and pagination."""
    return supplier_service.list_suppliers(
        db, q=q, active_only=active_only, page=page, page_size=page_size
    )


@router.get("/{supplier_id}", response_model=SupplierResponse)
def get_supplier(
    supplier_id: int = Path(..., ge=1, le=MAX_SQLITE_INT),
    db: Session = Depends(get_db),
    _user: User = Depends(require_staff),
) -> SupplierResponse:
    """Get a single supplier and linked counts."""
    return supplier_service.get_supplier(db, supplier_id)


@router.post("", response_model=SupplierResponse, status_code=status.HTTP_201_CREATED)
def create_supplier(
    payload: SupplierCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
    client_ip: str = Depends(get_client_ip),
) -> SupplierResponse:
    """Create a new supplier."""
    return supplier_service.create_supplier(
        db, payload=payload, actor=current_user, ip_address=client_ip
    )


@router.patch("/{supplier_id}", response_model=SupplierResponse)
def update_supplier(
    payload: SupplierUpdateRequest,
    supplier_id: int = Path(..., ge=1, le=MAX_SQLITE_INT),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
    client_ip: str = Depends(get_client_ip),
) -> SupplierResponse:
    """Update an existing supplier."""
    return supplier_service.update_supplier(
        db,
        supplier_id=supplier_id,
        payload=payload,
        actor=current_user,
        ip_address=client_ip,
    )


@router.delete("/{supplier_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_supplier(
    supplier_id: int = Path(..., ge=1, le=MAX_SQLITE_INT),
    soft: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_admin),
    client_ip: str = Depends(get_client_ip),
) -> Response:
    """Delete or soft-deactivate a supplier (admin only)."""
    supplier_service.delete_supplier(
        db,
        supplier_id=supplier_id,
        actor=current_admin,
        soft=soft,
        ip_address=client_ip,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
