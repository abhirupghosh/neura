"""Devin API error hierarchy."""

from __future__ import annotations

from neura.errors import NeuraError


class DevinAPIError(NeuraError):
    """Error from Devin REST API."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 0,
        code: str = "",
        details: dict | None = None,
    ) -> None:
        super().__init__(message, code=code, details=details)
        self.status_code = status_code


class DevinRateLimitError(DevinAPIError):
    """Rate limit exceeded on Devin API."""

    def __init__(
        self,
        message: str = "Devin API rate limit exceeded",
        *,
        retry_after: float = 0,
    ) -> None:
        super().__init__(message, status_code=429, code="rate_limited")
        self.retry_after = retry_after


class DevinAuthError(DevinAPIError):
    """Authentication failed for Devin API."""

    def __init__(self, message: str = "Devin authentication failed") -> None:
        super().__init__(message, status_code=401, code="auth_error")
