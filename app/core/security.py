"""Password hashing, signed session tokens, and login rate limiting."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

_PASSWORD_HASHER = PasswordHasher()
_SESSION_SALT = "pims.session.v1"

OBVIOUS_DEFAULT_SECRETS: frozenset[str] = frozenset(
    {
        "",
        "secret",
        "secret_key",
        "secret-key",
        "changeme",
        "change-me",
        "change-me-in-production",
        "change-me-in-production-use-a-long-random-string",
        "replace-with-a-long-random-secret-key",
        "dev-secret",
        "development",
        "supersecret",
        "your-secret-key",
    }
)

OBVIOUS_DEFAULT_PASSWORDS: frozenset[str] = frozenset(
    {
        "",
        "admin",
        "admin123",
        "admin@123",
        "administrator",
        "password",
        "password123",
        "pass123",
        "123456",
        "12345678",
        "123456789",
        "changeme",
        "change-me",
        "changeme!admin2026",
        "changeme!pharm2026",
        "replace-with-strong-admin-password",
        "replace-with-strong-pharmacist-password",
        "root",
        "qwerty",
        "letmein",
        "default",
    }
)


def is_insecure_secret_key(secret_key: str | None) -> bool:
    """Return True if the session signing key is missing, too short, or a placeholder."""
    if not secret_key:
        return True
    stripped = secret_key.strip()
    lowered = stripped.lower()
    if len(stripped) < 16:
        return True
    if lowered in OBVIOUS_DEFAULT_SECRETS:
        return True
    return lowered.startswith(("change-me", "changeme", "replace-with-", "your-"))


def is_obvious_default_password(password: str | None) -> bool:
    """Return True if a password is blank or matches a known default/placeholder."""
    if not password:
        return True
    stripped = password.strip()
    lowered = stripped.lower()
    if not stripped or lowered in OBVIOUS_DEFAULT_PASSWORDS:
        return True
    return lowered.startswith(("change-me", "changeme", "replace-with-", "your-"))


def matches_obvious_default_password(password_hash: str) -> bool:
    """Return True if a stored password hash verifies against an obvious default password."""
    if not password_hash:
        return True
    for candidate in OBVIOUS_DEFAULT_PASSWORDS:
        if candidate and verify_password(password_hash, candidate):
            return True
    return False


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _PASSWORD_HASHER.hash(plain_password)


def verify_password(password_hash: str, plain_password: str) -> bool:
    """Verify a plaintext password against an Argon2 hash."""
    if not password_hash or not plain_password:
        return False
    try:
        return _PASSWORD_HASHER.verify(password_hash, plain_password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """Return True if the stored Argon2 hash parameters are outdated."""
    try:
        return _PASSWORD_HASHER.check_needs_rehash(password_hash)
    except InvalidHashError:
        return False


def _get_serializer(secret_key: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(secret_key=secret_key, salt=_SESSION_SALT)


def create_session_token(user_id: int, role: str, secret_key: str) -> str:
    """Create a signed, timestamped session token for a user."""
    serializer = _get_serializer(secret_key)
    return serializer.dumps({"uid": user_id, "role": role, "v": 1})


def verify_session_token(
    token: str,
    secret_key: str,
    max_age_seconds: int,
) -> dict[str, Any] | None:
    """Validate signature and expiration of a session token, returning payload or None."""
    if not token:
        return None
    serializer = _get_serializer(secret_key)
    try:
        payload = serializer.loads(token, max_age=max_age_seconds)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("uid"), int):
        return None
    return payload


def make_rate_limit_key(client_ip: str, username: str) -> str:
    """Build a normalized rate-limit key from client IP and username."""
    return f"{client_ip}:{username.strip().lower()}"


class LoginRateLimiter:
    """Thread-safe sliding-window rate limiter for login attempts."""

    def __init__(
        self,
        max_attempts: int = 5,
        window_seconds: int = 300,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._clock = clock or time.monotonic
        self._attempts: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, bucket: deque[float], now: float) -> None:
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def is_limited(self, key: str) -> tuple[bool, int]:
        """Return (is_limited, retry_after_seconds) for the given key."""
        if self.max_attempts <= 0:
            return False, 0
        now = self._clock()
        with self._lock:
            bucket = self._attempts.get(key)
            if not bucket:
                return False, 0
            self._prune(bucket, now)
            if not bucket:
                del self._attempts[key]
                return False, 0
            if len(bucket) >= self.max_attempts:
                retry_after = max(1, math.ceil(bucket[0] + self.window_seconds - now))
                return True, retry_after
            return False, 0

    def record_failure(self, key: str) -> tuple[bool, int]:
        """Record a failed login attempt and return updated limit status."""
        if self.max_attempts <= 0:
            return False, 0
        now = self._clock()
        with self._lock:
            bucket = self._attempts.setdefault(key, deque())
            self._prune(bucket, now)
            bucket.append(now)
            if len(bucket) >= self.max_attempts:
                retry_after = max(1, math.ceil(bucket[0] + self.window_seconds - now))
                return True, retry_after
            return False, 0

    def reset(self, key: str) -> None:
        """Clear recorded failures for a key after successful authentication."""
        with self._lock:
            self._attempts.pop(key, None)

    def clear_all(self) -> None:
        """Remove all tracked rate-limit buckets."""
        with self._lock:
            self._attempts.clear()
