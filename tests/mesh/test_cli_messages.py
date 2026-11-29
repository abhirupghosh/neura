"""``neura mesh send``, ``reply``, ``read``, and ``dnd`` against a mocked API."""

from __future__ import annotations

import io
import json
from uuid import UUID

import httpx
import pytest
import respx

from neura.cli import main

_ORIGIN = "https://api.neura.abhirupghosh.com"
_KEY = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
_SID = "11111111-1111-1111-1111-111111111111"
_MID = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
_TICKET = "abhirupghosh/neura#543"
_SENT = {
    "message_id": _MID,
    "deliveries": [{"session_id": _SID, "route": "hook", "status": "pending"}],
}
_ROW = {
    "messages": [
        {
            "created_at": "2026-11-28T09:41:00Z",
            "from_user_id": "Ada",
            "kind": "question",
            "body": "hello",
        }
    ]
}


@pytest.fixture
def token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEURA_API_TOKEN", "test-token")
    monkeypatch.setenv("NEURA_API_URL", _ORIGIN)
    for name in ("CLAUDE_CODE_SESSION_ID", "GROK_SESSION_ID", "GEMINI_SESSION_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("neura.mesh.cli.uuid4", lambda: UUID(_KEY))


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    with pytest.raises(SystemExit) as raised:
        main(argv)
    captured = capsys.readouterr()
    code = raised.value.code
    return (code if isinstance(code, int) else 1), captured.out, captured.err


def _posted(route: respx.Route) -> dict[str, object]:
    body = json.loads(route.calls.last.request.content)
    assert isinstance(body, dict)
    return body


def _mock_post(router: respx.MockRouter) -> respx.Route:
    return router.post("/api/agent-mesh/messages").mock(
        return_value=httpx.Response(201, json=_SENT)
    )


@pytest.mark.parametrize(
    ("flag", "field", "value"),
    [
        ("--to-session", "session_id", _SID),
        ("--to-ticket", "ticket_id", _TICKET),
        ("--to-user", "user", "ada@abhirupghosh.com"),
    ],
)
def test_send_targets(token: None, flag: str, field: str, value: str, capsys) -> None:
    with respx.mock(base_url=_ORIGIN) as router:
        route = _mock_post(router)
        code, out, err = _run(["mesh", "send", flag, value, "hello"], capsys)
    body = _posted(route)
    assert code == 0 and err == "" and body["to"] == {field: value}
    assert body["kind"] == "note" and body["wake"] is True and body["body"] == "hello"
    assert body["idempotency_key"] == _KEY and "from_session" not in body
    assert route.calls.last.request.headers["authorization"] == "Bearer test-token"
    assert out.splitlines() == [f"hook pending -> {_SID}", f"message {_MID}"]


def test_options_reply_read_dnd_and_error(token: None, monkeypatch, capsys) -> None:
    with respx.mock(base_url=_ORIGIN) as router:
        route = _mock_post(router)
        argv = ["mesh", "send", "--to-session", _SID, "--no-wake", "--from", "codex/ext-1"]
        code, out, err = _run([*argv, "--json", "hello"], capsys)
        body = _posted(route)
        assert code == 0 and err == "" and body["wake"] is False and json.loads(out) == _SENT
        assert body["from_session"] == {"tool": "codex", "external_session_id": "ext-1"}
        monkeypatch.setenv("GROK_SESSION_ID", "grok-1")
        monkeypatch.setenv("GEMINI_SESSION_ID", "gem-1")
        assert _run(["mesh", "send", "--to-user", "ada@abhirupghosh.com", "hi"], capsys)[0] == 0
        assert _posted(route)["from_session"] == {"tool": "grok", "external_session_id": "grok-1"}
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "claude-1")
        assert _run(["mesh", "send", "--to-user", "ada@abhirupghosh.com", "hi"], capsys)[0] == 0
        claude = {"tool": "claude", "external_session_id": "claude-1"}
        assert _posted(route)["from_session"] == claude
        monkeypatch.setattr("neura.mesh.cli.sys.stdin", io.StringIO("piped body"))
        assert _run(["mesh", "send", "--to-session", _SID, "-"], capsys)[0] == 0
        assert _posted(route)["body"] == "piped body"
        code, out, err = _run(["mesh", "reply", _MID, "back"], capsys)
        body = _posted(route)
        assert code == 0 and err == "" and body["kind"] == "reply" and body["reply_to"] == _MID
        assert body["body"] == "back" and "to" not in body and body["idempotency_key"] == _KEY
        assert out.splitlines()[-1] == f"message {_MID}"
        route.mock(return_value=httpx.Response(422, json={"detail": "no_recipient"}))
        code, out, err = _run(["mesh", "send", "--to-ticket", _TICKET, "nobody"], capsys)
        assert code == 1 and out == "" and err.strip() == "no_recipient"
    with respx.mock(base_url=_ORIGIN) as router:
        router.get(f"/api/agent-mesh/messages/{_MID}").mock(
            return_value=httpx.Response(200, json=_ROW)
        )
        code, out, err = _run(["mesh", "read", _MID], capsys)
        assert code == 0 and err == ""
        assert out.splitlines() == ["[2026-11-28T09:41:00Z] Ada (question): hello"]
        thread = router.get("/api/agent-mesh/messages").mock(
            return_value=httpx.Response(200, json=_ROW)
        )
        assert _run(["mesh", "read", "--thread", _MID], capsys)[0] == 0
        assert thread.calls.last.request.url.params["thread_id"] == _MID
        dnd = router.put("/api/agent-mesh/prefs/dnd")
        dnd.mock(return_value=httpx.Response(200, json={"dnd_until": "2026-11-29T12:00:00Z"}))
        code, out, err = _run(["mesh", "dnd", "on", "--minutes", "60"], capsys)
        assert code == 0 and err == "" and out.strip() == "dnd until 2026-11-29T12:00:00Z"
        assert json.loads(dnd.calls.last.request.content) == {"minutes": 60}
        dnd.mock(return_value=httpx.Response(200, json={"dnd_until": None}))
        code, out, err = _run(["mesh", "dnd", "off"], capsys)
        assert code == 0 and err == "" and out.strip() == "dnd off"
        assert json.loads(dnd.calls.last.request.content) == {"minutes": 0}
