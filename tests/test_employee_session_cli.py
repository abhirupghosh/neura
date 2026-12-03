"""Disposable transport/CLI contract fixtures; NOT real provider compatibility evidence."""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import logging
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import anyio
import httpx
import pytest

from neura.sessions import cli, client, workbench_client
from neura.sessions.capture import capture_fingerprint
from neura.sessions.models import (
    CODEX_RECIPIENT_POLICY,
    GitBinding,
    LaunchPlan,
    NativeArtifact,
    SessionRecord,
    SessionSnapshot,
)
from neura.sessions.publication import NativePublisher
from neura.sessions.security import SnapshotError, validate_snapshot

SID = "11111111-1111-4111-8111-111111111111"
RID = "22222222-2222-4222-8222-222222222222"
OWNER = "NativeOwner_AbC0123456789xyz"
HOSTED_ID = "a" * 32
FIXTURE_TOKEN = "fixture-personal-token"


def publisher_for_snapshot(api, snapshot, *, retry_sleep=None):
    offer = SimpleNamespace(snapshot=snapshot, fingerprint=capture_fingerprint(snapshot))

    class Scan:
        def __init__(self, capture_state):
            self.capture_state = capture_state
            self.current = None
            self.delivered = False

        def _next_offer(self):
            if self.current is not None:
                raise RuntimeError("offer is unresolved")
            if self.delivered or offer.fingerprint in self.capture_state._acknowledged:
                return None
            self.delivered = True
            self.current = offer
            return offer

        def _acknowledge(self, active):
            assert active is self.current
            self.capture_state._acknowledged.add(active.fingerprint)
            self.current = None

        def _abandon(self, active):
            assert active is self.current
            self.current = None

        def close(self):
            self.current = None

    class CaptureState:
        def __init__(self):
            self._acknowledged = set()
            self._rejected = {}

        def _scan(self, *, on_gap):
            return Scan(self)

    publisher = NativePublisher(api, retry_sleep=retry_sleep or (lambda _: None))
    publisher._capture = CaptureState()
    return publisher, publisher._capture


@pytest.mark.parametrize("owner", ["33333333-3333-4333-8333-333333333333", OWNER])
def test_transcript_url_resolves_owner_bound_native_metadata_only(snapshot, owner):
    record = record_for(snapshot).model_copy(update={"owner_user_id": owner})
    calls = []

    def serve(request):
        calls.append(request)
        if request.url.path == f"/api/telemetry/sessions/{SID}":
            return httpx.Response(
                200,
                json={"id": SID, "user_id": owner, "tool": "claude", "external_session_id": SID},
            )
        assert request.url.path == client.SESSION_PATH
        assert request.url.params["owner_user_id"] == owner
        assert request.url.params["provider"] == "claude"
        assert request.url.params["text"] == SID
        return httpx.Response(
            200, json={"sessions": [record.model_dump(mode="json")], "next_cursor": None}
        )

    with client.SessionClient(transport=httpx.MockTransport(serve)) as connection:
        assert connection.resolve_reference(
            f"https://neura.abhirupghosh.com/transcripts/{SID}"
        ) == [record]
    assert len(calls) == 2
    assert all(r.method == "GET" and r.url.host == "api.neura.abhirupghosh.com" for r in calls)


@pytest.mark.parametrize("owner", [None, 123, "", "a" * 37, "owner/id", "ñ", "owner\n"])
def test_invalid_transcript_owner_rejected_before_native_listing(owner):
    serve = Mock(
        return_value=httpx.Response(
            200, json={"id": SID, "user_id": owner, "tool": "claude", "external_session_id": SID}
        )
    )
    with (
        client.SessionClient(transport=httpx.MockTransport(serve)) as connection,
        pytest.raises(client.SessionClientError) as exc,
    ):
        connection.resolve_reference(f"https://neura.abhirupghosh.com/transcripts/{SID}")
    assert exc.value.code == "invalid_response"
    assert serve.call_count == 1


@pytest.mark.parametrize("owner", [123, "", "a" * 37, "owner/id", "ñ", "owner\n"])
def test_invalid_owner_filter_rejected_before_network(owner):
    serve = Mock()
    with (
        client.SessionClient(transport=httpx.MockTransport(serve)) as connection,
        pytest.raises(client.SessionClientError) as exc,
    ):
        connection.list_sessions(owner_user_id=owner)
    assert exc.value.code == "invalid_arguments"
    serve.assert_not_called()


@pytest.mark.parametrize(
    "reference",
    [
        f"https://evil.invalid/transcripts/{SID}",
        f"https://neura.abhirupghosh.com@evil.invalid/transcripts/{SID}",
        f"http://neura.abhirupghosh.com/transcripts/{SID}",
        f"https://neura.abhirupghosh.com/transcripts/{SID}?token=private",
        f"https://neura.abhirupghosh.com/transcripts/{SID}#branch",
        f"https://neura.abhirupghosh.com:8443/transcripts/{SID}",
        "https://neura.abhirupghosh.com/transcripts/not-a-uuid",
    ],
)
def test_untrusted_transcript_reference_is_rejected_before_network(reference):
    serve = Mock()
    with (
        client.SessionClient(transport=httpx.MockTransport(serve)) as connection,
        pytest.raises(client.SessionClientError),
    ):
        connection.resolve_reference(reference)
    serve.assert_not_called()


class _TTY(io.StringIO):
    """stdin that reports a terminal, so continue reaches its interactive confirmation."""

    def isatty(self) -> bool:
        return True


def test_transcript_without_native_state_never_falls_back_to_replay():
    def serve(request):
        if request.url.path.startswith("/api/telemetry/"):
            return httpx.Response(
                200,
                json={"id": SID, "user_id": OWNER, "tool": "claude", "external_session_id": SID},
            )
        return httpx.Response(200, json={"sessions": [], "next_cursor": None})

    with (
        client.SessionClient(transport=httpx.MockTransport(serve)) as connection,
        pytest.raises(client.SessionClientError, match="No native snapshot"),
    ):
        connection.resolve_reference(f"https://neura.abhirupghosh.com/transcripts/{SID}")


def test_transcript_discovery_visits_all_pages_and_preserves_choices(snapshot):
    record = record_for(snapshot)
    other = record.model_copy(update={"id": UUID(SID)})
    calls = []

    def serve(request):
        calls.append(request)
        if request.url.path.startswith("/api/telemetry/"):
            return httpx.Response(
                200,
                json={"id": SID, "user_id": OWNER, "tool": "claude", "external_session_id": SID},
            )
        if "cursor" not in request.url.params:
            return httpx.Response(
                200, json={"sessions": [record.model_dump(mode="json")], "next_cursor": "next"}
            )
        assert request.url.params["cursor"] == "next"
        return httpx.Response(
            200, json={"sessions": [other.model_dump(mode="json")], "next_cursor": None}
        )

    with client.SessionClient(transport=httpx.MockTransport(serve)) as connection:
        assert connection.resolve_reference(
            f"https://neura.abhirupghosh.com/transcripts/{SID}"
        ) == [
            record,
            other,
        ]
    assert len(calls) == 3


@pytest.mark.parametrize(
    "field,value",
    [
        ("owner", SID),
        ("provider", "codex"),
        ("external_session_id", SID + "-suffix"),
    ],
)
def test_transcript_resolution_ignores_nonmatching_snapshot_metadata(snapshot, field, value):
    record = record_for(snapshot)
    if field == "owner":
        record = record.model_copy(update={"owner_user_id": value})
    else:
        record = record.model_copy(
            update={"metadata": record.metadata.model_copy(update={field: value})}
        )

    def serve(request):
        if request.url.path.startswith("/api/telemetry/"):
            return httpx.Response(
                200,
                json={"id": SID, "user_id": OWNER, "tool": "claude", "external_session_id": SID},
            )
        return httpx.Response(
            200, json={"sessions": [record.model_dump(mode="json")], "next_cursor": None}
        )

    with (
        client.SessionClient(transport=httpx.MockTransport(serve)) as connection,
        pytest.raises(client.SessionClientError, match="No native snapshot"),
    ):
        connection.resolve_reference(f"https://neura.abhirupghosh.com/transcripts/{SID}")


@pytest.mark.parametrize("cycling", [True, False])
def test_transcript_pagination_failures_do_not_return_partial_choices(cycling):
    native_requests = 0

    def serve(request):
        nonlocal native_requests
        if request.url.path.startswith("/api/telemetry/"):
            return httpx.Response(
                200,
                json={"id": SID, "user_id": OWNER, "tool": "claude", "external_session_id": SID},
            )
        native_requests += 1
        return httpx.Response(
            200,
            json={"sessions": [], "next_cursor": "cycle" if cycling else f"page-{native_requests}"},
        )

    with (
        client.SessionClient(transport=httpx.MockTransport(serve)) as connection,
        pytest.raises(client.SessionClientError) as caught,
    ):
        connection.resolve_reference(f"https://neura.abhirupghosh.com/transcripts/{SID}")
    assert caught.value.code == ("invalid_response" if cycling else "resolution_incomplete")
    assert native_requests == (2 if cycling else 100)


