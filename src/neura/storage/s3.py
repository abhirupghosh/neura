"""Thin async wrapper over aioboto3 / S3 — MinIO-compatible."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import aioboto3
from botocore.config import Config as BotoConfig


@dataclass
class StoredObject:
    storage_key: str
    size_bytes: int
    checksum_sha256: str
    content_type: str
    public_url: str | None


@dataclass
class RangedObject:
    """One S3 Range GET result. ``end`` is inclusive, matching HTTP Content-Range."""

    data: bytes
    content_type: str
    start: int
    end: int
    total_size: int


@dataclass(frozen=True)
class ListedObject:
    """One ``ListObjectsV2`` entry (key, size and last-modified time)."""

    key: str
    size_bytes: int
    last_modified: datetime


@dataclass(frozen=True)
class ObjectHead:
    """Result of ``HEAD`` on an object (size + declared content type)."""

    storage_key: str
    size_bytes: int
    content_type: str
    etag: str


def _parse_content_range(header: str) -> tuple[int, int, int] | None:
    """Parse ``bytes start-end/total`` into inclusive indexes + object size."""
    value = header.strip()
    if not value.lower().startswith("bytes "):
        return None
    spec = value.split(None, 1)[1]
    if "/" not in spec:
        return None
    span, total_raw = spec.split("/", 1)
    if "-" not in span or total_raw in {"", "*"}:
        return None
    start_raw, end_raw = span.split("-", 1)
    try:
        return int(start_raw), int(end_raw), int(total_raw)
    except ValueError:
        return None


async def _read_body(body: Any) -> bytes:
    """Read a whole ``get_object`` body through aiobotocore's ``StreamingBody``.

    ``async with body as stream`` binds the raw aiohttp ``ClientResponse`` (the
    wrapper's ``__aenter__`` returns the wrapped object), so reads go through
    ``body`` itself: that is the API that verifies Content-Length and releases the
    connection on exit.
    """
    async with body:
        return await body.read()


class S3Storage:
    """Thin async wrapper over aioboto3 / S3 — MinIO-compatible."""

    def __init__(
        self,
        *,
        endpoint_url: str,
        access_key: str,
        secret_key: str,
        bucket: str,
        region: str = "us-east-1",
        public_base_url: str | None = None,
        force_path_style: bool = True,
        supports_object_acl: bool = False,
    ) -> None:
        self._endpoint = endpoint_url.rstrip("/") if endpoint_url else None
        self._access_key = access_key
        self._secret_key = secret_key
        self._bucket = bucket
        self._region = region
        self._public_base = (
            public_base_url.rstrip("/")
            if public_base_url is not None
            else (f"{self._endpoint}/{bucket}" if self._endpoint else "")
        )
        self._supports_object_acl = supports_object_acl
        self._config = BotoConfig(
            signature_version="s3v4",
            s3={"addressing_style": "path" if force_path_style else "auto"},
        )
        self._session = aioboto3.Session()

    @property
    def bucket(self) -> str:
        return self._bucket

    def _client(self):
        return self._session.client(
            "s3",
            endpoint_url=self._endpoint,
            aws_access_key_id=self._access_key,
            aws_secret_access_key=self._secret_key,
            region_name=self._region,
            config=self._config,
        )

    async def ensure_bucket(self) -> None:
        async with self._client() as s3:
            try:
                await s3.head_bucket(Bucket=self._bucket)
            except Exception:
                await s3.create_bucket(Bucket=self._bucket)

    async def upload(
        self,
        *,
        storage_key: str,
        data: bytes,
        content_type: str,
        public: bool,
    ) -> StoredObject:
        digest = hashlib.sha256(data).hexdigest()
        extra: dict[str, str] = {"ContentType": content_type}
        if public and self._supports_object_acl:
            extra["ACL"] = "public-read"
        async with self._client() as s3:
            await s3.put_object(
                Bucket=self._bucket,
                Key=storage_key,
                Body=data,
                **extra,
            )
        public_url = (
            f"{self._public_base}/{storage_key}" if (public and self._public_base) else None
        )
        return StoredObject(
            storage_key=storage_key,
            size_bytes=len(data),
            checksum_sha256=digest,
            content_type=content_type,
            public_url=public_url,
        )

    async def download(self, storage_key: str) -> bytes:
        """Fetch an object's bytes. Used to render hosted documents server-side."""
        async with self._client() as s3:
            response = await s3.get_object(Bucket=self._bucket, Key=storage_key)
            return await _read_body(response["Body"])

    async def get_range(
        self,
        storage_key: str,
        start: int | None = None,
        end: int | None = None,
        *,
        suffix: int | None = None,
    ) -> RangedObject:
        """GET a byte range from S3/R2. ``end`` is inclusive when set.

        Pass ``suffix=N`` for the last N bytes (``Range: bytes=-N``). The
        evidence media player uses this so the browser never follows a
        redirect to a private R2 URL.
        """
        if suffix is not None:
            if suffix < 0:
                raise ValueError("suffix must be >= 0")
            range_header = f"bytes=-{suffix}"
        else:
            if start is None:
                raise ValueError("start or suffix is required")
            if start < 0:
                raise ValueError("start must be >= 0")
            range_header = f"bytes={start}-" if end is None else f"bytes={start}-{end}"

        async with self._client() as s3:
            response = await s3.get_object(
                Bucket=self._bucket,
                Key=storage_key,
                Range=range_header,
            )
            data = await _read_body(response["Body"])

        parsed = _parse_content_range(str(response.get("ContentRange") or ""))
        if parsed is not None:
            range_start, range_end, total_size = parsed
        else:
            range_start = 0 if start is None else start
            range_end = range_start + len(data) - 1 if data else range_start
            total_size = int(response.get("ContentLength") or len(data))
        return RangedObject(
            data=data,
            content_type=str(response.get("ContentType") or "application/octet-stream"),
            start=range_start,
            end=range_end,
            total_size=total_size,
        )

    async def delete(self, storage_key: str) -> None:
        async with self._client() as s3:
            await s3.delete_object(Bucket=self._bucket, Key=storage_key)

    async def delete_many(self, storage_keys: Sequence[str], *, concurrency: int = 8) -> list[str]:
        """Delete keys one ``DeleteObject`` at a time over one client; return failed keys.

        Single-key deletes (not ``DeleteObjects``) avoid the multi-object checksum
        headers some S3-compatible stores reject. Deleting a missing key succeeds.
        """
        if not storage_keys:
            return []
        limiter = asyncio.Semaphore(max(1, concurrency))
        failed: list[str] = []
        async with self._client() as s3:

            async def one(key: str) -> None:
                async with limiter:
                    try:
                        await s3.delete_object(Bucket=self._bucket, Key=key)
                    except Exception:
                        failed.append(key)

            await asyncio.gather(*(one(key) for key in storage_keys))
        return failed

    async def list_page(
        self, prefix: str, *, start_after: str | None = None, max_keys: int = 1000
    ) -> tuple[list[ListedObject], bool]:
        """One ``ListObjectsV2`` page under ``prefix`` in key order, after ``start_after``.

        Returns the entries and whether more keys follow.
        """
        params: dict[str, object] = {
            "Bucket": self._bucket,
            "Prefix": prefix,
            "MaxKeys": max(1, min(int(max_keys), 1000)),
        }
        if start_after:
            params["StartAfter"] = start_after
        async with self._client() as s3:
            response = await s3.list_objects_v2(**params)
        items = [
            ListedObject(
                key=str(entry["Key"]),
                size_bytes=int(entry.get("Size") or 0),
                last_modified=entry["LastModified"],
            )
            for entry in response.get("Contents") or ()
        ]
        return items, bool(response.get("IsTruncated"))

    async def presign_get(self, storage_key: str, expires_in: int = 3600) -> str:
        async with self._client() as s3:
            return await s3.generate_presigned_url(
                "get_object",
                Params={"Bucket": self._bucket, "Key": storage_key},
                ExpiresIn=expires_in,
            )

    async def presign_put(
        self,
        storage_key: str,
        expires_in: int = 600,
        *,
        content_type: str = "application/octet-stream",
        max_bytes: int | None = None,
    ) -> str:
        """Mint a short-lived PUT URL so agents can upload large videos directly.

        ``max_bytes`` is accepted for API symmetry with :meth:`presign_post`.
        S3/R2 PUT signatures cannot enforce a content-length range; callers
        that need a hard cap must use :meth:`presign_post`.
        """
        del max_bytes
        async with self._client() as s3:
            return await s3.generate_presigned_url(
                "put_object",
                Params={
                    "Bucket": self._bucket,
                    "Key": storage_key,
                    "ContentType": content_type,
                },
                ExpiresIn=expires_in,
                HttpMethod="PUT",
            )

    async def presign_put_exact(
        self,
        storage_key: str,
        expires_in: int,
        *,
        content_length: int,
        content_type: str = "application/octet-stream",
    ) -> str:
        """Mint a PUT URL whose signature covers an exact ``Content-Length``.

        Unlike :meth:`presign_put`, the signed length means the store rejects any
        body of a different size, which bounds what a leaked URL can write.
        """
        if content_length < 0:
            raise ValueError("content_length must be >= 0")
        async with self._client() as s3:
            return await s3.generate_presigned_url(
                "put_object",
                Params={
                    "Bucket": self._bucket,
                    "Key": storage_key,
                    "ContentType": content_type,
                    "ContentLength": int(content_length),
                },
                ExpiresIn=expires_in,
                HttpMethod="PUT",
            )

    async def iter_object(
        self, storage_key: str, *, chunk_size: int = 1024 * 1024
    ) -> AsyncIterator[bytes]:
        """Stream an object's bytes without buffering the whole body."""
        async with self._client() as s3:
            response = await s3.get_object(Bucket=self._bucket, Key=storage_key)
            body = response["Body"]
            # Read from the StreamingBody wrapper, never from what ``async with`` binds:
            # aiobotocore's ``__aenter__`` returns the raw aiohttp ClientResponse, whose
            # ``read()`` takes no size (TypeError) and skips the Content-Length check.
            async with body:
                while chunk := await body.read(chunk_size):
                    yield chunk

    async def presign_post(
        self,
        storage_key: str,
        expires_in: int = 600,
        *,
        content_type: str = "application/octet-stream",
        max_bytes: int,
    ) -> dict[str, object]:
        """Mint a POST policy that rejects bodies larger than ``max_bytes``."""
        if max_bytes < 1:
            raise ValueError("max_bytes must be >= 1")
        async with self._client() as s3:
            return await s3.generate_presigned_post(
                Bucket=self._bucket,
                Key=storage_key,
                Fields={"Content-Type": content_type},
                Conditions=[
                    {"Content-Type": content_type},
                    ["content-length-range", 1, int(max_bytes)],
                ],
                ExpiresIn=expires_in,
            )

    async def head(self, storage_key: str) -> ObjectHead:
        """Return size/type without downloading the object body."""
        async with self._client() as s3:
            response = await s3.head_object(Bucket=self._bucket, Key=storage_key)
        return ObjectHead(
            storage_key=storage_key,
            size_bytes=int(response.get("ContentLength") or 0),
            content_type=str(response.get("ContentType") or "application/octet-stream"),
            etag=str(response.get("ETag") or "").strip('"'),
        )
