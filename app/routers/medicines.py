"""Medicine catalog API endpoints (CRUD, search, filter, sort, pagination)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query, Response, status
from sqlalchemy.orm import Session

from app.core.limits import MAX_PAGE, MAX_SQLITE_INT

from app.database import get_db
from app.dependencies import get_client_ip, require_admin, require_staff
from app.models import User
from app.schemas.common import PaginatedResponse
from app.schemas.medicine import (
    MedicineCreateRequest,
    MedicineResponse,
    MedicineSortField,
    MedicineUpdateRequest,
    SortDirection,
)
from app.services import medicine_service

router = APIRouter(prefix="/api/medicines", tags=["medicines"])


@router.get("", response_model=PaginatedResponse[MedicineResponse])
def list_medicines(
    q: str | None = Query(default=None, description="Search name, generic, SKU, form, strength, or supplier"),
    form: str | None = Query(default=None, description="Filter by dosage form"),
    supplier_id: int | None = Query(default=None, ge=1, le=MAX_SQLITE_INT),
    active_only: bool | None = Query(default=True, description="True=active, False=inactive, null=all"),
    low_stock_only: bool = Query(default=False),
    sort_by: MedicineSortField = Query(default="name"),
    sort_dir: SortDirection = Query(default="asc"),
    page: int = Query(default=1, ge=1, le=MAX_PAGE),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    _user: User = Depends(require_staff),
) -> PaginatedResponse[MedicineResponse]:
    """List medicines with search, filtering, sorting, and pagination."""
    return medicine_service.list_medicines(
        db,
        q=q,
        form=form,
        supplier_id=supplier_id,
        active_only=active_only,
        low_stock_only=low_stock_only,
        sort_by=sort_by,
        sort_dir=sort_dir,
        page=page,
        page_size=page_size,
    )


@router.get("/{medicine_id}", response_model=MedicineResponse)
def get_medicine(
    medicine_id: int = Path(..., ge=1, le=MAX_SQLITE_INT),
    db: Session = Depends(get_db),
    _user: User = Depends(require_staff),
) -> MedicineResponse:
    """Get details and stock summary for a single medicine."""
    return medicine_service.get_medicine(db, medicine_id)


@router.post("", response_model=MedicineResponse, status_code=status.HTTP_201_CREATED)
def create_medicine(
    payload: MedicineCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
    client_ip: str = Depends(get_client_ip),
) -> MedicineResponse:
    """Create a new medicine catalog item."""
    return medicine_service.create_medicine(
        db, payload=payload, actor=current_user, ip_address=client_ip
    )


@router.patch("/{medicine_id}", response_model=MedicineResponse)
def update_medicine(
    payload: MedicineUpdateRequest,
    medicine_id: int = Path(..., ge=1, le=MAX_SQLITE_INT),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
    client_ip: str = Depends(get_client_ip),
) -> MedicineResponse:
    """Update a medicine catalog item."""
    return medicine_service.update_medicine(
        db,
        medicine_id=medicine_id,
        payload=payload,
        actor=current_user,
        ip_address=client_ip,
    )


@router.delete("/{medicine_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_medicine(
    medicine_id: int = Path(..., ge=1, le=MAX_SQLITE_INT),
    soft: bool = Query(default=False, description="Deactivate instead of deleting"),
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_admin),
    client_ip: str = Depends(get_client_ip),
) -> Response:
    """Delete or soft-deactivate a medicine (admin only)."""
    medicine_service.delete_medicine(
        db,
        medicine_id=medicine_id,
        actor=current_admin,
        soft=soft,
        ip_address=client_ip,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