def test_cli_ambiguous_transcript_never_pulls_or_prepares(snapshot, monkeypatch, capsys):
    connection = Mock()
    record = record_for(snapshot)
    connection.resolve_reference.return_value = [
        record,
        record.model_copy(update={"id": UUID(SID)}),
    ]
    connection.__enter__ = Mock(return_value=connection)
    connection.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(cli, "SessionClient", Mock(return_value=connection))
    monkeypatch.setattr(sys, "stdin", _TTY())
    args = parser().parse_args(
        [
            "sessions",
            "continue",
            f"https://neura.abhirupghosh.com/transcripts/{SID}",
            "--repo",
            "/fixture",
            "--workspace",
            "/fixture-new",
            "--native-root",
            "/fixture-native",
        ]
    )
    assert cli.run_sessions_command(args) == 1
    assert "Multiple native snapshots match" in capsys.readouterr().err
    connection.pull_snapshot.assert_not_called()
    connection.prepare_continuation.assert_not_called()


def test_cli_names_the_native_root_parent_to_fix(snapshot, monkeypatch, capsys):
    connection = Mock()
    connection.resolve_reference.side_effect = SnapshotError("unsafe_native_root_parent")
    connection.__enter__ = Mock(return_value=connection)
    connection.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(cli, "SessionClient", Mock(return_value=connection))
    monkeypatch.setattr(sys, "stdin", _TTY())
    args = parser().parse_args(
        [
            "sessions",
            "continue",
            f"https://neura.abhirupghosh.com/transcripts/{SID}",
            "--repo",
            "/fixture",
            "--workspace",
            "/fixture-new",
            "--native-root",
            "/fixture shared/native",
        ]
    )
    assert cli.run_sessions_command(args) == 1
    assert capsys.readouterr().err == (
        "error: The native root's parent directory must be owned by you and not "
        "group/world writable (chmod 700 '/fixture shared').\n"
    )


def test_cli_resolve_prints_only_metadata(snapshot, monkeypatch, capsys):
    record = record_for(snapshot)
    connection = Mock()
    connection.resolve_reference.return_value = [record]
    connection.__enter__ = Mock(return_value=connection)
    connection.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(cli, "SessionClient", Mock(return_value=connection))
    args = parser().parse_args(
        ["sessions", "resolve", f"https://neura.abhirupghosh.com/transcripts/{SID}"]
    )
    assert cli.run_sessions_command(args) == 0
    assert json.loads(capsys.readouterr().out) == {
        "sessions": [{**record.model_dump(mode="json"), "labels": []}]
    }
    connection.pull_snapshot.assert_not_called()
    connection.prepare_continuation.assert_not_called()


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser()
    commands = root.add_subparsers(dest="command", required=True)
    cli.register_sessions_parser(commands)
    workbench_client.register_workbench_parser(commands)
    workbench_client.register_mcp_parser(commands)
    return root


@pytest.fixture
def snapshot(tmp_path: Path) -> SessionSnapshot:
    native = tmp_path / "fixture.jsonl"
    native.write_text(
        json.dumps(
            {
                "type": "user",
                "sessionId": SID,
                "message": {"role": "user", "content": "Disposable transport fixture."},
            }
        )
        + "\n"
    )
    data = native.read_bytes()
    return SessionSnapshot(
        provider="claude",
        external_session_id=SID,
        provider_version="2.1.293",
        captured_at=datetime(2026, 10, 7, tzinfo=UTC),
        git=GitBinding(
            repo_url="https://github.com/example/fixture.git",
            commit_sha="b" * 40,
            branch="fixture",
            dirty=True,
            source_cwd=str(tmp_path),
        ),
        complete=True,
        gaps=("Uncommitted edits omitted.",),
        source_hostname="fixture-host",
        source_active=False,
        artifacts=(
            NativeArtifact(
                path=f"projects/-fixture/{SID}.jsonl",
                data_base64=base64.b64encode(data).decode(),
                sha256=hashlib.sha256(data).hexdigest(),
            ),
        ),
    )


def record_for(snapshot: SessionSnapshot) -> SessionRecord:
    # Deliberately NOT the foundation hash: server identity is owner-bound.
    return SessionRecord(
        id=UUID(RID),
        owner_user_id=OWNER,
        snapshot_id=client.owned_snapshot_id(OWNER, snapshot),
        metadata=snapshot.metadata(),
        created_at=datetime(2026, 10, 7, tzinfo=UTC),
    )


def response_for(record: SessionRecord, **fields: object) -> dict:
    return {
        "record": record.model_dump(mode="json"),
        "provenance": {
            "source_owner_user_id": str(record.owner_user_id),
            "source_record_id": str(record.id),
            "source_session_id": record.metadata.external_session_id,
            "snapshot_id": record.snapshot_id,
            "captured_at": record.metadata.captured_at.isoformat(),
            "stored_at": record.created_at.isoformat(),
            "source_hostname": record.metadata.source_hostname,
        },
        **fields,
    }


@pytest.fixture
def provider_module(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    module = ModuleType("neura.sessions.providers")
    module.validate_provider_snapshot = Mock(side_effect=validate_snapshot)
    module.import_native_snapshot = Mock(side_effect=AssertionError("restore not expected"))
    monkeypatch.setitem(sys.modules, module.__name__, module)
    return module


@pytest.fixture(autouse=True)
def own_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEURA_API_TOKEN", FIXTURE_TOKEN)


@pytest.mark.parametrize(
    "url",
    [
        "http://api.example.com",
        "https://user:password@api.example.com",
        "https://api.example.com?token=fixture",
        "https://api.example.com#fragment",
        "https://api.example.com/api",
        "https://api.example.com\\@other.example.com",
        "https://api.example.com\n",
        "https://api.example.com:99999",
        "https://api.%65xample.com",
        "file:///fixture",
    ],
)
def test_invalid_origins_never_disclose_url(url: str) -> None:
    with pytest.raises(client.SessionClientError) as caught:
        client.validate_api_url(url, allow_loopback_http=True)
    assert caught.value.code == "invalid_api_url"
    assert url not in str(caught.value)


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "[::1]"])
def test_http_requires_explicit_loopback_override(host: str) -> None:
    url = f"http://{host}:7892"
    with pytest.raises(client.SessionClientError):
        client.validate_api_url(url)
    assert client.validate_api_url(url, allow_loopback_http=True) == url


def test_missing_token_does_not_use_shared_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("NEURA_API_TOKEN")
    monkeypatch.setattr(client, "TOKEN_FILE", tmp_path / "absent")
    monkeypatch.setenv("API_AUTH_TOKEN", "shared-fixture")
    with pytest.raises(client.SessionClientError) as caught:
        client.SessionClient()
    # The message names every place it looked.
    assert "NEURA_API_TOKEN" in str(caught.value)
    assert "~/.config/neura/api-token" in str(caught.value)


def test_token_falls_back_to_owner_only_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("NEURA_API_TOKEN", raising=False)
    token_file = tmp_path / "api-token"
    token_file.write_text("file-fixture-token\n")
    token_file.chmod(0o600)
    monkeypatch.setattr(client, "TOKEN_FILE", token_file)
    assert client.personal_token() == "file-fixture-token"
    monkeypatch.setenv("NEURA_API_TOKEN", FIXTURE_TOKEN)
    assert client.personal_token() == FIXTURE_TOKEN  # the environment wins


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o644])
def test_token_file_refused_when_group_or_other_readable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: int
) -> None:
    monkeypatch.delenv("NEURA_API_TOKEN", raising=False)
    token_file = tmp_path / "api-token"
    token_file.write_text("file-fixture-token")
    token_file.chmod(mode)
    monkeypatch.setattr(client, "TOKEN_FILE", token_file)
    with pytest.raises(client.SessionClientError) as caught:
        client.personal_token()
    assert caught.value.code == "insecure_token_file"


def test_token_file_with_bad_contents_is_named(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("NEURA_API_TOKEN", raising=False)
    token_file = tmp_path / "api-token"
    token_file.write_text("two words")
    token_file.chmod(0o600)
    monkeypatch.setattr(client, "TOKEN_FILE", token_file)
    with pytest.raises(client.SessionClientError) as caught:
        client.personal_token()
    assert caught.value.code == "invalid_token_file"


def test_token_file_symlink_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("NEURA_API_TOKEN", raising=False)
    real = tmp_path / "real"
    real.write_text("file-fixture-token")
    real.chmod(0o600)
    (tmp_path / "link").symlink_to(real)
    monkeypatch.setattr(client, "TOKEN_FILE", tmp_path / "link")
    with pytest.raises(client.SessionClientError) as caught:
        client.personal_token()
    assert caught.value.code == "insecure_token_file"


def test_verified_tls_no_proxies_or_redirects(monkeypatch: pytest.MonkeyPatch) -> None:
    constructor = Mock()
    monkeypatch.setattr(client.httpx, "Client", constructor)
    with client.SessionClient():
        pass
    options = constructor.call_args.kwargs
    assert options["verify"] is True
    assert options["trust_env"] is False
    assert options["follow_redirects"] is False
    assert options["headers"]["Authorization"] == f"Bearer {FIXTURE_TOKEN}"
    assert options["headers"]["Accept-Encoding"] == "identity"


def test_list_preserves_pagination_and_metadata_only(snapshot: SessionSnapshot) -> None:
    requests = []
    record = record_for(snapshot)

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200, json={"sessions": [record.model_dump(mode="json")], "next_cursor": "next"}
        )

    with client.SessionClient(transport=httpx.MockTransport(respond)) as api:
        page = api.list_sessions(provider="claude", text="fixture", cursor="previous")
    assert page == {"sessions": [record], "next_cursor": "next"}
    assert requests[0].url.path == "/api/employee/sessions"
    assert requests[0].url.params["cursor"] == "previous"
    assert requests[0].headers["Authorization"] == f"Bearer {FIXTURE_TOKEN}"
    assert "artifacts" not in record.model_dump_json()


