"""Shared FastAPI dependencies for authentication, authorization, and request context."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core.security import LoginRateLimiter, verify_session_token
from app.database import get_db
from app.models import User


def get_app_settings(request: Request) -> Settings:
    """Return Settings attached to app.state or fallback to cached settings."""
    state_settings = getattr(request.app.state, "settings", None)
    return state_settings if isinstance(state_settings, Settings) else get_settings()


def get_rate_limiter(request: Request) -> LoginRateLimiter:
    """Return the LoginRateLimiter instance attached to app.state."""
    limiter = getattr(request.app.state, "rate_limiter", None)
    if isinstance(limiter, LoginRateLimiter):
        return limiter
    app_settings = get_app_settings(request)
    limiter = LoginRateLimiter(
        max_attempts=app_settings.login_rate_limit_attempts,
        window_seconds=app_settings.login_rate_limit_window_seconds,
    )
    request.app.state.rate_limiter = limiter
    return limiter


def get_client_ip(request: Request) -> str:
    """Return client IP address from the direct socket peer."""
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def get_optional_user(
    request: Request,
    db: Session = Depends(get_db),
    app_settings: Settings = Depends(get_app_settings),
) -> User | None:
    """Resolve authenticated active user from signed session cookie, or None."""
    token = request.cookies.get(app_settings.session_cookie_name)
    if not token:
        return None
    payload = verify_session_token(
        token,
        secret_key=app_settings.secret_key,
        max_age_seconds=app_settings.session_max_age_seconds,
    )
    if payload is None:
        return None
    user = db.get(User, payload["uid"])
    if user is None or not user.is_active:
        return None
    return user


def get_current_user(user: User | None = Depends(get_optional_user)) -> User:
    """Require an authenticated active user."""
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )
    return user


def require_roles(*allowed_roles: str) -> Callable[[User], User]:
    """Build a FastAPI dependency enforcing that the current user holds an allowed role."""

    def _checker(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions.",
            )
        if user.role == "admin" and user.must_reset_password:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Password change required before accessing this resource.",
            )
        return user

    return _checker


require_admin = require_roles("admin")
require_staff = require_roles("admin", "pharmacist")
