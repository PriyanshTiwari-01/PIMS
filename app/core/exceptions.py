"""Domain exceptions mapped cleanly to HTTP responses by API routers."""


class DomainError(Exception):
    """Base domain error with HTTP-compatible message."""


class AuthenticationError(DomainError):
    """Raised when credentials or session tokens are invalid."""


class InactiveUserError(DomainError):
    """Raised when an inactive user attempts to authenticate."""


class PermissionDeniedError(DomainError):
    """Raised when an authenticated user lacks required permissions."""


class RateLimitExceededError(DomainError):
    """Raised when an actor exceeds the allowed request rate."""

    def __init__(self, message: str, retry_after: int) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class NotFoundError(DomainError):
    """Raised when a requested resource does not exist."""


class ConflictError(DomainError):
    """Raised on uniqueness or state conflicts."""


class ValidationDomainError(DomainError):
    """Raised when domain invariants or business validation fail."""
