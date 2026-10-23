"""Storage facade for the agent-workbench MCP servers.

Wraps :class:`neura.storage.s3.S3Storage` with the agent-workbench key
template, base64 decode + size cap, and filename sanitization. The MCP
``upload_evidence`` tool reads inputs (repo / pr_number / agent_id / kind
/ filename / content_base64) and hands them to :meth:`upload_base64`
which computes the final R2 key and persists the bytes.

Key template
------------

``agents/{repo}/{pr_number}/{agent_id}/{kind}/{uuid}-{sanitized_filename}``

* ``repo`` keeps its embedded ``/`` (R2 treats it as a delimiter — fine).
* ``filename`` is sanitized to ``[A-Za-z0-9._-]``, with ``..`` stripped,
  capped at 200 chars.
* A short UUID prefix on the filename avoids collisions when two agents
  upload the same logical filename to the same PR.

Size cap
--------

The decoded byte length is enforced against
:attr:`AgentWorkbenchSettings.AGENT_WORKBENCH_MAX_UPLOAD_BYTES` (default
25 MB). Over-cap uploads raise :class:`neura.server.mcp_auth.MCPToolError`
with ``category="client"`` and ``code="payload_too_large"`` — the MCP
``upload_evidence`` tool surfaces this directly to the caller.

Auth
----

This facade does **not** call :func:`authorize_write_or_raise`. The MCP
tool layer is responsible for the auth check before invoking
:meth:`upload_base64` or :meth:`delete`. The split keeps the storage
facade reusable from REST handlers, CLI tools, and tests that don't
have a request scope.
"""

from __future__ import annotations

import base64
import binascii
import re
import uuid
from dataclasses import dataclass
from typing import Any

import structlog

from neura.agent_workbench.media import validate_renderable_media_bytes
from neura.server.mcp_auth import MCPToolError
from neura.storage.s3 import ObjectHead, RangedObject, S3Storage, StoredObject

logger = structlog.get_logger(__name__)


# Allow alphanumerics plus a small set of safe punctuation. Everything
# else is stripped (not replaced) so we don't introduce ``_`` runs that
# accidentally collide. The regex is anchored character-by-character via
# :func:`re.sub`.
_FILENAME_ALLOWED_RE = re.compile(r"[^A-Za-z0-9._-]")
_FILENAME_MAX_LEN = 200
_R2_API_HOST = ".r2.cloudflarestorage.com"


def _sanitize_filename(filename: str) -> str:
    """Reduce ``filename`` to a safe value for an R2 key segment.

    Rules (defensive against path-traversal and weird Unicode):

    1. Strip every literal ``..`` substring.
    2. Drop everything not in ``[A-Za-z0-9._-]``.
    3. Cap at 200 characters (R2 keys can be much longer, but agent
       uploads in practice are short).
    4. If the result is empty (or just dots), fall back to ``"file"`` so
       the key template never emits a trailing ``-``.
    """
    cleaned = filename.replace("..", "")
    cleaned = _FILENAME_ALLOWED_RE.sub("", cleaned)
    cleaned = cleaned[:_FILENAME_MAX_LEN]
    cleaned = cleaned.strip(".") or "file"
    return cleaned


def _build_key(*, repo: str, pr_number: int, agent_id: str, kind: str, filename: str) -> str:
    """Compose the canonical R2 object key.

    ``repo`` is kept verbatim — it's already validated by the Pydantic
    layer (``owner/name``) and R2 treats ``/`` as a path delimiter, so
    embedding the slash gives us a free "list by repo" prefix.
    """
    sanitized = _sanitize_filename(filename)
    object_uuid = uuid.uuid4().hex[:12]
    return f"agents/{repo}/{pr_number}/{agent_id}/{kind}/{object_uuid}-{sanitized}"


