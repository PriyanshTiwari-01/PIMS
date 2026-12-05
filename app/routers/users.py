"""Admin-only user management API routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path, status
from sqlalchemy.orm import Session

from app.core.limits import MAX_SQLITE_INT

from app.database import get_db
from app.dependencies import get_client_ip, require_admin
from app.models import User
from app.schemas.auth import UserCreateRequest, UserResponse, UserUpdateRequest
from app.services import auth_service

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("", response_model=list[UserResponse])
def list_users(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> list[UserResponse]:
    """List all application user accounts (admin only)."""
    return [UserResponse.model_validate(u) for u in auth_service.list_users(db)]


@router.post("", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def create_user(
    payload: UserCreateRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    client_ip: str = Depends(get_client_ip),
) -> UserResponse:
    """Create a new user account (admin only)."""
    user = auth_service.create_user(
        db, payload=payload, actor=admin, ip_address=client_ip
    )
    return UserResponse.model_validate(user)


@router.patch("/{user_id}", response_model=UserResponse)
def update_user(
    payload: UserUpdateRequest,
    user_id: int = Path(..., ge=1, le=MAX_SQLITE_INT),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    client_ip: str = Depends(get_client_ip),
) -> UserResponse:
    """Update user metadata, role, or activation state (admin only)."""
    user = auth_service.update_user(
        db, user_id=user_id, payload=payload, actor=admin, ip_address=client_ip
    )
    return UserResponse.model_validate(user)
