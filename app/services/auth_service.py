"""Authentication, password management, and user administration services."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import (
    AuthenticationError,
    ConflictError,
    InactiveUserError,
    NotFoundError,
    RateLimitExceededError,
    ValidationDomainError,
)
from app.core.security import (
    LoginRateLimiter,
    hash_password,
    is_obvious_default_password,
    make_rate_limit_key,
    needs_rehash,
    verify_password,
)
from app.models import User
from app.schemas.auth import UserCreateRequest, UserUpdateRequest
from app.services.audit_helper import record_audit as _record_audit


def authenticate_user(
    db: Session,
    *,
    username: str,
    password: str,
    client_ip: str,
    rate_limiter: LoginRateLimiter,
) -> User:
    """Validate user credentials, enforce login rate limiting, and audit the outcome."""
    normalized_username = username.strip()
    rate_key = make_rate_limit_key(client_ip, normalized_username)

    limited, retry_after = rate_limiter.is_limited(rate_key)
    if limited:
        _record_audit(
            db,
            user_id=None,
            action="auth.login_rate_limited",
            entity_type="user",
            details={"username": normalized_username, "retry_after": retry_after},
            ip_address=client_ip,
        )
        db.commit()
        raise RateLimitExceededError(
            f"Too many failed login attempts. Try again in {retry_after} seconds.",
            retry_after=retry_after,
        )

    user = db.scalar(select(User).where(User.username == normalized_username))
    if user is None or not verify_password(user.password_hash, password):
        rate_limiter.record_failure(rate_key)
        _record_audit(
            db,
            user_id=user.id if user is not None else None,
            action="auth.login_failed",
            entity_type="user",
            entity_id=str(user.id) if user is not None else None,
            details={"username": normalized_username},
            ip_address=client_ip,
        )
        db.commit()
        raise AuthenticationError("Invalid username or password.")

    if not user.is_active:
        _record_audit(
            db,
            user_id=user.id,
            action="auth.login_blocked_inactive",
            entity_type="user",
            entity_id=str(user.id),
            ip_address=client_ip,
        )
        db.commit()
        raise InactiveUserError("User account is deactivated.")

    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)

    if (
        user.role == "admin"
        and is_obvious_default_password(password)
        and not user.must_reset_password
    ):
        user.must_reset_password = True
        _record_audit(
            db,
            user_id=user.id,
            action="auth.default_password_reset_forced",
            entity_type="user",
            entity_id=str(user.id),
            ip_address=client_ip,
        )

    rate_limiter.reset(rate_key)
    _record_audit(
        db,
        user_id=user.id,
        action="auth.login",
        entity_type="user",
        entity_id=str(user.id),
        ip_address=client_ip,
    )
    db.commit()
    db.refresh(user)
    return user


def record_logout(db: Session, *, user: User | None, ip_address: str | None = None) -> None:
    """Record a logout event in the audit log when an authenticated user logs out."""
    if user is None:
        return
    _record_audit(
        db,
        user_id=user.id,
        action="auth.logout",
        entity_type="user",
        entity_id=str(user.id),
        ip_address=ip_address,
    )
    db.commit()


def change_password(
    db: Session,
    *,
    user: User,
    current_password: str,
    new_password: str,
    ip_address: str | None = None,
) -> User:
    """Verify current password, store new Argon2 hash, and clear must_reset_password."""
    if not verify_password(user.password_hash, current_password):
        raise AuthenticationError("Current password is incorrect.")
    if current_password == new_password:
        raise ValidationDomainError("New password must be different from current password.")
    if is_obvious_default_password(new_password):
        raise ValidationDomainError("New password must not be an obvious default password.")

    user.password_hash = hash_password(new_password)
    user.must_reset_password = False
    _record_audit(
        db,
        user_id=user.id,
        action="auth.password_changed",
        entity_type="user",
        entity_id=str(user.id),
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(user)
    return user


def list_users(db: Session) -> list[User]:
    """Return all users ordered by username."""
    return list(db.scalars(select(User).order_by(User.username.asc())).all())


def create_user(
    db: Session,
    *,
    payload: UserCreateRequest,
    actor: User,
    ip_address: str | None = None,
) -> User:
    """Create a new user with a hashed password and audit entry."""
    existing = db.scalar(
        select(User).where(func.lower(User.username) == payload.username.lower())
    )
    if existing is not None:
        raise ConflictError(f"Username '{payload.username}' already exists.")
    if is_obvious_default_password(payload.password):
        raise ValidationDomainError("Password must not be an obvious default password.")

    user = User(
        username=payload.username,
        full_name=payload.full_name,
        password_hash=hash_password(payload.password),
        role=payload.role,
        is_active=True,
        must_reset_password=payload.must_reset_password,
    )
    db.add(user)
    db.flush()

    _record_audit(
        db,
        user_id=actor.id,
        action="user.created",
        entity_type="user",
        entity_id=str(user.id),
        details={"username": user.username, "role": user.role},
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(user)
    return user


def update_user(
    db: Session,
    *,
    user_id: int,
    payload: UserUpdateRequest,
    actor: User,
    ip_address: str | None = None,
) -> User:
    """Update user role, active flag, full_name, or password reset requirement."""
    user = db.get(User, user_id)
    if user is None:
        raise NotFoundError(f"User {user_id} not found.")

    if user.id == actor.id and payload.is_active is False:
        raise ValidationDomainError("You cannot deactivate your own account.")

    will_be_non_admin_or_inactive = (
        (payload.role is not None and payload.role != "admin")
        or (payload.is_active is False)
    )
    if user.role == "admin" and user.is_active and will_be_non_admin_or_inactive:
        other_active_admins = db.scalar(
            select(func.count(User.id)).where(
                User.role == "admin",
                User.is_active.is_(True),
                User.id != user.id,
            )
        )
        if not other_active_admins:
            raise ValidationDomainError("At least one active admin account must remain.")

    changes: dict[str, object] = {}
    if payload.full_name is not None and payload.full_name != user.full_name:
        changes["full_name"] = payload.full_name
        user.full_name = payload.full_name
    if payload.role is not None and payload.role != user.role:
        changes["role"] = payload.role
        user.role = payload.role
    if payload.is_active is not None and payload.is_active != user.is_active:
        changes["is_active"] = payload.is_active
        user.is_active = payload.is_active
    if (
        payload.must_reset_password is not None
        and payload.must_reset_password != user.must_reset_password
    ):
        changes["must_reset_password"] = payload.must_reset_password
        user.must_reset_password = payload.must_reset_password

    if changes:
        _record_audit(
            db,
            user_id=actor.id,
            action="user.updated",
            entity_type="user",
            entity_id=str(user.id),
            details=changes,
            ip_address=ip_address,
        )
        db.commit()
        db.refresh(user)
    return user
