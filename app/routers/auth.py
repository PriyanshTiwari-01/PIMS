"""Authentication API routes (login, logout, current user, password change)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.security import LoginRateLimiter, create_session_token
from app.database import get_db
from app.dependencies import (
    get_app_settings,
    get_client_ip,
    get_current_user,
    get_optional_user,
    get_rate_limiter,
)
from app.models import User
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    LoginResponse,
    MessageResponse,
    UserResponse,
)
from app.services import auth_service

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login", response_model=LoginResponse)
def login(
    payload: LoginRequest,
    response: Response,
    db: Session = Depends(get_db),
    app_settings: Settings = Depends(get_app_settings),
    rate_limiter: LoginRateLimiter = Depends(get_rate_limiter),
    client_ip: str = Depends(get_client_ip),
) -> LoginResponse:
    """Authenticate credentials and issue an httpOnly signed session cookie."""
    user = auth_service.authenticate_user(
        db,
        username=payload.username,
        password=payload.password,
        client_ip=client_ip,
        rate_limiter=rate_limiter,
    )
    token = create_session_token(
        user_id=user.id,
        role=user.role,
        secret_key=app_settings.secret_key,
    )
    response.set_cookie(
        key=app_settings.session_cookie_name,
        value=token,
        max_age=app_settings.session_max_age_seconds,
        httponly=True,
        samesite="lax",
        secure=app_settings.cookie_secure,
        path="/",
    )
    return LoginResponse(user=UserResponse.model_validate(user))


@router.post("/logout", response_model=MessageResponse)
def logout(
    response: Response,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
    app_settings: Settings = Depends(get_app_settings),
    client_ip: str = Depends(get_client_ip),
) -> MessageResponse:
    """Clear the session cookie and record logout audit event."""
    auth_service.record_logout(db, user=user, ip_address=client_ip)
    response.delete_cookie(
        key=app_settings.session_cookie_name,
        path="/",
        httponly=True,
        samesite="lax",
        secure=app_settings.cookie_secure,
    )
    return MessageResponse(detail="Logged out")


@router.get("/me", response_model=UserResponse)
def me(current_user: User = Depends(get_current_user)) -> UserResponse:
    """Return the currently authenticated user profile."""
    return UserResponse.model_validate(current_user)


@router.post("/change-password", response_model=UserResponse, status_code=status.HTTP_200_OK)
def change_password(
    payload: ChangePasswordRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    client_ip: str = Depends(get_client_ip),
) -> UserResponse:
    """Change the authenticated user's password."""
    updated = auth_service.change_password(
        db,
        user=current_user,
        current_password=payload.current_password,
        new_password=payload.new_password,
        ip_address=client_ip,
    )
    return UserResponse.model_validate(updated)
