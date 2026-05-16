"""Image storage backends for the prototype shotgun.

The shotgun engine generates raw PNG bytes per variant; the storage
backend is responsible for persisting them and returning URLs the
browser can fetch. The default implementation writes to local disk and
relies on a FastAPI ``StaticFiles`` mount (wired in :mod:`neura.main`).

Swapping in an S3 backend later is a one-class change: implement
:class:`ImageStorage` against ``aioboto3`` and pass it into the engine.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Protocol
from uuid import UUID


class ImageStorage(Protocol):
    """Polymorphic write target for shotgun-generated variants.

    Implementations decide where bytes land and what URLs the frontend
    will use to fetch them. Returns a ``(image_url, thumbnail_url)``
    pair — the thumbnail URL may equal the image URL when no thumbnail
    pipeline is configured (e.g. no Pillow installed).
    """

    async def put(
        self,
        *,
        run_id: UUID,
        variant_index: int,
        content: bytes,
        content_type: str,
    ) -> tuple[str, str]:
        pass


class LocalFilesystemImageStorage:
    """Disk-backed storage rooted under a configurable directory.

    The layout is deterministic: ``<root>/<run_id>/v<variant_index>.png``.
    Idempotent overwrite — re-running an export rewrites the same file
    rather than creating a duplicate. URLs are returned relative to the
    configured public prefix (``/static/prototypes`` by default) so the
    same instance can serve both fresh requests and old prototypes.

    Thumbnails are generated only when Pillow is importable. The
    repository currently does NOT depend on Pillow, so the helper
    silently reuses the full-size URL as the thumbnail. When Pillow is
    later added the import branch lights up automatically.
    """

    def __init__(self, *, root: Path, url_prefix: str) -> None:
        self._root = Path(root)
        self._url_prefix = url_prefix.rstrip("/")

    async def put(
        self,
        *,
        run_id: UUID,
        variant_index: int,
        content: bytes,
        content_type: str,
    ) -> tuple[str, str]:
        """Write ``content`` to disk and return ``(image_url, thumb_url)``.

        ``content_type`` is accepted for forward-compatibility (S3 stores
        it as object metadata); the local implementation infers the
        extension from the variant naming convention (always ``.png``).
        """
        del content_type  # unused on disk; reserved for S3 implementations

        directory = self._root / str(run_id)
        path = directory / f"v{variant_index}.png"
        # Filesystem ops are synchronous; bounce them through the default
        # executor so the asyncio loop isn't blocked on every variant.
        await asyncio.to_thread(self._write_atomic, path, content)

        url = f"{self._url_prefix}/{run_id}/v{variant_index}.png"
        thumb_url = await asyncio.to_thread(self._maybe_thumbnail, path, run_id, variant_index)
        return url, thumb_url or url

    @staticmethod
    def _write_atomic(path: Path, content: bytes) -> None:
        """Write bytes to disk, creating parents lazily and replacing atomically.

        ``replace`` swap means a concurrent reader either sees the prior
        bytes or the new bytes — never a half-written file.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(content)
        tmp.replace(path)

    def _maybe_thumbnail(
        self,
        full_path: Path,
        run_id: UUID,
        variant_index: int,
    ) -> str | None:
        """Generate a 256px thumbnail if Pillow is available; else ``None``.

        Returning ``None`` (vs. the full-size URL) lets the caller fall
        back to the original. Failures are swallowed: a broken Pillow
        install or an unreadable PNG should never tank the whole run.
        """
        try:
            from PIL import Image  # type: ignore[import-not-found]
        except ImportError:
            return None

        try:
            with Image.open(full_path) as img:
                img.thumbnail((256, 256))
                thumb_path = full_path.with_name(f"v{variant_index}.thumb.png")
                img.save(thumb_path, format="PNG")
        except Exception:  # noqa: BLE001 — thumbnail is best-effort
            return None

        return f"{self._url_prefix}/{run_id}/v{variant_index}.thumb.png"
