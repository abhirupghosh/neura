"""Object storage for version-two native-session artifacts (ciphertext only).

Keys are ``employee-sessions/<owner>/<upload-uuid>/<index>``: the upload UUID is a
server-generated random v4 identifier, the owner prefix keeps every employee's
objects disjoint, and no key embeds a native path. Presigned URLs are short-lived,
returned only in authorized API responses, and never logged or printed.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from neura.storage.s3 import ListedObject, S3Storage

PRESIGN_TTL_SECONDS = 300
UPLOAD_TTL_SECONDS = 24 * 60 * 60
CONTENT_TYPE = "application/octet-stream"
# Every native-session object lives under this prefix; the bucket may be shared
# (``R2_BUCKET`` when ``SESSION_STATE_BUCKET`` is empty), so nothing here lists or
# deletes outside it.
KEY_PREFIX = "employee-sessions/"
_OWNER = r"[A-Za-z0-9_-]{1,36}"
_KEY = re.compile(
    rf"employee-sessions/({_OWNER})/"
    r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/([0-9]{4})"
)


def artifact_key(owner_user_id: str, upload_id: UUID | str, index: int) -> str:
    if not re.fullmatch(_OWNER, owner_user_id):
        raise ValueError("invalid owner")
    if type(index) is not int or not 0 <= index < 2048:
        raise ValueError("invalid index")
    return f"{KEY_PREFIX}{owner_user_id}/{UUID(str(upload_id))}/{index:04d}"


def upload_prefix(owner_user_id: str, upload_id: UUID | str) -> str:
    """Key prefix holding every artifact object of one upload."""
    return artifact_key(owner_user_id, upload_id, 0).rsplit("/", 1)[0] + "/"


@dataclass(frozen=True)
class ParsedKey:
    owner_user_id: str
    upload_id: UUID
    index: int


def parse_artifact_key(key: str) -> ParsedKey | None:
    """Strictly parse a key this module minted; anything else returns None."""
    match = _KEY.fullmatch(key) if isinstance(key, str) else None
    if match is None or int(match[3]) >= 2048:
        return None
    return ParsedKey(match[1], UUID(match[2]), int(match[3]))


@dataclass(frozen=True)
class StoredArtifact:
    key: ParsedKey
    storage_key: str
    last_modified: datetime


@dataclass(frozen=True)
class ArtifactPage:
    """One listing page under ``employee-sessions/``.

    ``unknown`` holds keys under the prefix that do NOT match the artifact grammar;
    callers never delete them. ``last_key`` is the listing cursor for the next page.
    """

    artifacts: list[StoredArtifact]
    unknown: list[str]
    last_key: str | None
    more: bool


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

    async def list_upload_objects(self, owner_user_id: str, upload_id: UUID | str) -> list[str]:
        """Every object key under one upload's prefix (at most 2048 by construction)."""
        prefix = upload_prefix(owner_user_id, upload_id)
        keys: list[str] = []
        start_after: str | None = None
        while True:
            items, more = await self._s3.list_page(prefix, start_after=start_after)
            keys.extend(item.key for item in items if item.key.startswith(prefix))
            if not more or not items or len(keys) > 4096:
                return keys
            start_after = items[-1].key

    async def list_artifacts_page(
        self, *, start_after: str | None = None, max_keys: int = 1000
    ) -> ArtifactPage:
        """One page of the ``employee-sessions/`` prefix in key order."""
        if start_after is not None and not start_after.startswith(KEY_PREFIX):
            start_after = None
        items, more = await self._s3.list_page(
            KEY_PREFIX, start_after=start_after, max_keys=max_keys
        )
        artifacts: list[StoredArtifact] = []
        unknown: list[str] = []
        for item in items:
            if not item.key.startswith(KEY_PREFIX):
                continue
            parsed = _parse_listed(item)
            if parsed is None:
                unknown.append(item.key)
            else:
                artifacts.append(parsed)
        return ArtifactPage(
            artifacts=artifacts,
            unknown=unknown,
            last_key=items[-1].key if items else None,
            more=more and bool(items),
        )

    async def delete_artifacts(self, keys: Sequence[str]) -> list[str]:
        """Delete artifact objects; refuses (raises) on any key outside the grammar."""
        for key in keys:
            if parse_artifact_key(key) is None:
                raise ValueError("refusing to delete a key outside employee-sessions/")
        return await self._s3.delete_many(list(keys))


def _parse_listed(item: ListedObject) -> StoredArtifact | None:
    parsed = parse_artifact_key(item.key)
    if parsed is None:
        return None
    return StoredArtifact(key=parsed, storage_key=item.key, last_modified=item.last_modified)


def object_store_configured(settings: Any) -> bool:
    """Whether the R2 settings version two needs are present (no network call)."""
    return all(
        str(getattr(settings, name, "") or "")
        for name in ("R2_ENDPOINT_URL", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY")
    )


def build_native_object_store(settings: Any) -> NativeObjectStore | None:
    """Reuse the existing R2 credentials; absent configuration disables version two."""
    if not object_store_configured(settings):
        return None
    endpoint = str(getattr(settings, "R2_ENDPOINT_URL", "") or "")
    access = str(getattr(settings, "R2_ACCESS_KEY_ID", "") or "")
    secret = str(getattr(settings, "R2_SECRET_ACCESS_KEY", "") or "")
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