@pytest.mark.parametrize("status", [301, 302, 307, 401, 403, 404, 422, 503])
def test_remote_errors_and_redirects_do_not_log_body(
    status: int, caplog: pytest.LogCaptureFixture
) -> None:
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            status, text="secret-native-fixture", headers={"Location": "https://other.example.com"}
        )

    with (
        client.SessionClient(transport=httpx.MockTransport(respond)) as api,
        pytest.raises(client.SessionClientError) as caught,
    ):
        api.list_sessions()
    assert len(requests) == 1
    assert "secret-native-fixture" not in str(caught.value) + caplog.text
    assert FIXTURE_TOKEN not in str(caught.value) + caplog.text


@pytest.mark.parametrize("payload", [b'{"sessions":[],"sessions":[]}', b'{"x":NaN}', b"not-json"])
def test_invalid_json_is_rejected_without_payload(payload: bytes) -> None:
    with (
        client.SessionClient(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, content=payload))
        ) as api,
        pytest.raises(client.SessionClientError) as caught,
    ):
        api.list_sessions()
    assert caught.value.code == "invalid_response"
    assert payload.decode() not in str(caught.value)


class OversizeStream(httpx.SyncByteStream):
    def __iter__(self):
        yield b"x" * (64 * 1024)
        yield b"x" * (64 * 1024)


def test_stream_bound_without_content_length(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client, "MAX_RESPONSE_BYTES", 70 * 1024)
    with (
        client.SessionClient(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=OversizeStream()))
        ) as api,
        pytest.raises(client.SessionClientError) as caught,
    ):
        api.list_sessions()
    assert caught.value.code == "response_too_large"


def test_declared_response_bound() -> None:
    headers = {"Content-Length": str(client.MAX_RESPONSE_BYTES + 1)}
    with (
        client.SessionClient(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, headers=headers))
        ) as api,
        pytest.raises(client.SessionClientError) as caught,
    ):
        api.list_sessions()
    assert caught.value.code == "response_too_large"


def test_canonical_upload_pull_and_prepare(
    snapshot: SessionSnapshot, provider_module: ModuleType
) -> None:
    record = record_for(snapshot)
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/snapshots"):
            assert json.loads(request.content) == snapshot.model_dump(mode="json")
            body = record.model_dump(mode="json")
        elif request.url.path.endswith("/pull"):
            assert request.content == b""
            body = response_for(record, transport=1, snapshot=snapshot.model_dump(mode="json"))
        elif request.url.path.endswith("/prepare"):
            body = response_for(
                record,
                mode="fork",
                launch_plan=None,
                requires_local_confirmation=True,
                requires_recipient_authorization=False,
            )
        else:
            body = record.model_dump(mode="json")
        return httpx.Response(200, json=body)

    with client.SessionClient(transport=httpx.MockTransport(respond)) as api:
        assert api.upload_snapshot(snapshot) == record
        assert api.show_session(RID) == record
        assert api.pull_snapshot(record) == snapshot
        api.prepare_continuation(record)
    assert [(r.method, r.url.path) for r in requests] == [
        ("POST", "/api/employee/sessions/snapshots"),
        ("GET", f"/api/employee/sessions/{RID}"),
        ("POST", f"/api/employee/sessions/v2/{RID}/pull"),
        ("POST", f"/api/employee/sessions/{RID}/prepare"),
    ]
    assert provider_module.validate_provider_snapshot.call_count == 2


def test_corrupt_pull_rejected_before_local_import(
    snapshot: SessionSnapshot, provider_module: ModuleType
) -> None:
    record = record_for(snapshot)
    payload = response_for(record, transport=1, snapshot=snapshot.model_dump(mode="json"))
    payload["snapshot"]["artifacts"][0]["sha256"] = "f" * 64
    with (
        client.SessionClient(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload))
        ) as api,
        pytest.raises(SnapshotError, match="integrity"),
    ):
        api.pull_snapshot(record)


def test_pull_owner_provenance_mismatch(snapshot: SessionSnapshot) -> None:
    record = record_for(snapshot)
    payload = response_for(record, snapshot=snapshot.model_dump(mode="json"))
    payload["provenance"]["source_owner_user_id"] = RID
    with (
        client.SessionClient(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload))
        ) as api,
        pytest.raises(SnapshotError, match="integrity"),
    ):
        api.pull_snapshot(record)


@pytest.mark.parametrize(
    "command", ["list", "show", "pull", "continue", "publish", "backfill", "sync"]
)
def test_sessions_parser_contract(command: str) -> None:
    argv = ["sessions", command]
    if command in {"show", "pull", "continue"}:
        argv.append(RID)
    args = parser().parse_args(argv)
    assert args.sessions_command == command
    assert callable(cli.run_sessions_command)
    assert callable(workbench_client.run_workbench_command)


def test_continue_confirms_after_workspace_labels_and_before_launch(
    snapshot: SessionSnapshot, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """continue prepares exactly as pull does, so the GIT FILTERS label is on screen before
    the confirmation; nothing launches without it."""
    api = Mock()
    api.__enter__ = Mock(return_value=api)
    api.__exit__ = Mock(return_value=None)
    api.show_session.return_value = record_for(snapshot)
    api.pull_snapshot.return_value = snapshot
    monkeypatch.setattr(cli, "SessionClient", Mock(return_value=api))
    monkeypatch.setattr(sys, "stdin", _TTY())
    plan = SimpleNamespace(mode="fork", cwd="/fixture/new", env={}, argv=())
    prepare = Mock(return_value=plan)
    launch = Mock()
    monkeypatch.setattr(cli, "_prepare_local", prepare)
    monkeypatch.setattr(cli, "_launch", launch)
    monkeypatch.setattr(cli, "filtered_path_count", Mock(return_value=2))
    monkeypatch.setattr(cli, "raw_checkout_path_count", Mock(return_value=0))
    shown_before_confirmation: list[str] = []
    real_confirm = cli._confirm

    def confirm(args: argparse.Namespace, snapshot: object = None) -> None:
        prepare.assert_called_once()
        shown_before_confirmation.append(capsys.readouterr().err)
        real_confirm(args, snapshot)

    monkeypatch.setattr(cli, "_confirm", confirm)
    argv = ["sessions", "continue", RID, "--repo", "/fixture/repo", "--workspace", "/fixture/new"]
    assert cli.run_sessions_command(parser().parse_args(argv)) == 1
    launch.assert_not_called()
    (err,) = shown_before_confirmation
    assert "GIT FILTERS: 2 files use git filters" in err
    assert "untrusted" in err and "default-home login does not apply" in err
    assert "confirmation" in capsys.readouterr().err
    assert "Disposable transport fixture" not in err


def test_pull_does_not_launch(snapshot: SessionSnapshot, monkeypatch: pytest.MonkeyPatch) -> None:
    api = Mock()
    api.__enter__ = Mock(return_value=api)
    api.__exit__ = Mock(return_value=None)
    api.show_session.return_value = record_for(snapshot)
    api.pull_snapshot.return_value = snapshot
    monkeypatch.setattr(cli, "SessionClient", Mock(return_value=api))
    monkeypatch.setattr(
        cli,
        "_prepare_local",
        Mock(
            return_value=SimpleNamespace(
                mode="fork",
                cwd="/fixture",
                env={},
                argv=(),
            )
        ),
    )
    launch = Mock()
    monkeypatch.setattr(cli, "_launch", launch)
    monkeypatch.setattr(cli, "filtered_path_count", Mock(return_value=0))
    monkeypatch.setattr(cli, "raw_checkout_path_count", Mock(return_value=0))
    argv = ["sessions", "pull", RID, "--repo", "/fixture/repo", "--workspace", "/fixture/new"]
    assert cli.run_sessions_command(parser().parse_args(argv)) == 0
    launch.assert_not_called()


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (0, None),
        (1, "GIT FILTERS: 1 file uses git filters (e.g. Git LFS) and were checked out"),
        (7, "GIT FILTERS: 7 files use git filters (e.g. Git LFS) and were checked out"),
        (SnapshotError("git_failed"), "GIT FILTERS: could not check whether files use"),
    ],
)
def test_pull_labels_files_checked_out_without_their_git_filters(
    snapshot: SessionSnapshot,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
    count: object,
    expected: str | None,
) -> None:
    api = Mock()
    api.__enter__ = Mock(return_value=api)
    api.__exit__ = Mock(return_value=None)
    api.show_session.return_value = record_for(snapshot)
    api.pull_snapshot.return_value = snapshot
    monkeypatch.setattr(cli, "SessionClient", Mock(return_value=api))
    plan = SimpleNamespace(mode="fork", cwd="/fixture/new", env={}, argv=())
    monkeypatch.setattr(cli, "_prepare_local", Mock(return_value=plan))
    counter = Mock(side_effect=[count])
    monkeypatch.setattr(cli, "filtered_path_count", counter)
    monkeypatch.setattr(cli, "raw_checkout_path_count", Mock(return_value=0))
    argv = ["sessions", "pull", RID, "--repo", "/fixture/repo", "--workspace", "/fixture/new"]
    assert cli.run_sessions_command(parser().parse_args(argv)) == 0
    counter.assert_called_once_with(Path("/fixture/new"))
    output = capsys.readouterr()
    labels = json.loads(output.out)["labels"]
    filter_labels = [label for label in labels if label.startswith("GIT FILTERS")]
    if expected is None:
        assert filter_labels == [] and "GIT FILTERS" not in output.err
    else:
        (label,) = filter_labels
        assert label.startswith(expected) and label in output.err
        if isinstance(count, int):
            assert label.endswith(
                "run `git lfs checkout` (or your filter) in the workspace if you trust it. "
                "Git LFS then also reads the commit's .lfsconfig (e.g. its lfs.url). "
                "Your filter's clean step may still run on these files the first time a git "
                "command such as `git status`, `diff` or `add` reads them in the workspace, "
                "as it would if you checked out this commit yourself."
            )


