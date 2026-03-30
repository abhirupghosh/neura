"""Tests for Linear error hierarchy."""

from __future__ import annotations

from neura.errors import NeuraError
from neura.linear.errors import LinearAPIError, LinearAuthError, LinearRateLimitError


class TestLinearErrors:
    def test_api_error_is_neura_error(self) -> None:
        err = LinearAPIError("test error", status_code=500)
        assert isinstance(err, NeuraError)
        assert err.status_code == 500
        assert str(err) == "test error"

    def test_rate_limit_error(self) -> None:
        err = LinearRateLimitError(retry_after=30)
        assert isinstance(err, LinearAPIError)
        assert err.status_code == 429
        assert err.retry_after == 30
        assert err.code == "rate_limited"

    def test_auth_error(self) -> None:
        err = LinearAuthError()
        assert isinstance(err, LinearAPIError)
        assert err.status_code == 401
        assert err.code == "auth_error"

    def test_auth_error_custom_message(self) -> None:
        err = LinearAuthError("Custom auth failure")
        assert str(err) == "Custom auth failure"

    def test_api_error_with_details(self) -> None:
        err = LinearAPIError("bad query", details={"errors": [{"message": "x"}]})
        assert err.details == {"errors": [{"message": "x"}]}
