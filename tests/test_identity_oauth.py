"""Unit tests for identity-only Slack/GitHub OAuth helpers."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from neura.server.identity_oauth import (
    _jwt_claims,
    allowed_email_domain,
    authorize_url,
    callback_url,
    frontend_confirm_url,
    identity_api_public_base,
    is_csrf_handoff_state,
    launch_url,
    oauth_error_message,
    popup_html,
    require_company_email,
)


def test_require_company_email_accepts_neura() -> None:
    assert (
        require_company_email("Abhirup.Ghosh@AbhirupGhosh.com") == "abhirup.ghosh@abhirupghosh.com"
    )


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
        callback_url("https://neura.abhirupghosh.com/", "slack")
        == "https://api.neura.abhirupghosh.com/api/identities/slack/callback"
    )
    page = popup_html(provider="github", ok=True, message="Connected github (octo)")
    assert "neura-identity" in page
    assert "window.opener" in page
    assert "octo" in page


def test_popup_html_does_not_break_script_on_error_payload() -> None:
    import json
    import re

    xss = "</script><script>alert(1)</script>"
    page = popup_html(provider="github", ok=False, message=xss)
    assert page.lower().count("</script>") == 1
    assert "<script>alert(1)" not in page
    match = re.search(r"const payload = (\{.*?\});", page, flags=re.DOTALL)
    assert match is not None
    parsed = json.loads(match.group(1))
    assert parsed["message"] == xss
    assert parsed["source"] == "neura-identity"
    assert "&lt;/script&gt;" in page


def test_oauth_error_message_never_echoes_query() -> None:
    assert oauth_error_message(None) == "Authorization was cancelled"
    assert oauth_error_message("access_denied") == "Authorization was cancelled"
    assert oauth_error_message("</script><script>alert(1)</script>") == "Authorization failed"
    assert oauth_error_message("server_error") == "Authorization failed"


def test_jwt_claims_round_trip() -> None:
    import base64
    import json

    payload = (
        base64.urlsafe_b64encode(
            json.dumps({"email": "a@abhirupghosh.com", "https://slack.com/user_id": "U1"}).encode()
        )
        .decode()
        .rstrip("=")
    )
    claims = _jwt_claims(f"x.{payload}.sig")
    assert claims["email"] == "a@abhirupghosh.com"
    assert allowed_email_domain() == "abhirupghosh.com"
    assert identity_api_public_base() == "https://api.neura.abhirupghosh.com"
    assert launch_url("github", "st").endswith("/api/identities/github/launch?state=st")
    assert frontend_confirm_url("tok").endswith("/settings#identity_pending=tok")
    assert is_csrf_handoff_state("abc")
    assert not is_csrf_handoff_state("pending:abc")
    assert not is_csrf_handoff_state("")


def _slack_id_token(**claims: object) -> str:
    import base64
    import json

    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"h.{payload}.sig"


@pytest.mark.asyncio
async def test_exchange_slack_requires_verified_company_email(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.config import Settings
    from neura.server import identity_oauth

    monkeypatch.setattr(
        identity_oauth,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="s",
            SLACK_OAUTH_CLIENT_ID="c",
            SLACK_OAUTH_CLIENT_SECRET="s",
        ),
    )

    class _Resp:
        def __init__(self, body: dict) -> None:
            self._body = body

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return self._body

    class _Client:
        def __init__(self, *args: object, **kwargs: object) -> None:
            del args, kwargs

        async def __aenter__(self) -> _Client:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def post(self, *args: object, **kwargs: object) -> _Resp:
            del args, kwargs
            return _Resp(
                {
                    "ok": True,
                    "id_token": _slack_id_token(
                        email="abhirup@abhirupghosh.com",
                        email_verified=False,
                        **{"https://slack.com/user_id": "U1"},
                    ),
                }
            )

    monkeypatch.setattr(identity_oauth.httpx, "AsyncClient", _Client)
    with pytest.raises(HTTPException) as exc:
        await identity_oauth.exchange_slack("code", "https://api.neura.abhirupghosh.com/cb")
    assert exc.value.status_code == 403
