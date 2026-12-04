"""ISO 8601 date parsing and expiry classification helpers."""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Literal

ExpiryStatus = Literal["expired", "expiring_30", "expiring_60", "expiring_90", "ok"]

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_iso_date(value: str | date) -> date:
    """Strictly parse an ISO-8601 YYYY-MM-DD date string or return a date object."""
    if isinstance(value, date):
        return value
    cleaned = value.strip()
    if not _ISO_DATE_RE.match(cleaned):
        raise ValueError("Date must be in ISO format YYYY-MM-DD.")
    return date.fromisoformat(cleaned)


def classify_expiry(
    expiry_date: date,
    *,
    reference_date: date | None = None,
) -> tuple[ExpiryStatus, int]:
    """Return (expiry_status, days_until_expiry) relative to reference_date (default today)."""
    today = reference_date or date.today()
    days_remaining = (expiry_date - today).days
    if days_remaining < 0:
        return "expired", days_remaining
    if days_remaining <= 30:
        return "expiring_30", days_remaining
    if days_remaining <= 60:
        return "expiring_60", days_remaining
    if days_remaining <= 90:
        return "expiring_90", days_remaining
    return "ok", days_remaining


def expiry_window_bounds(
    status_filter: str,
    *,
    reference_date: date | None = None,
) -> tuple[date | None, date | None]:
    """Return inclusive (min_date, max_date) SQL filter bounds for an expiry_status bucket."""
    today = reference_date or date.today()
    if status_filter == "expired":
        return None, today - timedelta(days=1)
    if status_filter == "expiring_30":
        return today, today + timedelta(days=30)
    if status_filter == "expiring_60":
        return today + timedelta(days=31), today + timedelta(days=60)
    if status_filter == "expiring_90":
        return today + timedelta(days=61), today + timedelta(days=90)
    if status_filter == "expiring_soon":
        return today, today + timedelta(days=90)
    if status_filter == "ok":
        return today + timedelta(days=91), None
    raise ValueError(f"Unsupported expiry_status filter '{status_filter}'.")