def test_noninteractive_continue_without_yes_refuses_before_any_work(
    snapshot: SessionSnapshot, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """A continue that can never be confirmed refuses before pulling, auditing a prepare
    or writing anything locally."""
    api = Mock()
    monkeypatch.setattr(cli, "SessionClient", Mock(return_value=api))
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    prepare = Mock()
    monkeypatch.setattr(cli, "_prepare_local", prepare)
    api.__enter__ = Mock(return_value=api)
    api.__exit__ = Mock(return_value=False)
    args = parser().parse_args(
        [
            "sessions",
            "continue",
            "00000000-0000-0000-0000-000000000001",
            "--repo",
            "/fixture/repo",
            "--workspace",
            "/fixture/ws",
            "--native-root",
            "/fixture/home",
        ]
    )
    assert cli.run_sessions_command(args) == 1
    assert "confirmation is required" in capsys.readouterr().err
    api.show_session.assert_not_called()
    api.pull_snapshot.assert_not_called()
    api.prepare_continuation.assert_not_called()
    prepare.assert_not_called()


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (0, None),
        (1, "GIT ATTRIBUTES: 1 file has line-ending"),
        (4, "GIT ATTRIBUTES: 4 files have line-ending, encoding or ident attributes"),
        (SnapshotError("git_failed"), None),
    ],
)
def test_workspace_labels_name_attributes_the_raw_checkout_skipped(
    snapshot: SessionSnapshot,
    monkeypatch: pytest.MonkeyPatch,
    count: object,
    expected: str | None,
) -> None:
    monkeypatch.setattr(cli, "filtered_path_count", Mock(return_value=0))
    counter = Mock(side_effect=[count])
    monkeypatch.setattr(cli, "raw_checkout_path_count", counter)
    labels = cli._workspace_labels(snapshot, SimpleNamespace(mode="fork", cwd="/fixture/new"))
    counter.assert_called_once_with(Path("/fixture/new"))
    if expected is None:
        assert labels == []
    else:
        (label,) = labels
        assert label.startswith(expected)
        assert "`git read-tree --empty && git reset --hard`" in label


def test_no_repository_and_hosted_sessions_never_count_filtered_files(
    snapshot: SessionSnapshot, monkeypatch: pytest.MonkeyPatch
) -> None:
    counter = Mock(return_value=3)
    monkeypatch.setattr(cli, "filtered_path_count", counter)
    hosted = SimpleNamespace(mode="same_hosted", cwd="", env={}, argv=())
    assert cli._workspace_labels(snapshot, hosted) == []
    no_git = snapshot.model_copy(update={"git": None})
    assert cli._workspace_labels(no_git, SimpleNamespace(mode="fork", cwd="/fixture")) == []
    counter.assert_not_called()


@pytest.mark.parametrize(
    "provider,argv,env_name",
    [
        ("claude", ("claude", "--resume", SID, "--fork-session"), "CLAUDE_CONFIG_DIR"),
        ("codex", ("<native>/bin/codex", "fork", *CODEX_RECIPIENT_POLICY, SID), "CODEX_HOME"),
        ("grok", ("grok", "--resume", SID, "--fork-session"), "GROK_HOME"),
    ],
)
def test_only_contract_native_fork_argv_launches_with_local_environment(
    snapshot: SessionSnapshot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    argv: tuple[str, ...],
    env_name: str,
) -> None:
    snapshot = snapshot.model_copy(update={"provider": provider})
    argv = tuple(part.replace("<native>", str(tmp_path / "native")) for part in argv)
    plan = LaunchPlan(
        argv=argv,
        cwd=str(tmp_path),
        env={env_name: str(tmp_path / "native")},
        mode="fork",
        warnings=("Untrusted history.",),
        source_session_id=SID,
    )
    launch = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(cli.subprocess, "run", launch)
    check_version = Mock()
    monkeypatch.setattr(cli, "_check_provider_version", check_version)
    monkeypatch.setenv("OPENAI_API_KEY", "disposable-env-value")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    assert cli._launch(snapshot, plan, confirmed=True) == 0
    assert launch.call_args.args == (argv,)
    env = launch.call_args.kwargs["env"]
    assert env[env_name] == str(tmp_path / "native")
    assert not ({"NEURA_API_TOKEN", "OPENAI_API_KEY", "GIT_CONFIG_COUNT"} & env.keys())
    assert launch.call_args.kwargs["shell"] is False
    # The recipient check also enforces the source's recorded major.minor.
    # Codex is version-checked through its launcher, the executable the plan runs.
    check_version.assert_called_once_with(
        provider, env, snapshot.provider_version, executable=argv[0]
    )


