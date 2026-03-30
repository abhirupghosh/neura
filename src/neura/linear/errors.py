"""Linear API error hierarchy."""

from __future__ import annotations

from neura.errors import NeuraError


class LinearAPIError(NeuraError):
    """Error from Linear GraphQL API."""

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


class LinearRateLimitError(LinearAPIError):
    """Rate limit exceeded on Linear API."""

    def __init__(
        self,
        message: str = "Linear API rate limit exceeded",
        *,
        retry_after: float = 0,
    ) -> None:
        super().__init__(message, status_code=429, code="rate_limited")
        self.retry_after = retry_after


class LinearAuthError(LinearAPIError):
    """Authentication failed for Linear API."""

    def __init__(self, message: str = "Linear authentication failed") -> None:
        super().__init__(message, status_code=401, code="auth_error")
