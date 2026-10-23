"""Unit tests for :class:`neura.storage.s3.S3Storage` request shapes."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest

from neura.storage.s3 import S3Storage


class _FakeS3Client:
    def __init__(self) -> None:
        self.presign_post_kwargs: dict[str, Any] | None = None

    async def __aenter__(self) -> _FakeS3Client:
        return self

    async def __aexit__(self, *_a: object) -> None:
        return None

    async def generate_presigned_post(self, **kwargs: Any) -> dict[str, Any]:
        self.presign_post_kwargs = kwargs
        return {"url": "https://r2.test/post", "fields": {"key": kwargs["Key"]}}


@pytest.mark.asyncio
async def test_presign_post_includes_content_length_range() -> None:
    storage = S3Storage(
        endpoint_url="https://r2.example.com",
        access_key="key",
        secret_key="secret",
        bucket="evidence",
    )
    fake = _FakeS3Client()
    storage._client = lambda: fake  # type: ignore[method-assign]
    max_bytes = 100 * 1024 * 1024
    posted = await storage.presign_post(
        "evidence/id/clip.webm",
        600,
        content_type="video/webm",
        max_bytes=max_bytes,
    )
    assert posted["url"] == "https://r2.test/post"
    assert fake.presign_post_kwargs is not None
    assert fake.presign_post_kwargs["Bucket"] == "evidence"
    assert fake.presign_post_kwargs["Key"] == "evidence/id/clip.webm"
    assert fake.presign_post_kwargs["ExpiresIn"] == 600
    assert ["content-length-range", 1, max_bytes] in fake.presign_post_kwargs["Conditions"]
    assert fake.presign_post_kwargs["Fields"]["Content-Type"] == "video/webm"


async def test_presign_put_exact_signs_length_and_type() -> None:
    storage = S3Storage(
        endpoint_url="https://r2.example.com",
        access_key="synthetic-key",
        secret_key="synthetic-secret",
        bucket="evidence",
    )
    url = await storage.presign_put_exact(
        "evidence/id/clip.webm", 600, content_length=12345, content_type="video/webm"
    )
    query = parse_qs(urlsplit(url).query)
    assert query["X-Amz-SignedHeaders"] == ["content-length;content-type;host"]
    fake = _FakeS3Client()
    fake.generate_presigned_url = AsyncMock(return_value=url)
    storage._client = lambda: fake
    assert (
        await storage.presign_put_exact(
            "evidence/id/clip.webm", 600, content_length=12345, content_type="video/webm"
        )
        == url
    )
    fake.generate_presigned_url.assert_awaited_once_with(
        "put_object",
        Params={
            "Bucket": "evidence",
            "Key": "evidence/id/clip.webm",
            "ContentType": "video/webm",
            "ContentLength": 12345,
        },
        ExpiresIn=600,
        HttpMethod="PUT",
    )


# ---------------------------------------------------------------------------
# Body reads go through aiobotocore's real StreamingBody over a real aiohttp
# ClientResponse. A hand-rolled body whose ``__aenter__`` returns itself hid the
# production bug: StreamingBody.__aenter__ returns the raw ClientResponse, whose
# ``read()`` takes no size, so ``iter_object`` raised TypeError on every call.
# ---------------------------------------------------------------------------

_PAYLOAD = bytes(range(256)) * (3 * 4096 + 7)  # ~3 MiB, not a multiple of 1 MiB


class _RealBodyS3Client:
    """get_object answers with aiobotocore's StreamingBody around a live response."""

    def __init__(self, session: Any, url: str, *, declared_length: int | None = None) -> None:
        self._session = session
        self._url = url
        self._declared = declared_length
        self.bodies: list[Any] = []

    async def __aenter__(self) -> _RealBodyS3Client:
        return self

    async def __aexit__(self, *_a: object) -> None:
        return None

    async def get_object(self, **kwargs: Any) -> dict[str, Any]:
        from aiobotocore.response import StreamingBody

        headers = {"Range": kwargs["Range"]} if "Range" in kwargs else {}
        # Exactly how aiobotocore builds it: an un-entered ClientResponse plus the
        # Content-Length header value (endpoint.convert_to_response_dict).
        response = await self._session.get(self._url, headers=headers)
        length = response.headers.get("Content-Length")
        if self._declared is not None:
            length = str(self._declared)
        body = StreamingBody(response, length)
        self.bodies.append(response)
        return {
            "Body": body,
            "ContentType": response.headers.get("Content-Type"),
            "ContentRange": response.headers.get("Content-Range"),
            "ContentLength": int(response.headers.get("Content-Length") or 0),
        }


@pytest.fixture
async def object_server():
    import aiohttp
    from aiohttp import web

    async def handler(request: web.Request) -> web.StreamResponse:
        header = request.headers.get("Range")
        if header:
            start_raw, end_raw = header.removeprefix("bytes=").split("-")
            start, end = int(start_raw), int(end_raw)
            return web.Response(
                status=206,
                body=_PAYLOAD[start : end + 1],
                content_type="application/octet-stream",
                headers={"Content-Range": f"bytes {start}-{end}/{len(_PAYLOAD)}"},
            )
        return web.Response(body=_PAYLOAD, content_type="application/octet-stream")

    app = web.Application()
    app.router.add_get("/object", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
    try:
        async with aiohttp.ClientSession(auto_decompress=False) as session:
            yield session, f"http://127.0.0.1:{port}/object"
    finally:
        await runner.cleanup()


def _storage(client: Any) -> S3Storage:
    storage = S3Storage(
        endpoint_url="https://r2.example.com",
        access_key="key",
        secret_key="secret",
        bucket="sessions",
    )
    storage._client = lambda: client  # type: ignore[method-assign]
    return storage


@pytest.mark.asyncio
@pytest.mark.parametrize("chunk_size", [1024 * 1024, 4096])
async def test_iter_object_streams_through_real_streaming_body(object_server, chunk_size) -> None:
    session, url = object_server
    client = _RealBodyS3Client(session, url)
    pieces = [piece async for piece in _storage(client).iter_object("k", chunk_size=chunk_size)]
    assert b"".join(pieces) == _PAYLOAD
    assert len(pieces) > 1 and all(len(piece) <= chunk_size for piece in pieces)
    assert all(response.closed for response in client.bodies)  # connection released


@pytest.mark.asyncio
async def test_iter_object_closed_early_releases_the_response(object_server) -> None:
    session, url = object_server
    client = _RealBodyS3Client(session, url)
    stream = _storage(client).iter_object("k", chunk_size=4096)
    assert len(await stream.__anext__()) <= 4096
    await stream.aclose()
    assert client.bodies[0].closed


@pytest.mark.asyncio
async def test_download_and_get_range_read_through_real_streaming_body(object_server) -> None:
    session, url = object_server
    storage = _storage(_RealBodyS3Client(session, url))
    assert await storage.download("k") == _PAYLOAD
    ranged = await storage.get_range("k", 10, 4105)
    assert ranged.data == _PAYLOAD[10:4106]
    assert (ranged.start, ranged.end, ranged.total_size) == (10, 4105, len(_PAYLOAD))


@pytest.mark.asyncio
async def test_truncated_body_fails_instead_of_returning_short_bytes(object_server) -> None:
    from botocore.exceptions import IncompleteReadError

    session, url = object_server
    storage = _storage(_RealBodyS3Client(session, url, declared_length=len(_PAYLOAD) + 5))
    with pytest.raises(IncompleteReadError):
        await storage.download("k")
    with pytest.raises(IncompleteReadError):
        [piece async for piece in storage.iter_object("k")]
