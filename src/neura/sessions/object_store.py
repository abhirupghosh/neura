"""Object storage for version-two native-session artifacts (ciphertext only).

Keys are ``employee-sessions/<owner>/<upload-uuid>/<index>``: the upload UUID is a
server-generated random v4 identifier, the owner prefix keeps every employee's
objects disjoint, and no key embeds a native path. Presigned URLs are short-lived,
returned only in authorized API responses, and never logged or printed.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

from neura.storage.s3 import S3Storage

PRESIGN_TTL_SECONDS = 300
UPLOAD_TTL_SECONDS = 24 * 60 * 60
CONTENT_TYPE = "application/octet-stream"


def artifact_key(owner_user_id: str, upload_id: UUID | str, index: int) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,36}", owner_user_id):
        raise ValueError("invalid owner")
    if type(index) is not int or not 0 <= index < 2048:
        raise ValueError("invalid index")
    return f"employee-sessions/{owner_user_id}/{UUID(str(upload_id))}/{index:04d}"


class NativeObjectStore:
    def __init__(self, s3: S3Storage) -> None:
        self._s3 = s3

    async def presign_put(self, key: str, *, content_length: int) -> str:
        return await self._s3.presign_put_exact(
            key,
            PRESIGN_TTL_SECONDS,
            content_length=content_length,
            content_type=CONTENT_TYPE,
        )

    async def presign_get(self, key: str) -> str:
        return await self._s3.presign_get(key, expires_in=PRESIGN_TTL_SECONDS)

    def iter_object(self, key: str) -> AsyncIterator[bytes]:
        return self._s3.iter_object(key)

    async def delete(self, key: str) -> None:
        await self._s3.delete(key)


def build_native_object_store(settings: Any) -> NativeObjectStore | None:
    """Reuse the existing R2 credentials; absent configuration disables version two."""
    endpoint = str(getattr(settings, "R2_ENDPOINT_URL", "") or "")
    access = str(getattr(settings, "R2_ACCESS_KEY_ID", "") or "")
    secret = str(getattr(settings, "R2_SECRET_ACCESS_KEY", "") or "")
    if not (endpoint and access and secret):
        return None
    bucket = str(
        getattr(settings, "SESSION_STATE_BUCKET", "")
        or getattr(settings, "R2_BUCKET", "neura-agent-workbench")
    )
    return NativeObjectStore(
        S3Storage(
            endpoint_url=endpoint,
            access_key=access,
            secret_key=secret,
            bucket=bucket,
            region=str(getattr(settings, "R2_REGION", "auto") or "auto"),
            public_base_url="",
            force_path_style=True,
            supports_object_acl=False,
        )
    )
