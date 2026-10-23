"""Sized PUT contract and executable upload recipe, without a database."""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import web

from neura.workbench import workbench_mcp
from neura.workbench.upload_curl import presign_curl_command

from .conftest import get_tool_fn


@pytest.fixture
def upload_tool(monkeypatch, user_scope):
    pool = AsyncMock(return_value=object())
    repo = Mock()

    async def insert(input_, **kwargs):
        payload = input_.model_dump(mode="json")
        payload.update(r2_key=kwargs["r2_key"], size_bytes=kwargs["size_bytes"])
        return SimpleNamespace(id=input_.id, model_dump=lambda **_: payload)

    repo.insert = AsyncMock(side_effect=insert)
    storage = SimpleNamespace(
        presign_put_exact=AsyncMock(return_value="https://r2.test/object?signature=synthetic")
    )
    monkeypatch.setattr(workbench_mcp, "_check_workbench_pool", pool)
    monkeypatch.setattr(workbench_mcp, "EvidenceRepo", Mock(return_value=repo))
    monkeypatch.setattr(workbench_mcp, "_storage", lambda: storage)
    monkeypatch.setattr(
        workbench_mcp,
        "get_agent_workbench_settings",
        lambda: SimpleNamespace(max_presign_bytes=1024),
    )
    mcp = workbench_mcp._build_mcp()
    return get_tool_fn(mcp, "create_evidence_upload"), repo, storage, pool, mcp


@pytest.mark.parametrize("size", [0, -1, True, False, 1.5, 1.0, "12", None, 1025])
async def test_invalid_size_refused_before_persistence(upload_tool, size):
    tool, repo, storage, pool, _ = upload_tool
    result = await tool(
        kind="video", filename="clip.webm", content_type="video/webm", size_bytes=size
    )
    expected = "payload_too_large" if size == 1025 else "invalid_input"
    assert result["error"]["code"] == expected
    pool.assert_not_awaited()
    repo.insert.assert_not_awaited()
    storage.presign_put_exact.assert_not_awaited()


@pytest.mark.parametrize("size", [1, 1024])
async def test_upload_contract_has_exact_signed_headers(upload_tool, size):
    tool, repo, storage, _, mcp = upload_tool
    result = await tool(
        kind="video", filename="clip.webm", content_type="video/webm", size_bytes=size
    )
    assert result["status"] == "pending"
    assert result["upload_method"] == "PUT"
    assert result["upload_headers"] == {"Content-Type": "video/webm", "Content-Length": str(size)}
    assert result["upload_url"] == "https://r2.test/object?signature=synthetic"
    assert "upload_fields" not in result
    assert "policy" not in result
    assert "Bearer" not in result["curl_command"]
    storage.presign_put_exact.assert_awaited_once_with(
        result["r2_key"],
        workbench_mcp._UPLOAD_PRESIGN_SECONDS,
        content_type="video/webm",
        content_length=size,
    )
    repo.insert.assert_awaited_once()
    registered = next(
        t for t in mcp._tool_manager.list_tools() if t.name == "create_evidence_upload"
    )
    assert "size_bytes" in registered.parameters["required"]
    assert registered.parameters["properties"]["size_bytes"]["type"] == "integer"


@pytest.mark.parametrize("filename", ["clip with 'quotes'.webm", "clip[1].webm", "clip{a,b}.webm"])
async def test_generated_curl_uploads_exact_bytes_and_headers_without_bearer(tmp_path, filename):
    payload = b"\x1aE\xdf\xa3\x00synthetic evidence\xff"
    source = tmp_path / filename
    source.write_bytes(payload)
    received = {}
    requests = []

    async def receive(request):
        requests.append(request.path)
        received.update(
            method=request.method,
            headers=dict(request.headers),
            body=await request.read(),
        )
        return web.Response(status=204)

    app = web.Application()
    app.router.add_put("/object", receive)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        command = presign_curl_command(
            f"http://127.0.0.1:{port}/object?signature=a%2Bb&expires=600",
            {"Content-Length": str(len(payload)), "Content-Type": "video/webm"},
        )
        process = await asyncio.create_subprocess_exec(
            "/bin/sh",
            "-c",
            command,
            env={
                **os.environ,
                "EVIDENCE_FILE": str(source),
                "NEURA_API_TOKEN": "synthetic-do-not-send",
            },
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(process.communicate(), timeout=10)
        assert process.returncode == 0, stderr.decode()
    finally:
        await runner.cleanup()
    assert received["method"] == "PUT"
    assert requests == ["/object"]
    assert received["body"] == payload
    assert received["headers"]["Content-Length"] == str(len(payload))
    assert received["headers"]["Content-Type"] == "video/webm"
    assert "Authorization" not in received["headers"]
    assert "synthetic-do-not-send" not in str(received)
