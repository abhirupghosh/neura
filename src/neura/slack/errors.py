"""Slack API error hierarchy."""

from __future__ import annotations

from neura.errors import NeuraError


class SlackAPIError(NeuraError):
    """Error from Slack API."""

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


class SlackAuthError(SlackAPIError):
    """Authentication failed for Slack API."""

    def __init__(self, message: str = "Slack authentication failed") -> None:
        super().__init__(message, status_code=401, code="auth_error")