def _build_evidence_key(evidence_id: str, filename: str) -> str:
    """Compose the generic-evidence R2 key: ``evidence/{id}/{filename}``."""
    sanitized = _sanitize_filename(filename)
    return f"evidence/{evidence_id}/{sanitized}"


def build_evidence_key(evidence_id: str, filename: str) -> str:
    """Public wrapper used by MCP create/complete upload tools."""
    return _build_evidence_key(evidence_id, filename)


def derived_mp4_key(evidence_id: str) -> str:
    """Canonical derived-MP4 key: ``evidence/{id}/derived.mp4``."""
    return f"evidence/{evidence_id}/derived.mp4"


def committed_evidence_key(evidence_id: str, filename: str, *, checksum: str | None = None) -> str:
    """Immutable object key after ``complete_evidence_upload``.

    The presigned upload writes ``evidence/{id}/{filename}``. Completing
    copies the validated bytes here so a later PUT to the original URL
    cannot swap the object the player/transcode job reads. When
    ``checksum`` is set the key is unique per byte payload so a losing
    concurrent complete cannot overwrite the winner's object.
    """
    name = _sanitize_filename(filename)
    digest = "".join(ch for ch in (checksum or "").lower() if ch in "0123456789abcdef")
    if digest:
        return f"evidence/{evidence_id}/committed/{digest[:16]}-{name}"
    return f"evidence/{evidence_id}/committed/{name}"


def is_derived_mp4_key(evidence_id: str, key: str) -> bool:
    """True when ``key`` is exactly this row's derived MP4 object."""
    return key == derived_mp4_key(evidence_id)


@dataclass(frozen=True)
class UploadOutcome:
    """Result of a successful base64 upload.

    Returned by :meth:`AgentWorkbenchStorage.upload_base64` so the
    caller can persist the metadata to ``pr_evidence`` without re-doing
    the sha256 or length computation.
    """

    r2_key: str
    public_url: str | None
    size_bytes: int
    checksum_sha256: str
    content_type: str