def test_exact_git_binding_and_new_native_home(
    snapshot: SessionSnapshot,
    provider_module: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "new-worktree"
    root = tmp_path / "new-native"
    args = argparse.Namespace(repo=tmp_path, workspace=workspace, native_root=root)
    worktree = Mock(return_value=workspace)
    monkeypatch.setattr(cli, "prepare_worktree", worktree)
    provider_module.import_native_snapshot = Mock(
        return_value=LaunchPlan(
            argv=("claude", "--resume", SID, "--fork-session"),
            cwd=str(workspace),
            env={"CLAUDE_CONFIG_DIR": str(root)},
            mode="fork",
            warnings=("Untrusted history.",),
            source_session_id=SID,
        )
    )
    assert cli._prepare_local(snapshot, args).mode == "fork"
    worktree.assert_called_once_with(tmp_path, workspace, snapshot.git)
    provider_module.import_native_snapshot.assert_called_once_with(
        snapshot, provider_home=root, workspace=workspace
    )


def test_codex_plan_must_run_through_the_new_homes_launcher(
    snapshot: SessionSnapshot,
    provider_module: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = snapshot.model_copy(update={"provider": "codex"})
    monkeypatch.setattr(cli, "validate_native_snapshot", lambda value: value)
    workspace = tmp_path / "new-worktree"
    root = tmp_path / "new-native"
    args = argparse.Namespace(repo=tmp_path, workspace=workspace, native_root=root)
    monkeypatch.setattr(cli, "prepare_worktree", Mock(return_value=workspace))

    def plan(home: Path) -> LaunchPlan:
        return LaunchPlan(
            argv=(f"{home}/bin/codex", "fork", *CODEX_RECIPIENT_POLICY, SID),
            cwd=str(workspace),
            env={"CODEX_HOME": str(home)},
            mode="fork",
            warnings=("Untrusted history.",),
            source_session_id=SID,
        )

    provider_module.import_native_snapshot = Mock(return_value=plan(root))
    assert cli._prepare_local(snapshot, args).argv[0] == f"{root}/bin/codex"
    provider_module.import_native_snapshot = Mock(return_value=plan(tmp_path / "elsewhere"))
    with pytest.raises(SnapshotError):
        cli._prepare_local(snapshot, args)


def test_existing_and_symlink_native_destinations_rejected(tmp_path: Path) -> None:
    with pytest.raises(SnapshotError):
        cli._native_destination(tmp_path)
    link = tmp_path / "link"
    link.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(SnapshotError):
        cli._native_destination(link / "new-home")


def test_devin_uses_confirmed_provider_helper_and_empty_hosted_plan(
    snapshot: SessionSnapshot,
    provider_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    snapshot = snapshot.model_copy(
        update={"provider": "devin", "external_session_id": HOSTED_ID, "git": None, "artifacts": ()}
    )
    plan = LaunchPlan(
        argv=(),
        cwd="",
        env={},
        mode="same_hosted",
        warnings=("SAME-HOSTED-SESSION",),
        source_session_id=HOSTED_ID,
    )
    provider_module.devin_continuation_argv = Mock(
        return_value=("devin", "--cloud", "-r", HOSTED_ID)
    )
    launch = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(cli.subprocess, "run", launch)
    cli._warn(snapshot)
    assert "SAME-HOSTED-SESSION" in capsys.readouterr().err
    with pytest.raises(client.SessionClientError, match="confirmation"):
        cli._launch(snapshot, plan)
    launch.assert_not_called()
    assert cli._launch(snapshot, plan, confirmed=True) == 0
    provider_module.devin_continuation_argv.assert_called_once_with(HOSTED_ID, confirmed=True)
    assert launch.call_args.kwargs["cwd"] is None


def test_failed_upload_fingerprint_is_not_suppressed(
    snapshot: SessionSnapshot, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = Mock()
    api.upload_snapshot.side_effect = client.SessionClientError("request_failed")
    publisher, state = publisher_for_snapshot(api, snapshot)
    assert publisher.poll()["failed"] == 1
    assert state._acknowledged == set()
    api.upload_snapshot.side_effect = None
    assert publisher.poll()["uploaded"] == 1
    assert state._acknowledged == {capture_fingerprint(snapshot)}
    assert publisher.poll() == {"uploaded": 0, "skipped": 0, "failed": 0}


def test_retry_is_bounded(snapshot: SessionSnapshot, monkeypatch: pytest.MonkeyPatch) -> None:
    api = Mock()
    api.upload_snapshot.side_effect = client.SessionClientError("retryable_request")
    delay = Mock()
    publisher, state = publisher_for_snapshot(api, snapshot, retry_sleep=delay)
    assert publisher.poll()["failed"] == 1
    assert api.upload_snapshot.call_count == 3
    assert [call.args for call in delay.call_args_list] == [(1,), (2,)]
    assert state._acknowledged == set()


def test_sync_watch_emits_one_counter_object_per_poll(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    counters = {"uploaded": 1, "skipped": 2, "failed": 0}

    class FakePublisher:
        def __init__(self, api, *, reuse_signatures, ledger, check_existing):
            self.reuse_signatures = reuse_signatures
            assert ledger is None and check_existing is True

        def poll(self, *, on_notice, raise_upgrade_required):
            assert raise_upgrade_required is False
            return counters

    monkeypatch.setattr(cli, "NativePublisher", FakePublisher)
    monkeypatch.setattr(cli.time, "sleep", Mock(side_effect=KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        cli._sync(Mock(), parser().parse_args(["sessions", "sync", "--watch"]))
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1 and json.loads(lines[0]) == counters
    assert all(type(value) is int and value >= 0 for value in json.loads(lines[0]).values())


@pytest.mark.parametrize("value", ["[]", "null", "invalid", '"text"'])
def test_workbench_arguments_must_be_json_object(value: str) -> None:
    with pytest.raises(client.SessionClientError):
        workbench_client.parse_tool_arguments(value)


@pytest.fixture
def large_native_arguments(snapshot: SessionSnapshot) -> dict:
    from neura.sessions.providers import validate_provider_snapshot

    rows = [
        {
            "type": role,
            "uuid": str(UUID(int=index + 1)),
            "parentUuid": None if index == 0 else str(UUID(int=index)),
            "sessionId": SID,
            "cwd": snapshot.git.source_cwd,
            "version": "2.1.293",
            "timestamp": "2026-10-07T19:00:00Z",
            "message": {
                "role": role,
                "content": (
                    "Synthetic history. " * 4000
                    if role == "user"
                    else [{"type": "text", "text": "Synthetic response."}]
                ),
            },
        }
        for index, role in enumerate(("user", "assistant"))
    ]
    data = ("\n".join(json.dumps(row) for row in rows) + "\n").encode()
    native = snapshot.model_copy(
        update={
            "artifacts": (
                NativeArtifact(
                    path=snapshot.artifacts[0].path,
                    data_base64=base64.b64encode(data).decode(),
                    sha256=hashlib.sha256(data).hexdigest(),
                ),
            )
        }
    )
    arguments = {"snapshot": validate_provider_snapshot(native).model_dump(mode="json")}
    assert 64 * 1024 < len(json.dumps(arguments).encode()) < 6 * 1024 * 1024
    return arguments


@pytest.mark.parametrize("name", [None, "publish_native_snapshot"])
@pytest.mark.parametrize("extra", [0, 1])
def test_workbench_argument_wire_boundary(name: str | None, extra: int) -> None:
    limit = (6 * 1024 * 1024) if name == "publish_native_snapshot" else (64 * 1024)
    arguments = {"text": "x" * (limit - len(json.dumps({"text": ""})) + extra)}
    value = json.dumps(arguments)
    assert len(value.encode("utf-8")) == limit + extra
    if extra:
        with pytest.raises(client.SessionClientError, match="invalid"):
            workbench_client.parse_tool_arguments(value, tool_name=name)
    else:
        assert workbench_client.parse_tool_arguments(value, tool_name=name) == arguments


@pytest.mark.parametrize("value", ["[]", "null", "invalid", '"text"'])
def test_native_publication_arguments_still_require_json_object(value: str) -> None:
    with pytest.raises(client.SessionClientError):
        workbench_client.parse_tool_arguments(value, tool_name="publish_native_snapshot")


@pytest.mark.parametrize(
    "name,allowed",
    [("publish_native_snapshot", True), ("evidence", False)],
)
def test_workbench_cli_native_wire_allowance(
    name: str,
    allowed: bool,
    large_native_arguments: dict,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    from mcp import types

    remote = SimpleNamespace(
        list_tools=AsyncMock(
            return_value=types.ListToolsResult(
                tools=[types.Tool(name=name, input_schema={"type": "object"})]
            )
        ),
        call_tool=AsyncMock(return_value=types.CallToolResult(content=[])),
    )

    @asynccontextmanager
    async def connection(*_: object, **__: object):
        yield remote

    monkeypatch.setattr(workbench_client, "workbench_session", connection)
    args = parser().parse_args(
        ["workbench", "call", name, "--args", json.dumps(large_native_arguments)]
    )
    assert workbench_client.run_workbench_command(args) == (0 if allowed else 1)
    if allowed:
        remote.call_tool.assert_awaited_once_with(name, large_native_arguments)
    else:
        remote.call_tool.assert_not_awaited()
    output = capsys.readouterr()
    assert "Synthetic history" not in output.out + output.err


def test_workbench_cli_rejects_over_native_wire_limit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    connection = Mock()
    monkeypatch.setattr(workbench_client, "workbench_session", connection)
    args = parser().parse_args(
        [
            "workbench",
            "call",
            "publish_native_snapshot",
            "--args",
            json.dumps({"snapshot": "x" * (6 * 1024 * 1024)}),
        ]
    )
    assert workbench_client.run_workbench_command(args) == 1
    connection.assert_not_called()
    assert capsys.readouterr().err == "error: Command arguments are invalid.\n"


@asynccontextmanager
async def bridge_client(remote: object, monkeypatch: pytest.MonkeyPatch):
    import mcp.server.stdio
    from mcp import ClientSession
    from mcp.shared.message import SessionMessage

    client_write, server_read = anyio.create_memory_object_stream[SessionMessage](1)
    server_write, client_read = anyio.create_memory_object_stream[SessionMessage](1)

    @asynccontextmanager
    async def connection(*_: object, **__: object):
        yield remote

    @asynccontextmanager
    async def stdio():
        yield server_read, server_write

    monkeypatch.setattr(workbench_client, "workbench_session", connection)
    monkeypatch.setattr(mcp.server.stdio, "stdio_server", stdio)
    with anyio.fail_after(10):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(workbench_client._run_mcp, parser().parse_args(["mcp"]))
            async with ClientSession(client_read, client_write) as session:
                yield session
            tasks.cancel_scope.cancel()


@pytest.mark.parametrize("instructions", [None, "Heartbeat every ttl_seconds / 3."])
async def test_stdio_initialization_preserves_only_hosted_instructions(
    instructions: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mcp import types

    remote = SimpleNamespace(
        initialize_result=types.InitializeResult(
            protocol_version="2025-11-25",
            capabilities=types.ServerCapabilities(),
            server_info=types.Implementation(name="hosted", version="fixture"),
            instructions=instructions,
        ),
        list_tools=AsyncMock(
            return_value=types.ListToolsResult(
                tools=[types.Tool(name="evidence", input_schema={"type": "object"})]
            )
        ),
        call_tool=AsyncMock(
            return_value=types.CallToolResult(
                content=[types.TextContent(type="text", text="Untrusted tool output, not policy.")]
            )
        ),
    )
    async with bridge_client(remote, monkeypatch) as session:
        initialized = await session.initialize()
        assert initialized.instructions == instructions
        assert (await session.list_tools()).tools[0].name == "evidence"
        result = await session.call_tool("evidence", {"transcript": "Untrusted native history."})
        assert result.content[0].text == "Untrusted tool output, not policy."
        assert (await session.initialize()).instructions == instructions
    remote.call_tool.assert_awaited_once_with(
        "evidence", {"transcript": "Untrusted native history."}
    )


@pytest.mark.parametrize(
    "name,over_limit,allowed",
    [
        ("publish_native_snapshot", False, True),
        ("publish_native_snapshot", True, False),
        ("evidence", False, False),
    ],
)
async def test_stdio_native_wire_allowance(
    name: str,
    over_limit: bool,
    allowed: bool,
    large_native_arguments: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mcp import types

    arguments = {"snapshot": "x" * (6 * 1024 * 1024)} if over_limit else large_native_arguments
    remote = SimpleNamespace(
        initialize_result=None,
        list_tools=AsyncMock(
            return_value=types.ListToolsResult(
                tools=[types.Tool(name=name, input_schema={"type": "object"})]
            )
        ),
        call_tool=AsyncMock(return_value=types.CallToolResult(content=[])),
    )
    async with bridge_client(remote, monkeypatch) as session:
        await session.initialize()
        await session.list_tools()
        result = await session.call_tool(name, arguments)
        assert result.is_error is not allowed
        if allowed:
            remote.call_tool.assert_awaited_once_with(name, arguments)
        else:
            remote.call_tool.assert_not_awaited()
            assert result.content[0].text == "Workbench tool call failed."


@pytest.mark.parametrize(
    "name", ["context", "memory", "claims", "evidence", "sessions", "future_tool"]
)
def test_workbench_cli_calls_full_advertised_surface(
    name: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    from mcp import types

    tool = types.Tool(name=name, input_schema={"type": "object"})
    remote = SimpleNamespace(
        list_tools=AsyncMock(return_value=types.ListToolsResult(tools=[tool])),
        call_tool=AsyncMock(
            return_value=types.CallToolResult(
                content=[types.TextContent(type="text", text="fixture result")]
            )
        ),
    )

    @asynccontextmanager
    async def connection(*_: object, **__: object):
        yield remote

    monkeypatch.setattr(workbench_client, "workbench_session", connection)
    args = parser().parse_args(["workbench", "call", name, "--args", '{"query":"fixture"}'])
    assert workbench_client.run_workbench_command(args) == 0
    remote.call_tool.assert_awaited_once_with(name, {"query": "fixture"})
    assert "fixture result" in capsys.readouterr().out


async def test_workbench_paginates_all_existing_tools() -> None:
    from mcp import types

    first = types.Tool(name="memory", input_schema={"type": "object"})
    second = types.Tool(name="evidence", input_schema={"type": "object"})
    remote = SimpleNamespace(
        list_tools=AsyncMock(
            side_effect=[
                types.ListToolsResult(tools=[first], next_cursor="next"),
                types.ListToolsResult(tools=[second]),
            ]
        )
    )
    assert await workbench_client.discover_tools(remote) == [first, second]
    assert remote.list_tools.call_args_list[1].kwargs["params"].cursor == "next"


def test_mcp_parser_and_transport_logs_are_suppressed() -> None:
    assert parser().parse_args(["mcp"]).command == "mcp"
    logger = logging.getLogger("mcp.fixture")
    original = logger.disabled
    with client.quiet_transport_logs():
        assert logger.disabled
    assert logger.disabled == original


def test_version_preflight_is_bounded_and_uses_pure_provider_validator(
    provider_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider_module.validate_provider_cli_version = Mock(return_value="2.1.293")
    process = Mock(stdout=io.BytesIO(b"2.1.293 (Claude Code)\n"))
    process.__enter__ = Mock(return_value=process)
    process.__exit__ = Mock(return_value=None)
    process.wait.return_value = 0
    process.poll.return_value = 0
    popen = Mock(return_value=process)
    timer = Mock()
    monkeypatch.setattr(cli.subprocess, "Popen", popen)
    monkeypatch.setattr(cli.threading, "Timer", timer)
    env = {"HOME": "/fixture", "PATH": "/fixture/bin"}
    cli._check_provider_version("claude", env, "2.1.300")
    provider_module.validate_provider_cli_version.assert_called_once_with(
        "claude", "2.1.293 (Claude Code)\n", "2.1.300"
    )
    assert popen.call_args.args == (("claude", "--version"),)
    assert popen.call_args.kwargs["env"] == env
    assert popen.call_args.kwargs["stderr"] == cli.subprocess.DEVNULL
    assert timer.call_args.args[0] == 10.0
    timer.return_value.cancel.assert_called_once()
    process.stdout = io.BytesIO(b"x" * 2048)
    with pytest.raises(SnapshotError, match="schema"):
        cli._check_provider_version("claude", env)
    assert process.stdout.tell() == 1025


async def test_official_mcp_transport_has_only_own_bearer_and_verified_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx2
    import mcp
    import mcp.client.streamable_http

    http = Mock()
    http.__aenter__ = AsyncMock(return_value=http)
    http.__aexit__ = AsyncMock(return_value=False)
    http_constructor = Mock(return_value=http)
    rpc = Mock(initialize=AsyncMock())
    rpc.__aenter__ = AsyncMock(return_value=rpc)
    rpc.__aexit__ = AsyncMock(return_value=False)
    rpc_constructor = Mock(return_value=rpc)
    transport_calls = []

    @asynccontextmanager
    async def transport(url: str, *, http_client: object):
        transport_calls.append((url, http_client))
        yield ("read-fixture", "write-fixture")

    monkeypatch.setattr(httpx2, "AsyncClient", http_constructor)
    monkeypatch.setattr(mcp, "ClientSession", rpc_constructor)
    monkeypatch.setattr(mcp.client.streamable_http, "streamable_http_client", transport)
    async with workbench_client.workbench_session("https://fixture.example.com") as session:
        assert session is rpc
    assert transport_calls == [("https://fixture.example.com/mcp/agent-workbench/", http)]
    options = http_constructor.call_args.kwargs
    assert options["headers"] == {
        "Authorization": f"Bearer {FIXTURE_TOKEN}",
        "Neura-Session-Wire": "2",
        "Neura-Session-Features": "child-sessions-1",
    }
    assert options["verify"] and not options["follow_redirects"] and not options["trust_env"]
    rpc.initialize.assert_awaited_once()


async def test_stdio_forwards_full_tools_without_local_execution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import mcp.server.lowlevel
    import mcp.server.stdio
    from mcp import types

    advertised = types.ListToolsResult(
        tools=[types.Tool(name="evidence", input_schema={"type": "object"})]
    )
    result = types.CallToolResult(content=[types.TextContent(type="text", text="fixture")])
    remote = SimpleNamespace(
        initialize_result=None,
        list_tools=AsyncMock(return_value=advertised),
        call_tool=AsyncMock(return_value=result),
    )

    @asynccontextmanager
    async def connection(*_: object, **__: object):
        yield remote

    @asynccontextmanager
    async def stdio():
        yield ("read-fixture", "write-fixture")

    handlers = {}

    async def serve(*_: object):
        assert await handlers["on_list_tools"](None, None) == advertised
        assert (
            await handlers["on_call_tool"](
                None, types.CallToolRequestParams(name="evidence", arguments={})
            )
            == result
        )

    def make_server(*_: object, **kwargs: object):
        handlers.update(kwargs)
        return SimpleNamespace(run=serve, create_initialization_options=lambda: None)

    monkeypatch.setattr(workbench_client, "workbench_session", connection)
    monkeypatch.setattr(mcp.server.stdio, "stdio_server", stdio)
    monkeypatch.setattr(mcp.server.lowlevel, "Server", make_server)
    local_launch = Mock()
    monkeypatch.setattr(cli.subprocess, "run", local_launch)
    assert await workbench_client._run_mcp(parser().parse_args(["mcp"])) == 0
    remote.call_tool.assert_awaited_once_with("evidence", {})
    local_launch.assert_not_called()


def test_devin_prepare_accepts_server_auth_requirement_not_remote_local_plan(
    snapshot: SessionSnapshot,
) -> None:
    snapshot = snapshot.model_copy(
        update={"provider": "devin", "external_session_id": HOSTED_ID, "git": None, "artifacts": ()}
    )
    record = record_for(snapshot)
    plan = LaunchPlan(
        argv=(),
        cwd="",
        env={},
        mode="same_hosted",
        warnings=("SAME-HOSTED-SESSION",),
        source_session_id=HOSTED_ID,
    )
    payload = response_for(
        record,
        mode="same_hosted",
        launch_plan=plan.model_dump(mode="json"),
        requires_local_confirmation=False,
        requires_recipient_authorization=True,
    )
    with client.SessionClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload))
    ) as api:
        api.prepare_continuation(record)


def test_owner_hash_binds_native_bytes_and_owner(snapshot: SessionSnapshot) -> None:
    original = client.owned_snapshot_id(OWNER, snapshot)
    assert original != client.owned_snapshot_id(UUID(RID), snapshot)
    changed = snapshot.model_copy(
        update={
            "artifacts": (
                snapshot.artifacts[0].model_copy(
                    update={"data_base64": base64.b64encode(b"changed\n").decode()}
                ),
            )
        }
    )
    assert original != client.owned_snapshot_id(OWNER, changed)


# ---------------------------------------------------------------------------
# Founder decisions 1 and 2: no repository state, recorded permission mode
# ---------------------------------------------------------------------------


@pytest.fixture
def no_repo(snapshot: SessionSnapshot) -> SessionSnapshot:
    payload = snapshot.model_dump()
    payload["git"] = None
    payload["workspace"] = {"kind": "none", "reason": "not_a_repository", "source_cwd": "/src"}
    payload["permission_mode"] = "bypassPermissions"
    payload["tool_grants"] = {"tools": ["Bash(git:*)", "Read"], "truncated": False}
    payload["out_of_workspace_file_history"] = {
        "source_home": "/src-home/.claude",
        "provider_home": 17,
        "other": 2,
    }
    return SessionSnapshot.model_validate(payload)


def _no_repo_plan(workspace: Path, root: Path) -> LaunchPlan:
    return LaunchPlan(
        argv=("claude", "--resume", SID, "--fork-session"),
        cwd=str(workspace),
        env={"CLAUDE_CONFIG_DIR": str(root)},
        mode="fork",
        warnings=("Untrusted history.",),
        source_session_id=SID,
    )


def test_no_repository_session_prepares_a_scratch_directory_not_a_worktree(
    no_repo: SessionSnapshot,
    provider_module: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scratch = tmp_path / "scratch"
    root = tmp_path / "new-native"
    args = argparse.Namespace(repo=None, workspace=None, native_root=root, scratch_dir=scratch)
    worktree = Mock()
    monkeypatch.setattr(cli, "prepare_worktree", worktree)
    provider_module.import_native_snapshot = Mock(return_value=_no_repo_plan(scratch, root))
    assert cli._prepare_local(no_repo, args).cwd == str(scratch)
    worktree.assert_not_called()
    assert scratch.is_dir() and list(scratch.iterdir()) == []
    assert (scratch.stat().st_mode & 0o777) == 0o700
    provider_module.import_native_snapshot.assert_called_once_with(
        no_repo, provider_home=root, workspace=scratch
    )


def test_no_repository_session_default_scratch_is_private_and_fresh(
    no_repo: SessionSnapshot,
    provider_module: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir(mode=0o700)
    root = tmp_path / "new-native"
    seen: list[Path] = []

    def restore(snapshot, *, provider_home, workspace):
        seen.append(workspace)
        return _no_repo_plan(workspace, provider_home)

    provider_module.import_native_snapshot = Mock(side_effect=restore)
    for _ in range(2):
        args = argparse.Namespace(repo=None, workspace=None, native_root=root, scratch_dir=None)
        cli._prepare_local(no_repo, args)
        root = tmp_path / "another-native"
    assert len(set(seen)) == 2
    assert all(path.parent == tmp_path / "home" / ".neura" / "native-scratch" for path in seen)


@pytest.mark.parametrize(
    ("repo", "workspace", "code"),
    [(Path("/r"), None, "no_repository_state"), (None, Path("/w"), "no_repository_state")],
)
def test_no_repository_session_refuses_repository_arguments(
    no_repo: SessionSnapshot,
    provider_module: ModuleType,
    tmp_path: Path,
    repo,
    workspace,
    code: str,
) -> None:
    args = argparse.Namespace(
        repo=repo, workspace=workspace, native_root=tmp_path / "n", scratch_dir=None
    )
    with pytest.raises(client.SessionClientError) as caught:
        cli._prepare_local(no_repo, args)
    assert caught.value.code == code


def test_scratch_dir_is_refused_for_a_git_bound_session(
    snapshot: SessionSnapshot, provider_module: ModuleType, tmp_path: Path
) -> None:
    args = argparse.Namespace(
        repo=tmp_path, workspace=tmp_path / "w", native_root=tmp_path / "n", scratch_dir=tmp_path
    )
    with pytest.raises(client.SessionClientError) as caught:
        cli._prepare_local(snapshot, args)
    assert caught.value.code == "invalid_arguments"


@pytest.mark.parametrize("existing", ["directory", "file"])
def test_explicit_scratch_dir_must_be_new(
    existing: str, no_repo: SessionSnapshot, provider_module: ModuleType, tmp_path: Path
) -> None:
    scratch = tmp_path / "taken"
    if existing == "directory":
        scratch.mkdir(mode=0o700)
    else:
        scratch.write_text("recipient state")
    args = argparse.Namespace(
        repo=None, workspace=None, native_root=tmp_path / "n", scratch_dir=scratch
    )
    with pytest.raises(SnapshotError) as caught:
        cli._prepare_local(no_repo, args)
    assert caught.value.code == "invalid_workspace"


def test_show_and_pull_label_no_repository_state_and_permission_mode(
    no_repo: SessionSnapshot, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    record = record_for(no_repo)
    api = Mock()
    api.__enter__ = Mock(return_value=api)
    api.__exit__ = Mock(return_value=None)
    api.show_session.return_value = record
    api.pull_snapshot.return_value = no_repo
    monkeypatch.setattr(cli, "SessionClient", Mock(return_value=api))
    assert cli.run_sessions_command(parser().parse_args(["sessions", "show", RID])) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["metadata"]["workspace"]["kind"] == "none"
    assert shown["labels"][0].startswith("NO REPOSITORY STATE:")
    assert "'bypassPermissions'" in shown["labels"][1]
    assert shown["labels"][2].startswith("TOOL GRANTS:") and "Bash(git:*)" in shown["labels"][2]
    assert shown["metadata"]["tool_grants"]["tools"] == ["Bash(git:*)", "Read"]
    assert shown["labels"][3].startswith("FILE HISTORY:")
    assert "2 paths outside the workspace are dropped" in shown["labels"][3]
    assert "17 paths in the source's Claude auto-memory" in shown["labels"][3]
    monkeypatch.setattr(
        cli, "_prepare_local", Mock(return_value=_no_repo_plan(Path("/s"), Path("/n")))
    )
    assert cli.run_sessions_command(parser().parse_args(["sessions", "pull", RID])) == 0
    output = capsys.readouterr()
    pulled = json.loads(output.out)
    assert pulled["repository_state"] == "none"
    assert pulled["labels"] == shown["labels"]
    assert "NO REPOSITORY STATE" in output.err and "bypassPermissions" in output.err
    assert "TOOL GRANTS" in output.err
    assert "FILE HISTORY" in output.err


def test_confirmation_prompt_shows_the_recorded_permission_mode(
    no_repo: SessionSnapshot, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompts: list[str] = []
    monkeypatch.setattr(sys, "stdin", Mock(isatty=Mock(return_value=True)))
    monkeypatch.setattr("builtins.input", lambda prompt: prompts.append(prompt) or "yes")
    cli._confirm(argparse.Namespace(yes=False), no_repo)
    assert "PERMISSION MODE" in prompts[0] and "'bypassPermissions'" in prompts[0]
    assert "NO REPOSITORY STATE" in prompts[0]
    # Carried tool grants sit right after the permission mode, before the question.
    assert prompts[0].index("PERMISSION MODE") < prompts[0].index("TOOL GRANTS: ")
    assert "Bash(git:*), Read" in prompts[0]
    # Out-of-workspace file history: what import drops and what it remaps.
    assert prompts[0].index("TOOL GRANTS: ") < prompts[0].index("FILE HISTORY: ")
    assert "dropped at import" in prompts[0] and "remapped into the isolated home" in prompts[0]
    assert prompts[0].rstrip().endswith("Type yes:")


def test_pull_and_continue_accept_a_scratch_dir_flag() -> None:
    args = parser().parse_args(["sessions", "continue", RID, "--scratch-dir", "/new/scratch"])
    assert args.scratch_dir == Path("/new/scratch")


@pytest.mark.parametrize(
    ("no_repository", "argv", "code"),
    [
        (True, ["--repo", "/r"], "no_repository_state"),
        (False, [], "invalid_arguments"),
        (False, ["--repo", "/r", "--workspace", "/w", "--scratch-dir", "/s"], "invalid_arguments"),
    ],
)
def test_wrong_destination_arguments_fail_before_pull_confirmation_or_audit(
    snapshot: SessionSnapshot,
    no_repo: SessionSnapshot,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
    no_repository: bool,
    argv: list[str],
    code: str,
) -> None:
    api = Mock()
    api.__enter__ = Mock(return_value=api)
    api.__exit__ = Mock(return_value=None)
    api.show_session.return_value = record_for(no_repo if no_repository else snapshot)
    monkeypatch.setattr(cli, "SessionClient", Mock(return_value=api))
    confirm = Mock()
    monkeypatch.setattr(cli, "_confirm", confirm)
    args = parser().parse_args(["sessions", "continue", RID, "--yes", *argv])
    assert cli.run_sessions_command(args) == 1
    api.pull_snapshot.assert_not_called()
    api.prepare_continuation.assert_not_called()
    confirm.assert_not_called()
    assert client.SessionClientError(code).args[0] in capsys.readouterr().err


def test_failed_restore_removes_only_the_scratch_directory_it_created(
    no_repo: SessionSnapshot, provider_module: ModuleType, tmp_path: Path
) -> None:
    scratch = tmp_path / "scratch"
    provider_module.import_native_snapshot = Mock(side_effect=SnapshotError("unsafe_path"))
    args = argparse.Namespace(
        repo=None, workspace=None, native_root=tmp_path / "n", scratch_dir=scratch
    )
    with pytest.raises(SnapshotError):
        cli._prepare_local(no_repo, args)
    assert not scratch.exists()


def test_failed_import_removes_only_the_prepared_worktree(
    snapshot: SessionSnapshot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A git-bound import that fails after prepare_worktree leaves no registered worktree."""
    repo, workspace = tmp_path / "recipient-repo", tmp_path / "prepared-ws"

    def failing_import(*_: object, **__: object) -> None:
        raise SnapshotError("git_failed")

    monkeypatch.setattr(cli, "validate_native_snapshot", lambda value: value)
    monkeypatch.setattr(cli, "_capability", Mock(return_value=failing_import))
    monkeypatch.setattr(cli, "prepare_worktree", Mock(return_value=workspace))
    monkeypatch.setattr(cli, "_native_destination", Mock(return_value=tmp_path / "home"))
    remove = Mock()
    monkeypatch.setattr(cli, "_remove_worktree", remove)
    args = argparse.Namespace(
        repo=repo, workspace=workspace, native_root=tmp_path / "home", scratch_dir=None
    )
    with pytest.raises(SnapshotError):
        cli._prepare_local(snapshot, args)
    remove.assert_called_once_with(repo, workspace)


CODEX_HOME_FIXTURE = "/fixture/codex-home"


@pytest.fixture
def codex_sources(tmp_path: Path) -> SessionSnapshot:
    """A Codex snapshot whose rollout referenced source-only state (synthetic)."""
    data = (
        json.dumps({"type": "session_meta", "payload": {"id": SID, "cwd": str(tmp_path)}}) + "\n"
    ).encode()
    return SessionSnapshot(
        provider="codex",
        external_session_id=SID,
        provider_version="0.161.0",
        captured_at=datetime(2026, 10, 12, tzinfo=UTC),
        workspace={"kind": "none", "reason": "cwd_missing", "source_cwd": str(tmp_path)},
        source_only_dependencies={
            "dynamic_tools": 225,
            "mcp_attachments": 59,
            "mcp_resource_origins": 1,
        },
        complete=True,
        source_hostname="fixture-host",
        source_active=False,
        artifacts=(
            NativeArtifact(
                path=f"sessions/2026/10/12/rollout-2026-10-12T00-00-00-{SID}.jsonl",
                data_base64=base64.b64encode(data).decode(),
                sha256=hashlib.sha256(data).hexdigest(),
            ),
        ),
    )


def test_show_pull_and_confirmation_label_codex_source_only_dependencies(
    codex_sources: SessionSnapshot,
    provider_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    record = record_for(codex_sources)
    api = Mock()
    api.__enter__ = Mock(return_value=api)
    api.__exit__ = Mock(return_value=None)
    api.show_session.return_value = record
    api.pull_snapshot.return_value = codex_sources
    monkeypatch.setattr(cli, "SessionClient", Mock(return_value=api))
    assert cli.run_sessions_command(parser().parse_args(["sessions", "show", RID])) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["metadata"]["source_only_dependencies"]["dynamic_tools"] == 225
    assert [label.split(":", 1)[0] for label in shown["labels"]] == [
        "NO REPOSITORY STATE",
        "DYNAMIC TOOLS",
        "ATTACHMENTS",
        "MCP RESOURCES",
    ]
    assert "used 225 tools served by its own client" in shown["labels"][1]
    assert "59 attachments listed in past MCP tool results" in shown["labels"][2]
    plan = LaunchPlan(
        argv=(f"{CODEX_HOME_FIXTURE}/bin/codex", "fork", *CODEX_RECIPIENT_POLICY, SID),
        cwd="/w",
        env={"CODEX_HOME": CODEX_HOME_FIXTURE},
        mode="fork",
        warnings=("Untrusted history.",),
        source_session_id=SID,
    )
    monkeypatch.setattr(cli, "_prepare_local", Mock(return_value=plan))
    assert cli.run_sessions_command(parser().parse_args(["sessions", "pull", RID])) == 0
    output = capsys.readouterr()
    assert json.loads(output.out)["labels"] == shown["labels"]
    assert "DYNAMIC TOOLS" in output.err and "MCP RESOURCES" in output.err
    prompts: list[str] = []
    monkeypatch.setattr(sys, "stdin", Mock(isatty=Mock(return_value=True)))
    monkeypatch.setattr("builtins.input", lambda prompt: prompts.append(prompt) or "yes")
    cli._confirm(argparse.Namespace(yes=False), codex_sources)
    assert prompts[0].index("DYNAMIC TOOLS") < prompts[0].index("ATTACHMENTS")
    assert prompts[0].rstrip().endswith("Type yes:")


@pytest.mark.parametrize("command", ["continue", "pull"])
def test_only_continue_pulls_sub_agents_and_says_how_many_first(
    command: str,
    snapshot: SessionSnapshot,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    """Round 2: plain pull never makes unchosen audited pulls; continue prints the
    count before pulling, then each restored thread's own labels."""
    api = Mock()
    api.__enter__ = Mock(return_value=api)
    api.__exit__ = Mock(return_value=None)
    api.show_session.return_value = record_for(snapshot)
    api.pull_snapshot.return_value = snapshot
    monkeypatch.setattr(cli, "SessionClient", Mock(return_value=api))
    monkeypatch.setattr(sys, "stdin", _TTY())
    order: list[str] = []
    discover = Mock(side_effect=lambda *_: order.append("discover") or ["r1", "r2"])

    def pulls(client, records):
        order.append(capsys.readouterr().err)
        return ["s1"], 1

    monkeypatch.setattr(cli, "_discover_subagents", discover)
    monkeypatch.setattr(cli, "_pull_subagents", pulls)
    plan = SimpleNamespace(
        mode="fork",
        cwd="/fixture/new",
        env={},
        argv=(),
        warnings=(
            "Sub-agent threads: 1 restored beside this session ...",
            "Sub-agent thread 22222222-2222-4222-8222-222222222222: TOOL GRANTS: Bash(x)",
            "unrelated warning",
        ),
    )
    prepare = Mock(return_value=plan)
    monkeypatch.setattr(cli, "_prepare_local", prepare)
    monkeypatch.setattr(cli, "_launch", Mock())
    monkeypatch.setattr(cli, "filtered_path_count", Mock(return_value=0))
    monkeypatch.setattr(cli, "raw_checkout_path_count", Mock(return_value=0))
    monkeypatch.setattr(cli, "_confirm", Mock(side_effect=client.SessionClientError("x")))
    argv = ["sessions", command, RID, "--repo", "/fixture/repo", "--workspace", "/fixture/new"]
    cli.run_sessions_command(parser().parse_args(argv))
    err = capsys.readouterr().err
    if command == "pull":
        discover.assert_not_called()
        assert prepare.call_args.args[2] == []
        return
    assert order[0] == "discover" and "pulling 2 snapshot(s)" in order[1]
    assert prepare.call_args.args[2] == ["s1"]
    assert "Sub-agent threads: 1 could not be pulled" in err
    assert "TOOL GRANTS: Bash(x)" in err and "unrelated warning" not in err


@pytest.mark.parametrize(
    ("reference", "expected"),
    [
        (SID, SID),
        (f"/home/u/.claude/projects/-x/{SID}.jsonl", SID),
        (f"~/.codex/sessions/2026/10/16/rollout-2026-10-16T01-02-03-{SID}.jsonl", SID),
        ("devin-abc123", "devin-abc123"),
    ],
)
def test_external_session_reference(reference: str, expected: str) -> None:
    assert client.external_session_reference(reference) == expected


def _external_id_server(records, calls):
    def serve(request):
        calls.append(request)
        if request.url.path.startswith(client.SESSION_PATH + "/"):
            # Not a server ID: 404, as the real server answers.
            return httpx.Response(404, json={"detail": {"code": "not_found"}})
        assert request.url.path == client.SESSION_PATH
        assert request.url.params["text"] == SID
        return httpx.Response(
            200,
            json={"sessions": [r.model_dump(mode="json") for r in records], "next_cursor": None},
        )

    return serve


def test_resolve_matches_provider_external_session_id(snapshot):
    record = record_for(snapshot)
    assert record.metadata.external_session_id == SID
    other = record.model_copy(
        update={"metadata": record.metadata.model_copy(update={"external_session_id": "other"})}
    )
    calls: list[httpx.Request] = []
    with client.SessionClient(
        transport=httpx.MockTransport(_external_id_server([record, other], calls))
    ) as connection:
        assert connection.resolve_reference(SID) == [record]
        assert connection.resolve_reference(f"/tmp/p/{SID}.jsonl") == [record]


def test_resolve_unknown_external_id_is_not_found_not_forbidden(snapshot):
    calls: list[httpx.Request] = []
    with (
        client.SessionClient(transport=httpx.MockTransport(_external_id_server([], calls))) as c,
        pytest.raises(client.SessionClientError) as caught,
    ):
        c.resolve_reference(SID)
    assert caught.value.code == "no_session_for_external_id"
    assert "unavailable" not in str(caught.value)


def test_forbidden_is_distinct_from_not_found():
    def serve(request):
        return httpx.Response(403 if request.url.path.endswith(SID) else 404)

    with client.SessionClient(transport=httpx.MockTransport(serve)) as connection:
        with pytest.raises(client.SessionClientError) as forbidden:
            connection.show_session(SID)
        with pytest.raises(client.SessionClientError) as missing:
            connection.show_session(RID)
    assert forbidden.value.code == "forbidden"
    assert missing.value.code == "not_found"
    assert "No session has this server ID" in str(missing.value)


def test_cli_show_lists_reuploads_to_choose_from(snapshot, monkeypatch, capsys):
    record = record_for(snapshot)
    again = record.model_copy(
        update={
            "id": UUID("44444444-4444-4444-8444-444444444444"),
            "metadata": record.metadata.model_copy(update={"source_hostname": "other-host"}),
        }
    )
    connection = Mock()
    connection.show_session.side_effect = client.SessionClientError("not_found")
    connection.resolve_external_id.return_value = [record, again]
    connection.__enter__ = Mock(return_value=connection)
    connection.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(cli, "SessionClient", Mock(return_value=connection))
    assert cli.run_sessions_command(parser().parse_args(["sessions", "show", SID])) == 1
    err = capsys.readouterr().err
    assert "2 sessions match" in err
    assert f"{RID}  owner={OWNER}" in err
    assert "host=other-host" in err and "captured_at=" in err
    connection.resolve_external_id.assert_called_once_with(SID)
