"""Unit tests for sticky evidence comments and PR-open bind."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from neura.github.client import GitHubAPIError
from neura.workbench import github_evidence_comment as gec


def test_render_comment_includes_player_and_companion() -> None:
    body = gec.render_evidence_comment(
        repo="acme/widgets",
        target_kind="github_pr",
        number=12,
        items=[{"id": "abc", "title": "Auth flow", "filename": "a.webm"}],
    )
    assert "<!-- neura-evidence:acme/widgets:pr:12 -->" in body
    assert "/evidence/abc" in body
    assert "/pr/r/acme/widgets/12#evidence-abc" in body


def test_render_issue_comment_omits_companion() -> None:
    body = gec.render_evidence_comment(
        repo="acme/widgets",
        target_kind="github_issue",
        number=9,
        items=[{"id": "abc", "filename": "a.webm"}],
    )
    assert "neura-evidence:acme/widgets:issue:9" in body
    assert "PR Companion" not in body


@pytest.mark.asyncio
async def test_refresh_updates_existing_comment(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Client:
        def __init__(self) -> None:
            self.patched: list[tuple[int, str]] = []

        async def update_issue_comment(
            self, owner: str, repo: str, comment_id: int, body: str
        ) -> dict[str, object]:
            self.patched.append((comment_id, body))
            return {"id": comment_id, "html_url": "https://github.com/x"}

        async def post_issue_comment(self, *_a: object, **_k: object) -> dict[str, object]:
            raise AssertionError("should update, not create")

    client = _Client()

    class _Repo:
        async def list(self, **_kwargs: object) -> tuple[list[object], int]:
            row = SimpleNamespace(
                model_dump=lambda mode="json": {
                    "id": "e1",
                    "title": "clip",
                    "filename": "c.webm",
                }
            )
            return [row], 1

    async def _pool() -> object:
        return object()

    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "EvidenceRepo", lambda _p: _Repo())

    async def _get_row(*_a: object, **_k: object) -> dict[str, str]:
        return {"github_comment_id": "99"}

    async def _upsert(*_a: object, **_k: object) -> None:
        return None

    monkeypatch.setattr(gec, "_get_comment_row", _get_row)
    monkeypatch.setattr(gec, "_upsert_comment_row", _upsert)

    result = await gec.refresh_sticky_comment(
        repo="acme/widgets",
        target_kind="github_pr",
        number=3,
        client=client,  # type: ignore[arg-type]
    )
    assert result["status"] == "updated"
    assert client.patched[0][0] == 99


@pytest.mark.asyncio
async def test_refresh_recreates_on_404(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Client:
        async def update_issue_comment(self, *_a: object, **_k: object) -> dict[str, object]:
            raise GitHubAPIError(404, "gone")

        async def post_issue_comment(self, *_a: object, **_k: object) -> dict[str, object]:
            return {"id": 7, "html_url": "https://github.com/x"}

    class _Repo:
        async def list(self, **_kwargs: object) -> tuple[list[object], int]:
            return [], 0

    async def _pool() -> object:
        return object()

    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "EvidenceRepo", lambda _p: _Repo())

    async def _get_row(*_a: object, **_k: object) -> dict[str, str]:
        return {"github_comment_id": "1"}

    async def _upsert(*_a: object, **_k: object) -> None:
        return None

    monkeypatch.setattr(gec, "_get_comment_row", _get_row)
    monkeypatch.setattr(gec, "_upsert_comment_row", _upsert)

    result = await gec.refresh_sticky_comment(
        repo="acme/widgets",
        target_kind="github_pr",
        number=3,
        client=_Client(),  # type: ignore[arg-type]
    )
    assert result["status"] == "created"
    assert result["comment_id"] == 7


@pytest.mark.asyncio
async def test_refresh_missing_app_does_not_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Repo:
        async def list(self, **_kwargs: object) -> tuple[list[object], int]:
            return [], 0

    async def _pool() -> object:
        return object()

    async def _no_client(_owner: str) -> None:
        return None

    stored: list[str] = []

    async def _err(*_a: object, **kwargs: object) -> None:
        stored.append(str(kwargs.get("error")))

    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "EvidenceRepo", lambda _p: _Repo())
    monkeypatch.setattr(gec, "resolve_github_client_for_repo", _no_client)
    monkeypatch.setattr(gec, "_store_comment_error", _err)

    result = await gec.refresh_sticky_comment(
        repo="acme/widgets", target_kind="github_issue", number=4
    )
    assert result["status"] == "skipped"
    assert stored == ["github_app_not_installed"]


@pytest.mark.asyncio
async def test_bind_branch_attaches_pr(monkeypatch: pytest.MonkeyPatch) -> None:
    attached: list[tuple[str, int]] = []

    class _Repo:
        async def list_ids_for_branch(self, *, repo: str, branch: str) -> list[str]:
            assert repo == "acme/widgets"
            assert branch == "feat/x"
            return ["e1", "e2"]

        async def attach_link(self, evidence_id: str, **kwargs: object) -> None:
            attached.append((evidence_id, int(kwargs["pr_number"])))  # type: ignore[arg-type]

    async def _pool() -> object:
        return object()

    refreshed: list[int] = []

    async def _refresh(**kwargs: object) -> dict[str, object]:
        refreshed.append(int(kwargs["number"]))  # type: ignore[arg-type]
        return {"status": "updated"}

    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "EvidenceRepo", lambda _p: _Repo())
    monkeypatch.setattr(gec, "refresh_sticky_comment", _refresh)

    result = await gec.bind_branch_to_pr(repo="acme/widgets", branch="feat/x", pr_number=88)
    assert result["bound"] == 2
    assert attached == [("e1", 88), ("e2", 88)]
    assert refreshed == [88]


def _pr_event(
    *,
    action: str = "opened",
    repo: str = "acme/widgets",
    branch: str = "feat/x",
    number: int = 12,
    source: str = "github",
    event_type: str = "pull_request",
) -> SimpleNamespace:
    return SimpleNamespace(
        source=source,
        event_type=event_type,
        payload={
            "raw_event": {
                "action": action,
                "pull_request": {"number": number, "head": {"ref": branch}},
                "repository": {"full_name": repo},
            }
        },
    )


@pytest.mark.asyncio
async def test_process_pr_opened_binds_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[dict[str, object]] = []

    async def _bind(**kwargs: object) -> dict[str, object]:
        called.append(kwargs)
        return {"status": "ok", "bound": 1}

    monkeypatch.setattr(gec, "bind_branch_to_pr", _bind)
    result = await gec.process_pr_opened_evidence_bind(_pr_event())
    assert result["bound"] == 1
    assert called == [{"repo": "acme/widgets", "branch": "feat/x", "pr_number": 12}]


@pytest.mark.asyncio
async def test_process_pr_opened_skips_closed() -> None:
    result = await gec.process_pr_opened_evidence_bind(_pr_event(action="closed"))
    assert result == {"status": "skipped", "reason": "action"}


@pytest.mark.asyncio
async def test_process_pr_opened_skips_non_github() -> None:
    result = await gec.process_pr_opened_evidence_bind(_pr_event(source="linear"))
    assert result == {"status": "skipped", "reason": "source"}


@pytest.mark.asyncio
async def test_bind_without_branch_evidence_posts_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Repo:
        async def list_ids_for_branch(self, *, repo: str, branch: str) -> list[str]:
            del repo, branch
            return []

        async def attach_link(self, *_a: object, **_k: object) -> None:
            raise AssertionError("no attach when branch has no evidence")

    async def _pool() -> object:
        return object()

    async def _refresh(**_k: object) -> dict[str, object]:
        raise AssertionError("branch-only must not post a GitHub comment")

    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "EvidenceRepo", lambda _p: _Repo())
    monkeypatch.setattr(gec, "refresh_sticky_comment", _refresh)

    result = await gec.bind_branch_to_pr(repo="acme/widgets", branch="feat/x", pr_number=88)
    assert result == {"status": "ok", "bound": 0}


@pytest.mark.asyncio
async def test_refresh_recovers_comment_from_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Client:
        def __init__(self) -> None:
            self.patched: list[int] = []

        async def get_issue_comments(
            self, owner: str, repo: str, number: int, **_k: object
        ) -> SimpleNamespace:
            del owner, repo, number
            body = gec.evidence_comment_marker(
                repo="acme/widgets", target_kind="github_pr", number=3
            )
            return SimpleNamespace(items=[{"id": 55, "body": body, "html_url": "https://x"}])

        async def update_issue_comment(
            self, owner: str, repo: str, comment_id: int, body: str
        ) -> dict[str, object]:
            del owner, repo, body
            self.patched.append(comment_id)
            return {"id": comment_id, "html_url": "https://x"}

        async def post_issue_comment(self, *_a: object, **_k: object) -> dict[str, object]:
            raise AssertionError("marker recovery must update, not create")

    client = _Client()

    class _Repo:
        async def list(self, **_kwargs: object) -> tuple[list[object], int]:
            return [], 0

    async def _pool() -> object:
        return object()

    async def _get_row(*_a: object, **_k: object) -> None:
        return None

    upserts: list[dict[str, object]] = []

    async def _upsert(*_a: object, **kwargs: object) -> None:
        upserts.append(kwargs)

    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "EvidenceRepo", lambda _p: _Repo())
    monkeypatch.setattr(gec, "_get_comment_row", _get_row)
    monkeypatch.setattr(gec, "_upsert_comment_row", _upsert)

    result = await gec.refresh_sticky_comment(
        repo="acme/widgets",
        target_kind="github_pr",
        number=3,
        client=client,  # type: ignore[arg-type]
    )
    assert result["status"] == "updated"
    assert client.patched == [55]
    assert upserts[0]["github_comment_id"] == "55"


@pytest.mark.asyncio
async def test_refresh_fail_open_preserves_comment_id(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Client:
        async def update_issue_comment(self, *_a: object, **_k: object) -> dict[str, object]:
            raise GitHubAPIError(500, "boom")

        async def post_issue_comment(self, *_a: object, **_k: object) -> dict[str, object]:
            raise AssertionError("must not create after a 500")

    class _Repo:
        async def list(self, **_kwargs: object) -> tuple[list[object], int]:
            return [], 0

    async def _pool() -> object:
        return object()

    async def _get_row(*_a: object, **_k: object) -> dict[str, str]:
        return {"github_comment_id": "42", "html_url": "https://github.com/x"}

    stored: list[dict[str, object]] = []

    async def _err(*_a: object, **kwargs: object) -> None:
        stored.append(kwargs)

    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "EvidenceRepo", lambda _p: _Repo())
    monkeypatch.setattr(gec, "_get_comment_row", _get_row)
    monkeypatch.setattr(gec, "_store_comment_error", _err)

    result = await gec.refresh_sticky_comment(
        repo="acme/widgets",
        target_kind="github_pr",
        number=3,
        client=_Client(),  # type: ignore[arg-type]
    )
    assert result["status"] == "failed"
    assert "boom" in str(result["error"])
    assert "boom" in str(stored[-1]["error"])


@pytest.mark.asyncio
async def test_bind_enqueues_retry_when_comment_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Repo:
        async def list_ids_for_branch(self, *, repo: str, branch: str) -> list[str]:
            del repo, branch
            return ["e1"]

        async def attach_link(self, *_a: object, **_k: object) -> None:
            return None

    retries: list[dict[str, object]] = []

    async def _refresh(**_k: object) -> dict[str, object]:
        return {"status": "failed", "error": "github down"}

    async def _enqueue(**kwargs: object) -> None:
        retries.append(kwargs)

    async def _pool() -> object:
        return object()

    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "EvidenceRepo", lambda _p: _Repo())
    monkeypatch.setattr(gec, "refresh_sticky_comment", _refresh)
    monkeypatch.setattr(gec, "_enqueue_comment_retry", _enqueue)

    result = await gec.bind_branch_to_pr(repo="acme/widgets", branch="feat/x", pr_number=88)
    assert result["bound"] == 1
    assert retries == [{"repo": "acme/widgets", "target_kind": "github_pr", "number": 88}]


@pytest.mark.asyncio
async def test_retry_job_raises_on_failed_so_arq_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _refresh(**_k: object) -> dict[str, object]:
        return {"status": "failed", "error": "github down"}

    monkeypatch.setattr(gec, "refresh_sticky_comment", _refresh)
    with pytest.raises(RuntimeError, match="github down"):
        await gec.process_evidence_github_comment(
            {}, repo="acme/widgets", target_kind="github_pr", number=3
        )


@pytest.mark.asyncio
async def test_retry_job_does_not_raise_on_skip(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _refresh(**_k: object) -> dict[str, object]:
        return {"status": "skipped", "reason": "github_app_not_installed"}

    monkeypatch.setattr(gec, "refresh_sticky_comment", _refresh)
    result = await gec.process_evidence_github_comment(
        {}, repo="acme/widgets", target_kind="github_issue", number=4
    )
    assert result["status"] == "skipped"


@pytest.mark.asyncio
async def test_branch_only_does_not_enqueue_comment(monkeypatch: pytest.MonkeyPatch) -> None:
    from neura.workbench import workbench_mcp as wm

    called: list[tuple[tuple[object, ...], dict[str, object]]] = []

    async def _enq(*args: object, **kwargs: object) -> str:
        called.append((args, kwargs))
        return "job-1"

    monkeypatch.setattr(wm, "_enqueue_best_effort", _enq)
    await wm._maybe_refresh_comment(
        kind="github_branch", repo="acme/widgets", pr_number=None, issue_number=None
    )
    assert called == []
    await wm._maybe_refresh_comment(
        kind="github_pr", repo="acme/widgets", pr_number=9, issue_number=None
    )
    assert called[0][0] == ("process_evidence_github_comment",)
    assert called[0][1]["target_kind"] == "github_pr"
    assert called[0][1]["number"] == 9
    assert "job_id" not in called[0][1]


@pytest.mark.asyncio
async def test_store_comment_error_does_not_write_empty_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    upserts: list[dict[str, object]] = []

    async def _run(*_a: object, **_k: object) -> str:
        return "UPDATE 0"

    async def _upsert(*_a: object, **kwargs: object) -> None:
        upserts.append(kwargs)

    monkeypatch.setattr(gec, "_run_on_conn", _run)
    monkeypatch.setattr(gec, "_upsert_comment_row", _upsert)
    await gec._store_comment_error(
        object(), repo="acme/widgets", target_kind="github_pr", number=3, error="boom"
    )
    assert upserts[0]["github_comment_id"] is None
    assert upserts[0]["last_error"] == "boom"


@pytest.mark.asyncio
async def test_marker_search_truncated_does_not_create(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Client:
        async def get_issue_comments(self, *_a: object, **_k: object) -> SimpleNamespace:
            return SimpleNamespace(items=[{"id": 1, "body": "unrelated"}], has_more=True)

        async def post_issue_comment(self, *_a: object, **_k: object) -> dict[str, object]:
            raise AssertionError("truncated marker search must not POST")

        async def update_issue_comment(self, *_a: object, **_k: object) -> dict[str, object]:
            raise AssertionError("truncated marker search must not PATCH")

    class _Repo:
        async def list(self, **_kwargs: object) -> tuple[list[object], int]:
            return [], 0

    stored: list[str] = []

    async def _pool() -> object:
        return object()

    async def _get_row(*_a: object, **_k: object) -> None:
        return None

    async def _err(*_a: object, **kwargs: object) -> None:
        stored.append(str(kwargs.get("error")))

    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "EvidenceRepo", lambda _p: _Repo())
    monkeypatch.setattr(gec, "_get_comment_row", _get_row)
    monkeypatch.setattr(gec, "_store_comment_error", _err)

    result = await gec.refresh_sticky_comment(
        repo="acme/widgets",
        target_kind="github_pr",
        number=3,
        client=_Client(),  # type: ignore[arg-type]
    )
    assert result["status"] == "failed"
    assert stored == ["marker_search_truncated"]


@pytest.mark.asyncio
async def test_enqueue_retry_stores_error_when_redis_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Queue:
        async def enqueue_job(self, *_a: object, **_k: object) -> None:
            raise RuntimeError("redis down")

    stored: list[str] = []

    async def _pool() -> object:
        return object()

    async def _err(*_a: object, **kwargs: object) -> None:
        stored.append(str(kwargs.get("error")))

    monkeypatch.setattr("neura.queue.manager.QueueManager", lambda: _Queue())
    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "_store_comment_error", _err)
    await gec._enqueue_comment_retry(repo="acme/widgets", target_kind="github_pr", number=3)
    assert stored and stored[0].startswith("enqueue_failed:")


@pytest.mark.asyncio
async def test_enqueue_retry_treats_none_job_as_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Queue:
        async def enqueue_job(self, *_a: object, **_k: object) -> None:
            return None

    stored: list[str] = []

    async def _pool() -> object:
        return object()

    async def _err(*_a: object, **kwargs: object) -> None:
        stored.append(str(kwargs.get("error")))

    monkeypatch.setattr("neura.queue.manager.QueueManager", lambda: _Queue())
    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "_store_comment_error", _err)
    await gec._enqueue_comment_retry(repo="acme/widgets", target_kind="github_pr", number=3)
    assert stored and "enqueue_not_accepted" in stored[0]


@pytest.mark.asyncio
async def test_upsert_null_comment_id_does_not_clobber(pg_pool: object) -> None:
    await gec._upsert_comment_row(
        pg_pool,
        repo="acme/widgets",
        target_kind="github_pr",
        number=3,
        github_comment_id="99",
        html_url="https://github.com/x",
        last_error=None,
    )
    await gec._store_comment_error(
        pg_pool,
        repo="acme/widgets",
        target_kind="github_pr",
        number=3,
        error="github down",
    )
    row = await gec._get_comment_row(
        pg_pool, repo="acme/widgets", target_kind="github_pr", number=3
    )
    assert row is not None
    assert row["github_comment_id"] == "99"
    assert row["html_url"] == "https://github.com/x"
    assert row["last_error"] == "github down"


def test_comment_lock_sql_uses_int4_hashtext() -> None:
    import inspect

    src = inspect.getsource(gec._comment_lock)
    assert "SELECT pg_advisory_lock(hashtext($1), hashtext($2))" in src
    assert "SELECT pg_advisory_unlock(hashtext($1), hashtext($2))" in src
    assert "pg_advisory_lock(hashtextextended" not in src
    assert "pg_advisory_unlock(hashtextextended" not in src


@pytest.mark.asyncio
async def test_comment_lock_roundtrip_on_live_postgres(pg_pool: object) -> None:
    async with gec._comment_lock(
        pg_pool, repo="acme/widgets", target_kind="github_pr", number=3
    ) as conn:
        assert conn is not None
        val = await conn.fetchval("SELECT 1")
        assert val == 1


@pytest.mark.asyncio
async def test_first_create_refresh_posts_once_under_lock(
    pg_pool: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    posts: list[int] = []

    class _Client:
        async def get_issue_comments(self, *_a: object, **_k: object) -> SimpleNamespace:
            return SimpleNamespace(items=[], has_more=False)

        async def post_issue_comment(self, *_a: object, **_k: object) -> dict[str, object]:
            posts.append(len(posts) + 1)
            await asyncio.sleep(0.05)
            return {"id": 77, "html_url": "https://github.com/x"}

        async def update_issue_comment(
            self, owner: str, repo: str, comment_id: int, body: str
        ) -> dict[str, object]:
            del owner, repo, body
            return {"id": comment_id, "html_url": "https://github.com/x"}

    class _Repo:
        async def list(self, **_kwargs: object) -> tuple[list[object], int]:
            return [], 0

    async def _pool() -> object:
        return pg_pool

    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "EvidenceRepo", lambda _p: _Repo())

    client = _Client()
    first, second = await asyncio.gather(
        gec.refresh_sticky_comment(
            repo="acme/widgets",
            target_kind="github_pr",
            number=3,
            client=client,  # type: ignore[arg-type]
        ),
        gec.refresh_sticky_comment(
            repo="acme/widgets",
            target_kind="github_pr",
            number=3,
            client=client,  # type: ignore[arg-type]
        ),
    )
    assert posts == [1]
    statuses = {first["status"], second["status"]}
    assert "created" in statuses
    assert statuses <= {"created", "updated"}


class _Item:
    def __init__(self, payload: dict[str, object]) -> None:
        self._payload = payload

    def model_dump(self, mode: str = "json") -> dict[str, object]:
        del mode
        return self._payload


@pytest.mark.asyncio
async def test_interleaved_refresh_writes_latest_body(
    pg_pool: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    items_state: list[list[dict[str, object]]] = [
        [{"id": "e1", "title": "first", "filename": "a.webm"}]
    ]
    posts: list[str] = []
    patches: list[str] = []
    first_in = asyncio.Event()
    release = asyncio.Event()

    class _Client:
        async def get_issue_comments(self, *_a: object, **_k: object) -> SimpleNamespace:
            return SimpleNamespace(items=[], has_more=False)

        async def post_issue_comment(
            self, owner: str, repo: str, number: int, body: str
        ) -> dict[str, object]:
            del owner, repo, number
            posts.append(body)
            first_in.set()
            await release.wait()
            return {"id": 11, "html_url": "https://github.com/x"}

        async def update_issue_comment(
            self, owner: str, repo: str, comment_id: int, body: str
        ) -> dict[str, object]:
            del owner, repo, comment_id
            patches.append(body)
            return {"id": 11, "html_url": "https://github.com/x"}

    class _Repo:
        async def list(self, **_kwargs: object) -> tuple[list[object], int]:
            rows = [_Item(item) for item in items_state[0]]
            return rows, len(rows)

    async def _pool() -> object:
        return pg_pool

    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "EvidenceRepo", lambda _p: _Repo())

    client = _Client()
    first_task = asyncio.create_task(
        gec.refresh_sticky_comment(
            repo="acme/widgets",
            target_kind="github_pr",
            number=3,
            client=client,  # type: ignore[arg-type]
        )
    )
    await first_in.wait()
    items_state[0] = [
        {"id": "e1", "title": "first", "filename": "a.webm"},
        {"id": "e2", "title": "second", "filename": "b.webm"},
    ]
    second_task = asyncio.create_task(
        gec.refresh_sticky_comment(
            repo="acme/widgets",
            target_kind="github_pr",
            number=3,
            client=client,  # type: ignore[arg-type]
        )
    )
    await asyncio.sleep(0.05)
    release.set()
    first, second = await asyncio.gather(first_task, second_task)
    assert first["status"] == "created"
    assert second["status"] == "updated"
    assert len(posts) == 1
    assert any("e2" in body for body in patches)
    last_body = patches[-1]
    assert "/evidence/e1" in last_body
    assert "/evidence/e2" in last_body


@pytest.mark.asyncio
async def test_post_upsert_error_does_not_create_second_comment(
    pg_pool: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    posts: list[int] = []
    patches: list[int] = []
    marker = gec.evidence_comment_marker(repo="acme/widgets", target_kind="github_pr", number=3)

    class _Client:
        async def get_issue_comments(self, *_a: object, **_k: object) -> SimpleNamespace:
            if posts:
                return SimpleNamespace(
                    items=[{"id": 77, "body": marker, "html_url": "https://x"}],
                    has_more=False,
                )
            return SimpleNamespace(items=[], has_more=False)

        async def post_issue_comment(self, *_a: object, **_k: object) -> dict[str, object]:
            posts.append(1)
            return {"id": 77, "html_url": "https://github.com/x"}

        async def update_issue_comment(
            self, owner: str, repo: str, comment_id: int, body: str
        ) -> dict[str, object]:
            del owner, repo, body
            patches.append(comment_id)
            return {"id": comment_id, "html_url": "https://github.com/x"}

    class _Repo:
        async def list(self, **_kwargs: object) -> tuple[list[object], int]:
            return [], 0

    upserts = 0
    real_upsert = gec._upsert_comment_row

    async def _upsert(*args: object, **kwargs: object) -> None:
        nonlocal upserts
        upserts += 1
        if upserts == 1:
            raise RuntimeError("db down")
        await real_upsert(*args, **kwargs)

    async def _pool() -> object:
        return pg_pool

    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "EvidenceRepo", lambda _p: _Repo())
    monkeypatch.setattr(gec, "_upsert_comment_row", _upsert)

    first = await gec.refresh_sticky_comment(
        repo="acme/widgets",
        target_kind="github_pr",
        number=3,
        client=_Client(),  # type: ignore[arg-type]
    )
    assert first["status"] == "failed"
    second = await gec.refresh_sticky_comment(
        repo="acme/widgets",
        target_kind="github_pr",
        number=3,
        client=_Client(),  # type: ignore[arg-type]
    )
    assert second["status"] == "updated"
    assert posts == [1]
    assert patches == [77]


@pytest.mark.asyncio
async def test_maybe_refresh_falls_back_to_inline_when_enqueue_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.workbench import workbench_mcp as wm

    refreshed: list[dict[str, object]] = []

    async def _enq(*_a: object, **_k: object) -> None:
        return None

    async def _refresh(**kwargs: object) -> dict[str, object]:
        refreshed.append(kwargs)
        return {"status": "updated"}

    monkeypatch.setattr(wm, "_enqueue_best_effort", _enq)
    monkeypatch.setattr(
        "neura.workbench.github_evidence_comment.refresh_sticky_comment",
        _refresh,
    )
    await wm._maybe_refresh_comment(
        kind="github_pr", repo="acme/widgets", pr_number=9, issue_number=None
    )
    assert refreshed == [{"repo": "acme/widgets", "target_kind": "github_pr", "number": 9}]


@pytest.mark.asyncio
async def test_sweep_reenqueues_last_error_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    retries: list[dict[str, object]] = []

    class _Conn:
        async def fetch(self, *_a: object, **_k: object) -> list[dict[str, object]]:
            return [
                {
                    "repo": "acme/widgets",
                    "target_kind": "github_pr",
                    "pr_number": 9,
                    "issue_number": None,
                }
            ]

    class _Pool:
        def acquire(self) -> object:
            return self

        async def __aenter__(self) -> _Conn:
            return _Conn()

        async def __aexit__(self, *_a: object) -> None:
            return None

    async def _pool() -> object:
        return _Pool()

    async def _enqueue(**kwargs: object) -> None:
        retries.append(kwargs)

    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "_enqueue_comment_retry", _enqueue)
    result = await gec.sweep_failed_github_comments({})
    assert result["status"] == "ok"
    assert result["enqueued"] == 1
    assert retries == [{"repo": "acme/widgets", "target_kind": "github_pr", "number": 9}]
