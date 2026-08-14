"""Unit tests for identity-only Slack/GitHub OAuth helpers."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from neura.server.identity_oauth import (
    _jwt_claims,
    allowed_email_domain,
    authorize_url,
    callback_url,
    popup_html,
    require_company_email,
)


def test_require_company_email_accepts_neura() -> None:
    assert require_company_email("Abhirup.Ghosh@Neura.ai") == "abhirup.ghosh@abhirupghosh.com"


def test_require_company_email_rejects_personal() -> None:
    with pytest.raises(HTTPException) as exc:
        require_company_email("me@gmail.com")
    assert exc.value.status_code == 403


def test_github_authorize_url_is_popup_native(monkeypatch: pytest.MonkeyPatch) -> None:
    from neura.config import Settings

    monkeypatch.setattr(
        "neura.server.identity_oauth.get_settings",
        lambda: Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="s",
            GITHUB_OAUTH_CLIENT_ID="Iv23liTEST",
        ),
    )
    url = authorize_url(
        provider="github",
        state="abc",
        redirect_uri="https://api.neura.abhirupghosh.com/api/identities/github/callback",
    )
    assert url.startswith("https://github.com/login/oauth/authorize?")
    assert "allow_signup=false" in url
    assert "read%3Auser" in url or "read:user" in url


def test_callback_url_and_popup_html() -> None:
    assert (
        callback_url("https://api.neura.abhirupghosh.com/", "slack")
        == "https://api.neura.abhirupghosh.com/api/identities/slack/callback"
    )
    page = popup_html(provider="github", ok=True, message="Connected github (octo)")
    assert "neura-identity" in page
    assert "window.opener" in page
    assert "octo" in page


def test_jwt_claims_round_trip() -> None:
    import base64
    import json

    payload = base64.urlsafe_b64encode(
        json.dumps({"email": "a@abhirupghosh.com", "https://slack.com/user_id": "U1"}).encode()
    ).decode().rstrip("=")
    claims = _jwt_claims(f"x.{payload}.sig")
    assert claims["email"] == "a@abhirupghosh.com"
    assert allowed_email_domain() == "abhirupghosh.com"
