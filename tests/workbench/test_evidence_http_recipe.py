"""Execute fallback recipes against a synthetic loopback multipart receiver."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Queue
from threading import Thread
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from neura.workbench.upload_curl import http_upload_curl_command

from .conftest import get_tool_fn


@pytest.fixture
def receiver() -> Iterator[tuple[str, Queue]]:
    requests: Queue = Queue()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            message = BytesParser(policy=policy.default).parsebytes(
                f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode() + body
            )
            requests.put((self.path, self.headers["Authorization"], list(message.iter_parts())))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def _env(tmp_path: Path, origin: str) -> dict[str, str]:
    evidence_file = tmp_path / '@clip; "quoted", \\ file.bin'
    evidence_file.write_bytes(b"synthetic\x00\xff\nfile")
    return {
        "PATH": os.defpath,
        "HOME": str(tmp_path),
        "NEURA_API_ORIGIN": origin,
        "EVIDENCE_FILE": str(evidence_file),
    }


@pytest.mark.parametrize("source", ["primary", "alias", "env-no-file", "file", "default-file"])
def test_recipe_preserves_multipart_and_token_precedence(
    tmp_path: Path, receiver: tuple[str, Queue], source: str
) -> None:
    origin, requests = receiver
    env = _env(tmp_path, origin)
    file_token = tmp_path / 'token with spaces; "quotes"'
    if source != "env-no-file":
        file_token.write_text("dummy-file-token\n")
        env["NEURA_API_TOKEN_FILE"] = str(file_token)
    if source == "primary":
        env.update(NEURA_API_TOKEN="dummy-primary-token", NEURA_BEARER="dummy-alias-token")
        expected_token = "dummy-primary-token"
    elif source == "alias":
        env.update(NEURA_API_TOKEN="", NEURA_BEARER="dummy-alias-token")
        expected_token = "dummy-alias-token"
    elif source == "env-no-file":
        env["NEURA_API_TOKEN"] = "dummy-primary-token"
        env["NEURA_API_TOKEN_FILE"] = str(file_token)
        expected_token = "dummy-primary-token"
        assert not file_token.exists()
    else:
        env.update(NEURA_API_TOKEN="", NEURA_BEARER="")
        expected_token = "dummy-file-token"
        if source == "default-file":
            default_file = tmp_path / ".config" / "neura" / "api-token"
            default_file.parent.mkdir(parents=True)
            file_token.rename(default_file)
            env.pop("NEURA_API_TOKEN_FILE")

    metadata = {
        "kind": "screenshot",
        "filename": '@shot; type=text/plain "quoted".png',
        "content_type": "image/png",
        "title": '@literal;type=text/html "single\' double" $(exit 9)',
        "description": "<literal;filename=x\nwhite space ' \" `exit 9`",
        "tags": "@first,<second,semi;colon,quote'\"",
        "repo": "abhirupghosh/neura",
        "pr_number": "345",
    }
    command = http_upload_curl_command(
        **{key: value for key, value in metadata.items() if key not in {"pr_number", "tags"}},
        pr_number=345,
        tags=metadata["tags"].split(","),
    )
    assert expected_token not in command
    result = subprocess.run(
        ["sh", "-c", command], env=env, capture_output=True, timeout=10, check=False
    )
    assert result.returncode == 0, result.stderr.decode()
    path, authorization, parts = requests.get(timeout=2)
    assert path == "/api/evidence/"
    assert authorization == f"Bearer {expected_token}"
    fields = {part.get_param("name", header="content-disposition"): part for part in parts}
    assert len(parts) == len(metadata) + 1
    assert set(fields) == {*metadata, "file"}
    for name, value in metadata.items():
        assert fields[name].get_filename() is None
        assert fields[name].get_payload(decode=True).decode() == value
    assert fields["file"].get_payload(decode=True) == b"synthetic\x00\xff\nfile"
    assert requests.empty()


@pytest.mark.parametrize("token_file_exists", [False, True])
def test_missing_token_fails_without_a_request(
    tmp_path: Path, receiver: tuple[str, Queue], token_file_exists: bool
) -> None:
    origin, requests = receiver
    env = _env(tmp_path, origin)
    token_file = tmp_path / "empty-token"
    if token_file_exists:
        token_file.write_text("\n")
    env.update(NEURA_API_TOKEN="", NEURA_BEARER="", NEURA_API_TOKEN_FILE=str(token_file))
    command = http_upload_curl_command(
        kind="screenshot", filename="shot.png", content_type="image/png"
    )
    result = subprocess.run(
        ["sh", "-c", command], env=env, capture_output=True, timeout=10, check=False
    )
    assert result.returncode != 0
    assert requests.empty()


@pytest.mark.asyncio
async def test_create_upload_passes_http_metadata_without_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.workbench import workbench_mcp

    row = SimpleNamespace(
        id="synthetic-evidence", model_dump=lambda **_: {"id": "synthetic-evidence"}
    )
    evidence_repo = SimpleNamespace(insert=AsyncMock(return_value=row))
    storage = SimpleNamespace(
        presign_post=AsyncMock(return_value={"url": "https://storage.invalid", "fields": {}})
    )
    monkeypatch.setattr(workbench_mcp, "_check_workbench_pool", AsyncMock(return_value=object()))
    monkeypatch.setattr(
        workbench_mcp, "authorize_write_or_raise", lambda: {"email": "test@invalid"}
    )
    monkeypatch.setattr(workbench_mcp, "_assert_repo_writable", AsyncMock())
    monkeypatch.setattr(workbench_mcp, "EvidenceRepo", lambda _: evidence_repo)
    monkeypatch.setattr(workbench_mcp, "_storage", lambda: storage)
    recipe = Mock(wraps=http_upload_curl_command)
    monkeypatch.setattr(workbench_mcp, "http_upload_curl_command", recipe)
    tool = get_tool_fn(workbench_mcp._build_mcp(), "create_evidence_upload")
    metadata = {
        "kind": "screenshot",
        "filename": "shot.png",
        "content_type": "image/png",
        "title": "Literal title",
        "description": "<literal description; with 'quotes'",
        "tags": ["literal", "two_words"],
        "repo": "abhirupghosh/neura",
        "pr_number": 345,
    }
    result = await tool(**metadata)
    recipe.assert_called_once_with(**metadata)
    assert result["http_curl_command"] == http_upload_curl_command(**metadata)
    evidence_repo.insert.assert_awaited_once()
    storage.presign_post.assert_awaited_once()
