"""Nightly GitNexus job: off by default, indexes when the flag is on."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

from neura.config import get_settings
from neura.github.repos_enumerator import AppAccessibleRepo
from neura.queue.jobs import gitnexus_nightly as nightly
from neura.queue.worker import process_gitnexus_nightly


async def test_gitnexus_nightly_disabled_by_default(settings: object) -> None:
    get_settings.cache_clear()
    out = await process_gitnexus_nightly({})
    assert out["status"] == "disabled"


async def test_gitnexus_nightly_unavailable_without_db(
    settings: object, monkeypatch: Any, tmp_path: Path
) -> None:
    monkeypatch.setenv("GITNEXUS_NIGHTLY_ENABLED", "true")
    monkeypatch.setenv("GITNEXUS_INDEX_ROOT", str(tmp_path))
    get_settings.cache_clear()
    out = await process_gitnexus_nightly({})
    assert out == {"status": "unavailable", "reason": "db_pool_missing"}


async def test_gitnexus_nightly_unavailable_without_git(
    settings: object, monkeypatch: Any, tmp_path: Path
) -> None:
    monkeypatch.setenv("GITNEXUS_NIGHTLY_ENABLED", "true")
    monkeypatch.setenv("GITNEXUS_INDEX_ROOT", str(tmp_path))
    monkeypatch.setattr(nightly.shutil, "which", lambda _name: None)
    get_settings.cache_clear()
    out = await process_gitnexus_nightly({"db_pool": object()})
    assert out == {"status": "unavailable", "reason": "git_missing"}


async def test_gitnexus_nightly_indexes_and_upserts(
    settings: object, monkeypatch: Any, tmp_path: Path
) -> None:
    monkeypatch.setenv("GITNEXUS_NIGHTLY_ENABLED", "true")
    monkeypatch.setenv("GITNEXUS_INDEX_ROOT", str(tmp_path))
    monkeypatch.setattr(nightly.shutil, "which", lambda name: f"/usr/bin/{name}" if name else None)
    repo = AppAccessibleRepo(
        repo_full_name="abhirupghosh/neura",
        html_url="https://github.com/abhirupghosh/neura",
        description=None,
        installation_id=42,
    )
    snap = AsyncMock()
    snap.get = AsyncMock(return_value=None)
    snap.upsert = AsyncMock(return_value={})

    async def _enumerate(**_: Any) -> list[AppAccessibleRepo]:
        return [repo]

    async def _token(_installation_id: int) -> str:
        return "ghs_test_token"

    async def _clone(**kwargs: Any) -> str:
        dest = kwargs["dest"]
        dest.mkdir(parents=True, exist_ok=True)
        return "abc123"

    async def _index_one(**kwargs: Any) -> dict[str, Any]:
        return {
            "last_commit": kwargs["last_commit"],
            "stats": {"nodes": 10, "communities": 2},
            "clusters": [{"name": "auth", "size": 4}],
            "processes": [{"name": "login"}],
        }

    monkeypatch.setattr(
        "neura.github.repos_enumerator.enumerate_app_accessible_repos",
        _enumerate,
    )
    monkeypatch.setattr("neura.github.app_auth.get_installation_token", _token)
    monkeypatch.setattr(nightly, "sync_clone", _clone)
    monkeypatch.setattr(nightly, "_index_one", _index_one)
    get_settings.cache_clear()

    out = await process_gitnexus_nightly({"db_pool": object(), "gitnexus_snapshot_repo": snap})
    assert out["status"] == "completed"
    assert out["indexed"] == 1
    assert out["skipped"] == 0
    assert out["failed"] == []
    snap.upsert.assert_awaited_once()
    kwargs = snap.upsert.await_args.kwargs
    assert kwargs["repo_full_name"] == "abhirupghosh/neura"
    assert kwargs["last_commit"] == "abc123"
    assert kwargs["clusters"][0]["name"] == "auth"


async def test_gitnexus_nightly_skips_current_commit(
    settings: object, monkeypatch: Any, tmp_path: Path
) -> None:
    monkeypatch.setenv("GITNEXUS_NIGHTLY_ENABLED", "true")
    monkeypatch.setenv("GITNEXUS_INDEX_ROOT", str(tmp_path))
    monkeypatch.setattr(nightly.shutil, "which", lambda name: f"/usr/bin/{name}" if name else None)
    repo = AppAccessibleRepo(
        repo_full_name="abhirupghosh/neura",
        html_url=None,
        description=None,
        installation_id=7,
    )
    snap = AsyncMock()
    snap.get = AsyncMock(return_value={"last_commit": "abc123"})
    snap.upsert = AsyncMock()
    indexed = AsyncMock()

    async def _enumerate(**_: Any) -> list[AppAccessibleRepo]:
        return [repo]

    monkeypatch.setattr(
        "neura.github.repos_enumerator.enumerate_app_accessible_repos",
        _enumerate,
    )
    monkeypatch.setattr(
        "neura.github.app_auth.get_installation_token",
        AsyncMock(return_value="tok"),
    )
    monkeypatch.setattr(nightly, "sync_clone", AsyncMock(return_value="abc123"))
    monkeypatch.setattr(nightly, "_index_one", indexed)
    get_settings.cache_clear()

    out = await process_gitnexus_nightly({"db_pool": object(), "gitnexus_snapshot_repo": snap})
    assert out["status"] == "completed"
    assert out["skipped"] == 1
    assert out["indexed"] == 0
    indexed.assert_not_awaited()
    snap.upsert.assert_not_awaited()


async def test_gitnexus_nightly_continues_after_repo_failure(
    settings: object, monkeypatch: Any, tmp_path: Path
) -> None:
    monkeypatch.setenv("GITNEXUS_NIGHTLY_ENABLED", "true")
    monkeypatch.setenv("GITNEXUS_INDEX_ROOT", str(tmp_path))
    monkeypatch.setattr(nightly.shutil, "which", lambda name: f"/usr/bin/{name}" if name else None)
    bad = AppAccessibleRepo("nope/broken", None, None, 1)
    good = AppAccessibleRepo("abhirupghosh/ok", None, None, 2)
    snap = AsyncMock()
    snap.get = AsyncMock(return_value=None)
    snap.upsert = AsyncMock(return_value={})

    async def _enumerate(**_: Any) -> list[AppAccessibleRepo]:
        return [bad, good]

    async def _clone(**kwargs: Any) -> str:
        if kwargs["name"] == "broken":
            raise RuntimeError("clone denied")
        kwargs["dest"].mkdir(parents=True, exist_ok=True)
        return "def456"

    async def _index_one(**kwargs: Any) -> dict[str, Any]:
        return {
            "last_commit": kwargs["last_commit"],
            "stats": {"nodes": 1},
            "clusters": [],
            "processes": [],
        }

    monkeypatch.setattr(
        "neura.github.repos_enumerator.enumerate_app_accessible_repos",
        _enumerate,
    )
    monkeypatch.setattr(
        "neura.github.app_auth.get_installation_token",
        AsyncMock(return_value="tok"),
    )
    monkeypatch.setattr(nightly, "sync_clone", _clone)
    monkeypatch.setattr(nightly, "_index_one", _index_one)
    get_settings.cache_clear()

    out = await process_gitnexus_nightly({"db_pool": object(), "gitnexus_snapshot_repo": snap})
    assert out["indexed"] == 1
    assert len(out["failed"]) == 1
    assert out["failed"][0]["repo"] == "nope/broken"


def test_stats_and_cypher_parsers() -> None:
    assert nightly._stats_from_meta({"stats": {"nodes": 3, "communities": 2, "x": "no"}}) == {
        "nodes": 3,
        "communities": 2,
    }
    rows = nightly._rows_from_cypher([{"name": "auth", "size": 4}, ["other", 1]])
    labels = nightly._label_rows(rows, cap=80, size_key="size")
    assert labels == [{"name": "auth", "size": 4}, {"name": "other", "size": 1}]
    assert nightly._rows_from_cypher({"error": "nope"}) == []
    assert nightly._parse_json_blob('noise\n{"ok": true}\n') == {"ok": True}
