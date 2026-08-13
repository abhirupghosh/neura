"""Unit tests for :class:`neura.storage.s3.S3Storage` request shapes."""

from __future__ import annotations

from typing import Any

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
