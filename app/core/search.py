"""Search query helpers for safe SQL LIKE/ILIKE matching."""

from __future__ import annotations

LIKE_ESCAPE_CHAR = "\\"


def build_ilike_pattern(query: str) -> str:
    """Escape SQL LIKE wildcards (%, _, \\) and wrap with leading/trailing %."""
    escaped = (
        query.strip()
        .replace(LIKE_ESCAPE_CHAR, LIKE_ESCAPE_CHAR * 2)
        .replace("%", f"{LIKE_ESCAPE_CHAR}%")
        .replace("_", f"{LIKE_ESCAPE_CHAR}_")
    )
    return f"%{escaped}%"
