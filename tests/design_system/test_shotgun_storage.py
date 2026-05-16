"""Tests for ``LocalFilesystemImageStorage``.

The storage backend writes bytes to disk and returns URLs the FastAPI
``StaticFiles`` mount will serve. These tests use ``tmp_path`` so we
don't pollute the developer's filesystem; the same code path runs in
production with ``settings.prototype_asset_dir``.
"""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from neura.design_system.shotgun.storage import LocalFilesystemImageStorage

_ = pytest  # pytest fixtures auto-pick up the asyncio mode from pyproject.toml


async def test_put_writes_bytes_and_returns_url(tmp_path: Path) -> None:
    storage = LocalFilesystemImageStorage(root=tmp_path, url_prefix="/static/prototypes")
    run_id = uuid4()
    content = b"\x89PNG\r\n\x1a\n" + b"fake-png-bytes"

    image_url, thumbnail_url = await storage.put(
        run_id=run_id, variant_index=0, content=content, content_type="image/png"
    )

    expected_path = tmp_path / str(run_id) / "v0.png"
    assert expected_path.exists()
    assert expected_path.read_bytes() == content
    assert image_url == f"/static/prototypes/{run_id}/v0.png"
    # Without Pillow installed (current repo state), the thumbnail URL
    # falls back to the full-size URL — the engine treats them as the
    # same value, so the UI never tries to fetch a missing thumb.
    assert thumbnail_url == image_url


async def test_put_is_idempotent(tmp_path: Path) -> None:
    """Re-running a variant overwrites the prior bytes; same URL surfaces."""
    storage = LocalFilesystemImageStorage(root=tmp_path, url_prefix="/static/prototypes")
    run_id = uuid4()

    url_first, _ = await storage.put(
        run_id=run_id, variant_index=0, content=b"first", content_type="image/png"
    )
    url_second, _ = await storage.put(
        run_id=run_id, variant_index=0, content=b"second", content_type="image/png"
    )
    expected_path = tmp_path / str(run_id) / "v0.png"

    assert url_first == url_second
    assert expected_path.read_bytes() == b"second"


async def test_put_creates_parent_dirs_lazily(tmp_path: Path) -> None:
    """The storage backend creates ``<root>/<run_id>/`` on first write."""
    storage = LocalFilesystemImageStorage(
        root=tmp_path / "fresh-mount",
        url_prefix="/static/prototypes",
    )
    run_id = uuid4()

    image_url, _ = await storage.put(
        run_id=run_id, variant_index=3, content=b"png", content_type="image/png"
    )

    expected_path = tmp_path / "fresh-mount" / str(run_id) / "v3.png"
    assert expected_path.exists()
    assert image_url.endswith(f"/{run_id}/v3.png")


async def test_url_prefix_trailing_slash_normalised(tmp_path: Path) -> None:
    """Trailing slashes on the URL prefix don't leak into emitted URLs."""
    storage = LocalFilesystemImageStorage(root=tmp_path, url_prefix="/static/prototypes//")
    run_id = uuid4()
    url, _ = await storage.put(
        run_id=run_id, variant_index=1, content=b"x", content_type="image/png"
    )
    assert "//" not in url[len("https://example.com") :]
    assert url == f"/static/prototypes/{run_id}/v1.png"
