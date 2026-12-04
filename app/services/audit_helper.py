"""Shared helper for recording AuditLog entries inside service transactions."""

from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app.models import AuditLog


def record_audit(
    db: Session,
    *,
    user_id: int | None,
    action: str,
    entity_type: str,
    entity_id: str | None = None,
    details: dict[str, object] | None = None,
    ip_address: str | None = None,
) -> None:
    """Append an AuditLog row to the current database session."""
    db.add(
        AuditLog(
            user_id=user_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=json.dumps(details, default=str) if details is not None else None,
            ip_address=ip_address,
        )
    )