class AgentWorkbenchStorage:
    """Wrap :class:`S3Storage` with the agent-workbench key template + caps.

    Construct one per process; the underlying boto session reuses
    connections across calls.
    """

    def __init__(self, s3: S3Storage, max_bytes: int) -> None:
        self._s3 = s3
        self._max_bytes = max_bytes

    @property
    def max_bytes(self) -> int:
        return self._max_bytes

    def _decode_upload_bytes(self, content_b64: str, *, content_type: str, filename: str) -> bytes:
        """Decode base64, enforce the size cap, and check renderable magic."""
        try:
            data = base64.b64decode(content_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise MCPToolError(
                category="client",
                code="invalid_base64",
                message=("content_base64 is not valid base64 input."),
            ) from exc

        if len(data) > self._max_bytes:
            raise MCPToolError(
                category="client",
                code="payload_too_large",
                message=(
                    f"Decoded payload {len(data)} bytes exceeds the "
                    f"{self._max_bytes}-byte upload cap. Compress large "
                    "media (e.g. ffmpeg -crf 28 for MP4) before retrying."
                ),
                details={"max_bytes": self._max_bytes, "actual_bytes": len(data)},
            )
        validate_renderable_media_bytes(data, content_type=content_type, filename=filename)
        return data

    async def _put_bytes(
        self, *, key: str, data: bytes, content_type: str, public: bool
    ) -> UploadOutcome:
        try:
            stored: StoredObject = await self._s3.upload(
                storage_key=key,
                data=data,
                content_type=content_type,
                public=public,
            )
        except Exception as exc:  # noqa: BLE001 — surfaced as MCPToolError
            logger.warning(
                "agent_workbench.storage.upload_failed",
                r2_key=key,
                size_bytes=len(data),
                error=str(exc),
                error_type=type(exc).__name__,
            )
            raise MCPToolError(
                category="external",
                code="storage_unavailable",
                message="Upload to R2 failed; retry in a few seconds.",
                retry_after_s=5,
            ) from exc

        return UploadOutcome(
            r2_key=stored.storage_key,
            public_url=stored.public_url,
            size_bytes=stored.size_bytes,
            checksum_sha256=stored.checksum_sha256,
            content_type=stored.content_type,
        )

    async def upload_base64(
        self,
        *,
        repo: str,
        pr_number: int,
        agent_id: str,
        kind: str,
        filename: str,
        content_b64: str,
        content_type: str,
        public: bool,
    ) -> UploadOutcome:
        """Decode + validate + PUT the bytes; return key/url/size/sha256.

        Used by the legacy ``/mcp/pr-evidence`` server. New writes should
        prefer :meth:`upload_base64_for_evidence`.

        Raises :class:`MCPToolError`:

        - ``client:invalid_base64`` — the input string did not decode.
        - ``client:payload_too_large`` — decoded length exceeds the
          configured cap (default 25 MB).
        - ``external:storage_unavailable`` — the R2 PUT raised. The
          underlying exception is logged with the new R2 key for
          correlation.
        """
        data = self._decode_upload_bytes(content_b64, content_type=content_type, filename=filename)
        key = _build_key(
            repo=repo,
            pr_number=pr_number,
            agent_id=agent_id,
            kind=kind,
            filename=filename,
        )
        return await self._put_bytes(key=key, data=data, content_type=content_type, public=public)

    async def upload_bytes(
        self,
        *,
        key: str,
        data: bytes,
        content_type: str,
        public: bool = False,
    ) -> UploadOutcome:
        """PUT already-decoded bytes (derived MP4, tests)."""
        return await self._put_bytes(key=key, data=data, content_type=content_type, public=public)

    async def upload_base64_for_evidence(
        self,
        *,
        evidence_id: str,
        filename: str,
        content_b64: str,
        content_type: str,
        public: bool,
    ) -> UploadOutcome:
        """Upload a generic evidence blob. No repo / pr_number required.

        Key template: ``evidence/{evidence_id}/committed/{sanitized_filename}``.
        Staging keys (``evidence/{id}/{filename}``) are reserved for
        presigned POST. Using ``committed/`` keeps a filename that
        sanitizes to ``derived.mp4`` off the transcode object.
        """
        data = self._decode_upload_bytes(content_b64, content_type=content_type, filename=filename)
        key = committed_evidence_key(evidence_id, filename)
        return await self._put_bytes(key=key, data=data, content_type=content_type, public=public)

    async def presign_get(self, key: str, ttl_seconds: int) -> str:
        """Generate a short-lived signed GET URL for a private object.

        Used by ``get_evidence`` when ``pr_evidence.public_url`` is NULL
        (the object lives in R2 with no public ACL). The TTL is bounded
        at the tool surface (``presign_seconds`` defaults to 600, 1 hour
        ceiling) before reaching this method.
        """
        return await self._s3.presign_get(key, expires_in=ttl_seconds)

    async def presign_put(
        self,
        key: str,
        ttl_seconds: int,
        *,
        content_type: str,
        max_bytes: int | None = None,
    ) -> str:
        """Mint a short-lived PUT URL for ``create_evidence_upload``."""
        return await self._s3.presign_put(
            key,
            expires_in=ttl_seconds,
            content_type=content_type,
            max_bytes=max_bytes,
        )

    async def presign_put_exact(
        self,
        key: str,
        ttl_seconds: int,
        *,
        content_type: str,
        content_length: int,
    ) -> str:
        return await self._s3.presign_put_exact(
            key,
            expires_in=ttl_seconds,
            content_type=content_type,
            content_length=content_length,
        )

    async def presign_post(
        self,
        key: str,
        ttl_seconds: int,
        *,
        content_type: str,
        max_bytes: int,
    ) -> dict[str, Any]:
        """Mint a POST policy with ``content-length-range`` (R2 fill cap)."""
        return await self._s3.presign_post(
            key,
            expires_in=ttl_seconds,
            content_type=content_type,
            max_bytes=max_bytes,
        )

    async def head(self, key: str) -> ObjectHead:
        """HEAD an object so ``complete_evidence_upload`` can enforce the cap."""
        return await self._s3.head(key)

    async def download(self, key: str) -> bytes:
        """Fetch an object's bytes through the API (never redirect to R2)."""
        return await self._s3.download(key)

    async def get_range(
        self,
        key: str,
        start: int | None = None,
        end: int | None = None,
        *,
        suffix: int | None = None,
    ) -> RangedObject:
        """Proxy a Range GET so ``/api/evidence/{id}/media`` can stream 206s."""
        return await self._s3.get_range(key, start, end, suffix=suffix)

    async def delete(self, key: str) -> bool:
        """Best-effort delete. Returns ``True`` on success, ``False`` on failure.

        The caller (``delete_evidence`` tool) wants to log the storage
        outcome separately from the DB delete so an R2 hiccup doesn't
        leave a dangling DB row. We swallow the underlying exception and
        log it; the caller surfaces ``r2_deleted=False`` to the agent.
        """
        try:
            await self._s3.delete(key)
        except Exception as exc:  # noqa: BLE001 — surfaced via log
            logger.warning(
                "agent_workbench.storage.delete_failed",
                r2_key=key,
                error=str(exc),
                error_type=type(exc).__name__,
            )
            return False
        return True


def is_private_r2_api_url(url: str | None) -> bool:
    """Return True when ``url`` points at R2's authenticated S3 API endpoint."""
    return bool(url and _R2_API_HOST in url)


def _public_base_url_from_settings(settings: object) -> str:
    public_base = str(getattr(settings, "R2_PUBLIC_BASE_URL", "") or "").rstrip("/")
    if not public_base:
        return ""

    endpoint = str(getattr(settings, "R2_ENDPOINT_URL", "") or "").rstrip("/")
    bucket = str(getattr(settings, "R2_BUCKET", "neura-agent-workbench") or "").strip("/")
    endpoint_bucket = f"{endpoint}/{bucket}" if endpoint and bucket else ""
    if is_private_r2_api_url(public_base) or public_base in {endpoint, endpoint_bucket}:
        logger.warning(
            "agent_workbench.storage.invalid_r2_public_base_url",
            public_base_url=public_base,
            endpoint_url=endpoint,
        )
        return ""
    return public_base


def build_storage_from_settings(settings: object) -> AgentWorkbenchStorage:
    """Wire an :class:`AgentWorkbenchStorage` from the global :class:`Settings`.

    Used by the MCP register functions so the tool layer doesn't have to
    re-implement the credential plumbing. Reads R2 credentials and the
    upload cap from ``neura.config.Settings``.
    """
    public_base_url = _public_base_url_from_settings(settings)
    s3 = S3Storage(
        endpoint_url=getattr(settings, "R2_ENDPOINT_URL", ""),
        access_key=getattr(settings, "R2_ACCESS_KEY_ID", ""),
        secret_key=getattr(settings, "R2_SECRET_ACCESS_KEY", ""),
        bucket=getattr(settings, "R2_BUCKET", "neura-agent-workbench"),
        region=getattr(settings, "R2_REGION", "auto"),
        public_base_url=public_base_url,
        force_path_style=True,
        # R2 ignores ACL params; flag is plumbed for MinIO/local-dev parity.
        supports_object_acl=False,
    )
    max_bytes = int(getattr(settings, "AGENT_WORKBENCH_MAX_UPLOAD_BYTES", 25 * 1024 * 1024))
    return AgentWorkbenchStorage(s3=s3, max_bytes=max_bytes)


__all__ = [
    "AgentWorkbenchStorage",
    "UploadOutcome",
    "build_evidence_key",
    "build_storage_from_settings",
    "committed_evidence_key",
    "derived_mp4_key",
    "is_derived_mp4_key",
]
