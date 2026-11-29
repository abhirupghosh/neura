"""``neura mesh who`` against a mocked directory."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx

from neura.cli import main

_ORIGIN = "https://api.neura.abhirupghosh.com"
_SID = "11111111-1111-1111-1111-111111111111"
_SID_OTHER = "22222222-2222-2222-2222-222222222222"
_HOST = "33333333-3333-3333-3333-333333333333"


def _session(
    session_id: str,
    *,
    tool: str,
    state: str,
    reach: str,
    ticket_id: str | None,
) -> dict[str, object]:
    return {
        "session_id": session_id,
        "tool": tool,
        "external_session_id": f"ext-{tool}",
        "surface": "terminal",
        "state": state,
        "reach": reach,
        "name": None,
        "repo": "abhirupghosh/neura",
        "branch": "feat/418-billing-schema",
        "ticket_id": ticket_id,
        "started_at": "2026-11-28T09:12:03Z",
        "last_activity_at": "2026-11-28T09:40:11Z",
        "pending_messages": 0,
    }


def _host(
    name: str, email: str, hostname: str, sessions: list[dict[str, object]]
) -> dict[str, object]:
    return {
        "host_id": _HOST,
        "hostname": hostname,
        "kind": "daemon",
        "os": "linux",
        "owner": {"user_id": "user-a", "email": email, "name": name},
        "daemon_status": "online",
        "last_seen_at": "2026-11-28T09:40:11Z",
        "capabilities": ["hook-inbox"],
        "sessions": sessions,
    }


def _body() -> dict[str, object]:
    return {
        "hosts": [
            _host(
                "Ada Lovelace",
                "ada@abhirupghosh.com",
                "abhirup-devbox",
                [
                    _session(
                        _SID,
                        tool="claude",
                        state="idle",
                        reach="next_turn",
                        ticket_id="abhirupghosh/neura#418",
                    ),
                    _session(
                        _SID_OTHER,
                        tool="codex",
                        state="busy",
                        reach="wake",
                        ticket_id=None,
                    ),
                ],
            )
        ]
    }


def _invoke(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    with pytest.raises(SystemExit) as raised:
        main(argv)
    captured = capsys.readouterr()
    code = raised.value.code
    return (code if isinstance(code, int) else 1), captured.out, captured.err


@pytest.fixture
def token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEURA_API_TOKEN", "test-token")
    monkeypatch.setenv("NEURA_API_URL", _ORIGIN)


def test_who_prints_one_line_per_session(token: None, capsys: pytest.CaptureFixture[str]) -> None:
    with respx.mock(base_url=_ORIGIN) as router:
        route = router.get("/api/agent-mesh/sessions").mock(
            return_value=httpx.Response(200, json=_body())
        )
        code, out, err = _invoke(
            [
                "mesh",
                "who",
                "--ticket",
                "abhirupghosh/neura#418",
                "--repo",
                "abhirupghosh/neura",
                "--tool",
                "claude",
            ],
            capsys,
        )
    assert code == 0 and err == ""
    assert route.calls.last.request.url.params["ticket_id"] == "abhirupghosh/neura#418"
    assert route.calls.last.request.url.params["repo"] == "abhirupghosh/neura"
    assert route.calls.last.request.url.params["tool"] == "claude"
    assert "user" not in route.calls.last.request.url.params
    assert route.calls.last.request.headers["authorization"] == "Bearer test-token"
    assert out.splitlines() == [
        "Ada Lovelace  abhirup-devbox  claude  idle  next_turn  "
        f"abhirupghosh/neura#418  {_SID}",
        "Ada Lovelace  abhirup-devbox  codex  busy  wake  "
        f"abhirupghosh/neura#-  {_SID_OTHER}",
    ]


def test_who_json_prints_the_response_body(token: None, capsys: pytest.CaptureFixture[str]) -> None:
    body = _body()
    with respx.mock(base_url=_ORIGIN) as router:
        router.get("/api/agent-mesh/sessions").mock(return_value=httpx.Response(200, json=body))
        code, out, err = _invoke(["mesh", "who", "--json"], capsys)
    assert code == 0 and err == ""
    assert json.loads(out) == body
    assert "  idle  " not in out


def test_who_user_filters_on_owner_email(token: None, capsys: pytest.CaptureFixture[str]) -> None:
    body = _body()
    hosts = body["hosts"]
    assert isinstance(hosts, list)
    hosts.append(
        _host(
            "Grace Hopper",
            "grace@abhirupghosh.com",
            "grace-box",
            [
                _session(
                    "44444444-4444-4444-4444-444444444444",
                    tool="grok",
                    state="idle",
                    reach="next_turn",
                    ticket_id="abhirupghosh/neura#419",
                )
            ],
        )
    )
    with respx.mock(base_url=_ORIGIN) as router:
        route = router.get("/api/agent-mesh/sessions").mock(
            return_value=httpx.Response(200, json=body)
        )
        code, out, err = _invoke(["mesh", "who", "--user", "Grace@Neura.ai"], capsys)
    assert code == 0 and err == ""
    assert "user_id" not in route.calls.last.request.url.params
    assert out.splitlines() == [
        "Grace Hopper  grace-box  grok  idle  next_turn  "
        "abhirupghosh/neura#419  44444444-4444-4444-4444-444444444444"
    ]


def test_who_404_says_mesh_is_disabled(token: None, capsys: pytest.CaptureFixture[str]) -> None:
    with respx.mock(base_url=_ORIGIN) as router:
        router.get("/api/agent-mesh/sessions").mock(return_value=httpx.Response(404))
        code, out, err = _invoke(["mesh", "who"], capsys)
    assert code == 2
    assert out == ""
    assert err.strip() == "Agent Mesh is not enabled on this server."


def test_who_missing_token_prints_the_token_help(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("NEURA_API_TOKEN", raising=False)
    monkeypatch.setattr(
        "neura.sessions.client.TOKEN_FILE", Path("/tmp/neura-mesh-who-missing-token")
    )
    code, out, err = _invoke(["mesh", "who"], capsys)
    assert code == 2 and out == ""
    assert err.startswith("No personal Neura API token found.")
    assert "~/.config/neura/api-token" in err
