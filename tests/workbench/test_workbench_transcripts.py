"""Unit tests for workbench artifact + transcript helpers (no Postgres)."""

from __future__ import annotations

import contextlib
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from neura.server import mcp_auth
from neura.workbench.workbench_mcp import (
    _build_mcp,
    _child_session,
    _resolve_artifact_project,
    _transcript_url,
)


@pytest.fixture(autouse=True)
def _settings_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from neura.config import get_settings

    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "https://neura.abhirupghosh.com")
    monkeypatch.setenv("PUBLIC_DOCS_BASE_URL", "https://share.neura.abhirupghosh.com")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_tool_names_include_artifact_and_transcript_search() -> None:
    names = {t.name for t in _build_mcp()._tool_manager.list_tools()}
    assert {
        "publish_artifact",
        "list_artifacts",
        "get_artifact",
        "search_transcripts",
    } <= names


def test_transcript_url_uses_agents_path_for_child_sessions() -> None:
    assert _child_session("spawned_subagent", None) is True
    assert _child_session("human_root", None) is False
    assert _child_session("human_root", "parent-ext") is True
    url = _transcript_url("sess-1", kind="spawned_subagent", parent_external_id=None)
    assert url.endswith("/transcripts/agents/sess-1")
    root = _transcript_url("sess-2", kind="human_root", parent_external_id=None)
    assert root.endswith("/transcripts/sess-2")


# ---------------------------------------------------------------------------
# Fakes for hosted-HTML artifacts (same store as /mcp/docs)
# ---------------------------------------------------------------------------


class _FakeDbPool:
    pool = object()

    def __init__(self, rows: list[dict] | None = None) -> None:
        self._rows = rows or []
        self.calls: list[tuple[str, tuple]] = []

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        self.calls.append((query, args))
        return self._rows


class _FakeStored:
    def __init__(self, storage_key: str, size_bytes: int) -> None:
        self.storage_key = storage_key
        self.size_bytes = size_bytes
        self.checksum_sha256 = "sha"


class _FakeStorage:
    def __init__(self) -> None:
        self.uploaded: list[dict[str, Any]] = []

    async def upload(
        self, *, storage_key: str, data: bytes, content_type: str, public: bool
    ) -> _FakeStored:
        self.uploaded.append(
            {
                "storage_key": storage_key,
                "content_type": content_type,
                "public": public,
                "n": len(data),
            }
        )
        return _FakeStored(storage_key, len(data))


class _FakeMemberRepo:
    def __init__(self, role: str | None) -> None:
        self.role = role

    async def get_role(self, project_id: str, user_id: str) -> str | None:
        return self.role


class _FakeDocRepo:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self._seq = 0

    async def create(self, **kw: Any) -> dict[str, Any]:
        self._seq += 1
        doc_id = str(uuid.uuid4())
        row = {"id": doc_id, "share_token": f"tok{self._seq}", "metadata": {}, **kw}
        self.rows[doc_id] = row
        return dict(row)

    async def get(self, doc_id: str) -> dict[str, Any] | None:
        row = self.rows.get(doc_id)
        return dict(row) if row else None

    async def list_for_project(self, project_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.rows.values() if r["project_id"] == project_id]

    async def list_for_owner(
        self,
        owner_user_id: str,
        *,
        query: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        needle = (query or "").strip().lower()
        out = [
            dict(r)
            for r in self.rows.values()
            if r.get("owner_user_id") == owner_user_id
            and (not needle or needle in str(r.get("name") or "").lower())
        ]
        return out[:limit]


class _FakeCtx:
    def __init__(
        self,
        *,
        db_pool: Any,
        storage: Any,
        member_repo: Any,
        events: Any = None,
        session_text: Any = None,
        sessions: Any = None,
        user_repo: Any = None,
        digests: Any = None,
    ) -> None:
        self.db_pool = db_pool
        self.s3_storage = storage
        self.project_member_repo = member_repo
        self.telemetry_event_repo = events
        self.telemetry_session_text_repo = session_text
        self.telemetry_session_repo = sessions
        self.telemetry_session_digest_repo = digests
        self.user_repo = user_repo
        self.redis = None


class _FakeApp:
    def __init__(self, ctx: Any) -> None:
        self.state = type("S", (), {"ctx": ctx})()


@contextlib.contextmanager
def _install_scope(*, auth: dict[str, Any] | None, ctx: Any) -> Iterator[None]:
    scope: dict[str, Any] = {"app": _FakeApp(ctx)}
    if auth is not None:
        scope[mcp_auth.SCOPE_KEY_AUTH] = auth
    token = mcp_auth.current_scope_var.set(scope)
    try:
        yield
    finally:
        with contextlib.suppress(ValueError):
            mcp_auth.current_scope_var.reset(token)


def _user_auth(user_id: str = "user-1") -> dict[str, Any]:
    return {
        "kind": "user",
        "client_id": f"user:{user_id}",
        "user_id": user_id,
        "email": "a@x.ai",
    }


def _ctx(
    *,
    db_rows=None,
    role="editor",
    events=None,
    session_text=None,
    sessions=None,
    user_repo=None,
    digests=None,
) -> _FakeCtx:
    return _FakeCtx(
        digests=digests,
        db_pool=_FakeDbPool(db_rows),
        storage=_FakeStorage(),
        member_repo=_FakeMemberRepo(role),
        events=events,
        session_text=session_text,
        sessions=sessions,
        user_repo=user_repo,
    )


def _tool(mcp: Any, name: str) -> Any:
    for t in mcp._tool_manager.list_tools():
        if t.name == name:
            return t.fn
    raise AssertionError(f"tool not registered: {name}")


@pytest.fixture()
def mcp() -> Any:
    return _build_mcp()


async def test_resolve_artifact_project_uses_explicit_id() -> None:
    ctx = _ctx()
    pid = await _resolve_artifact_project(ctx, project_id="proj-x", repo=None, user_id="user-1")
    assert pid == "proj-x"
    assert ctx.db_pool.calls == []


async def test_resolve_artifact_project_defaults_to_editor_membership() -> None:
    ctx = _ctx(db_rows=[{"project_id": "default-proj"}])
    pid = await _resolve_artifact_project(ctx, project_id=None, repo=None, user_id="user-1")
    assert pid == "default-proj"
    assert ctx.db_pool.calls
    assert ctx.db_pool.calls[0][1] == ("user-1",)


async def test_resolve_artifact_project_errors_when_user_has_no_project() -> None:
    ctx = _ctx(db_rows=[])
    with pytest.raises(mcp_auth.MCPToolError) as exc:
        await _resolve_artifact_project(ctx, project_id=None, repo=None, user_id="user-1")
    assert exc.value.code == "not_found"


async def test_publish_artifact_hosts_html_and_returns_share_url(mcp: Any) -> None:
    fake = _FakeDocRepo()
    ctx = _ctx(role="editor")
    fn = _tool(mcp, "publish_artifact")
    html = "<html><body><h1>hello</h1></body></html>"
    with (
        _install_scope(auth=_user_auth(), ctx=ctx),
        patch(
            "neura.db.repositories.document_repo.DocumentRepository",
            lambda _pool: fake,
        ),
    ):
        result = await fn(name="Hello", content=html, project_id="p")
    assert "error" not in result, result
    assert result["doc_type"] == "html"
    assert result["name"] == "Hello"
    assert result["share_url"].startswith("https://neura.abhirupghosh.com/d/")
    assert ctx.s3_storage.uploaded
    assert ctx.s3_storage.uploaded[0]["content_type"].startswith("text/html")


async def test_publish_artifact_rejects_both_content_forms(mcp: Any) -> None:
    fn = _tool(mcp, "publish_artifact")
    with _install_scope(auth=_user_auth(), ctx=_ctx()):
        result = await fn(
            name="Hello",
            content="<p>x</p>",
            content_base64="PGgxPnk8L2gxPg==",
            project_id="p",
        )
    assert result["error"]["code"] == "invalid_input"


async def test_search_transcripts_rejects_short_query(mcp: Any) -> None:
    fn = _tool(mcp, "search_transcripts")
    with _install_scope(auth=_user_auth(), ctx=_ctx(session_text=AsyncMock())):
        result = await fn(query="x")
    assert result["error"]["code"] == "invalid_input"


async def test_publish_artifact_rejects_empty_name(mcp: Any) -> None:
    fn = _tool(mcp, "publish_artifact")
    with _install_scope(auth=_user_auth(), ctx=_ctx()):
        result = await fn(name="  ", content="<p>x</p>", project_id="p")
    assert result["error"]["code"] == "invalid_input"


async def test_publish_artifact_rejects_non_html_filename(mcp: Any) -> None:
    fn = _tool(mcp, "publish_artifact")
    with _install_scope(auth=_user_auth(), ctx=_ctx()):
        result = await fn(name="logo", content="x", filename="logo.png", project_id="p")
    assert result["error"]["code"] == "invalid_input"


async def test_list_artifacts_returns_owned_docs(mcp: Any) -> None:
    fake = _FakeDocRepo()
    await fake.create(
        project_id="p",
        owner_user_id="user-1",
        name="Hello",
        doc_type="html",
        visibility="project",
    )
    fn = _tool(mcp, "list_artifacts")
    with (
        _install_scope(auth=_user_auth(), ctx=_ctx()),
        patch(
            "neura.db.repositories.document_repo.DocumentRepository",
            lambda _pool: fake,
        ),
    ):
        result = await fn()
    assert result["count"] == 1
    assert result["items"][0]["name"] == "Hello"
    assert "share_url" in result["items"][0]


def test_bootstrap_ctx_survives_inner_app_overwrite() -> None:
    """Mounted MCP Starlette apps replace scope['app']; tools must still see ctx."""
    from neura.server.mcp_auth import SCOPE_KEY_CTX, bootstrap_ctx

    class _Ctx:
        telemetry_event_repo = object()

    class _Root:
        state = type("S", (), {"ctx": _Ctx()})()

    class _Inner:
        state = type("S", (), {})()

    scope: dict[str, Any] = {"app": _Root()}
    token = mcp_auth.current_scope_var.set(scope)
    try:
        assert bootstrap_ctx(scope).telemetry_event_repo is _Ctx.telemetry_event_repo
        scope[SCOPE_KEY_CTX] = scope["app"].state.ctx
        scope["app"] = _Inner()
        assert bootstrap_ctx().telemetry_event_repo is _Ctx.telemetry_event_repo
    finally:
        with contextlib.suppress(ValueError):
            mcp_auth.current_scope_var.reset(token)


def _family_result(*, family: str = "root", child: str = "child") -> Any:
    from neura.db.repositories.telemetry_session_text_repo import (
        FamilyHit,
        FamilyMatch,
        FamilySearchResult,
    )

    t0 = datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    return FamilySearchResult(
        hits=[
            FamilyHit(
                family_root_session_id=family,
                best_rank=0.4,
                match_count=5,
                session_count=2,
                last_match_at=t0,
                matches=[
                    FamilyMatch(
                        session_id=child,
                        seq=12,
                        unit_index=0,
                        speaker="parent_agent",
                        occurred_at=t0,
                        rank=0.4,
                        snippet="inspect the alembic lock",
                        highlights=[(0, 7)],
                        event_id="e12",
                    ),
                    FamilyMatch(
                        session_id=family,
                        seq=3,
                        unit_index=0,
                        speaker="human",
                        occurred_at=t0,
                        rank=0.2,
                        snippet="please inspect this",
                        highlights=[(7, 7)],
                        event_id="e3",
                    ),
                ],
            )
        ],
        total=1,
        scan="complete",
    )


def _sessions_repo() -> AsyncMock:
    sessions = AsyncMock()
    base = {
        "user_id": "user-2",
        "tool": "claude",
        "started_at": None,
        "last_event_at": datetime(2026, 9, 20, 11, 0, tzinfo=UTC),
        "cwd": "/repo",
        "repo_owner": "abhirupghosh",
        "repo_name": "neura",
        "branch": "main",
        "nick": None,
        "first_prompt_preview": "fix the alembic lock",
        "hostname": "dev-mbp",
    }
    sessions.list_summaries_by_ids.return_value = [
        base | {"id": "root", "external_session_id": "ext-root", "kind": "human_root"},
        base
        | {
            "id": "child",
            "external_session_id": "ext-child",
            "kind": "spawned_subagent",
            "parent_external_id": "ext-root",
        },
    ]
    return sessions


def _users() -> AsyncMock:
    users = AsyncMock()
    rows = [
        {"id": "user-1", "name": "Abhirup", "email": "abhirup@x.ai"},
        {"id": "user-2", "name": "Jordan", "email": "jordan@x.ai"},
    ]
    users.list_active_profiles.return_value = rows
    users.list_profiles.return_value = rows
    users.list_all_profiles.return_value = [
        *({**row, "is_active": True} for row in rows),
        # Deactivated, and named only by the email local-part search falls back to.
        {"id": "user-9", "name": "", "email": "former@x.ai", "is_active": False},
        {"id": "user-7", "name": "Sam", "email": "sam.a@x.ai", "is_active": True},
        {"id": "user-8", "name": "Sam", "email": "sam.b@x.ai", "is_active": True},
        # Same name, one deactivated: the active one is meant.
        {"id": "user-5", "name": "Robin", "email": "robin.old@x.ai", "is_active": False},
        {"id": "user-6", "name": "Robin", "email": "robin@x.ai", "is_active": True},
    ]
    return users


async def test_search_transcripts_returns_family_hits_with_urls(mcp: Any) -> None:
    text = AsyncMock()
    text.search_families.return_value = _family_result()
    fn = _tool(mcp, "search_transcripts")
    ctx = _ctx(session_text=text, sessions=_sessions_repo(), user_repo=_users())
    with _install_scope(auth=_user_auth(), ctx=ctx):
        result = await fn(query="inspect")
    assert "error" not in result, result
    (hit,) = result["hits"]
    assert hit["family_root_session_id"] == "root"
    assert hit["title"] == "fix the alembic lock"
    assert hit["owner"] == "Jordan"
    assert hit["repo"] == "abhirupghosh/neura"
    assert hit["hostname"] == "dev-mbp"
    assert hit["match_count"] == 5
    # The family link carries the query too, so it opens with the term found.
    assert hit["url"] == "https://neura.abhirupghosh.com/transcripts/root?q=inspect"
    # Each match deep-links its own session (a subagent under /agents/).
    assert hit["matches"][0]["url"] == (
        "https://neura.abhirupghosh.com/transcripts/agents/child?seq=12&q=inspect"
    )
    assert (
        hit["matches"][1]["url"]
        == "https://neura.abhirupghosh.com/transcripts/root?seq=3&q=inspect"
    )
    # Addressable, and says which (stemmed) words matched.
    first, second = hit["matches"]
    assert (first["session_id"], first["seq"], first["is_root"]) == ("child", 12, False)
    assert (second["session_id"], second["seq"], second["is_root"]) == ("root", 3, True)
    assert first["highlights"] == [[0, 7]]
    assert first["snippet"][0:7] == "inspect"
    assert second["highlights"] == [[7, 7]]
    assert result["scope"] == "team"
    assert result["body_scan"] == "complete"
    assert result["stale_sessions"] == 0


async def test_search_transcripts_links_carry_the_highlighted_words(mcp: Any) -> None:
    """The transcript's find reads `q` as plain words: no `or` / `-exclude` in links."""
    found = _family_result()
    child, root = found.hits[0].matches
    child.highlights = [(12, 7)]  # "alembic"
    text = AsyncMock()
    text.search_families.return_value = found
    fn = _tool(mcp, "search_transcripts")
    ctx = _ctx(session_text=text, sessions=_sessions_repo(), user_repo=_users())
    with _install_scope(auth=_user_auth(), ctx=ctx):
        result = await fn(query="alembic or inspect -wip")
    assert "error" not in result, result
    (hit,) = result["hits"]
    # The family link opens the root, so it carries the root match's words.
    assert hit["url"] == "https://neura.abhirupghosh.com/transcripts/root?q=inspect"
    assert hit["matches"][0]["url"] == (
        "https://neura.abhirupghosh.com/transcripts/agents/child?seq=12&q=alembic"
    )
    assert (
        hit["matches"][1]["url"]
        == "https://neura.abhirupghosh.com/transcripts/root?seq=3&q=inspect"
    )


async def test_search_transcripts_reports_a_partial_scan(mcp: Any) -> None:
    """Sessions awaiting re-projection: the agent must not read a miss as absence."""
    text = AsyncMock()
    from neura.db.repositories.telemetry_session_text_repo import SearchCoverage

    through = datetime(2026, 10, 4, 9, 57, tzinfo=UTC)
    found = _family_result()
    found.scan = "partial"
    found.coverage = SearchCoverage(
        stale_sessions=12, pending_sessions=3, indexed_through=through, stale_digests=2
    )
    found.capped = True
    text.search_families.return_value = found
    fn = _tool(mcp, "search_transcripts")
    ctx = _ctx(session_text=text, sessions=_sessions_repo(), user_repo=_users())
    with _install_scope(auth=_user_auth(), ctx=ctx):
        result = await fn(query="inspect")
    assert (result["body_scan"], result["stale_sessions"]) == ("partial", 12)
    assert result["pending_sessions"] == 3
    assert result["indexed_through"] == through.isoformat()
    assert result["capped"] is True and result["stale_digests"] == 2
    kwargs = text.search_families.await_args.kwargs
    # Team scope by default: nobody's sessions are filtered out.
    assert kwargs["filters"].user_id is None
    assert kwargs["filters"].since is None
    assert kwargs["query"] == "inspect"


async def test_search_transcripts_resolves_user_and_filters(mcp: Any) -> None:
    text = AsyncMock()
    text.search_families.return_value = _family_result()
    fn = _tool(mcp, "search_transcripts")
    ctx = _ctx(session_text=text, sessions=_sessions_repo(), user_repo=_users())
    with _install_scope(auth=_user_auth(), ctx=ctx):
        result = await fn(
            query="drogo",
            user="jordan@x.ai",
            repo="neura",
            branch="main",
            tool="codex",
            speaker=["human"],
            since="2026-09-01",
            until="2026-10-01T00:00:00Z",
            has_pr=True,
        )
    assert "error" not in result, result
    f = text.search_families.await_args.kwargs["filters"]
    assert f.user_id == "user-2"
    assert f.repo_name == "neura"
    assert f.branch == "main"
    assert f.tool == "codex"
    assert f.speakers == ("human",)
    assert f.since == datetime(2026, 9, 1, tzinfo=UTC)
    assert f.until == datetime(2026, 10, 1, tzinfo=UTC)
    assert f.has_pr is True


async def test_search_transcripts_scope_mine_and_days(mcp: Any) -> None:
    text = AsyncMock()
    text.search_families.return_value = _family_result()
    fn = _tool(mcp, "search_transcripts")
    ctx = _ctx(session_text=text, sessions=_sessions_repo(), user_repo=_users())
    with _install_scope(auth=_user_auth(), ctx=ctx):
        result = await fn(query="drogo", scope="mine", days=30)
    assert "error" not in result, result
    f = text.search_families.await_args.kwargs["filters"]
    assert f.user_id == "user-1"
    assert timedelta(days=29) < datetime.now(UTC) - f.since < timedelta(days=31)


async def test_search_transcripts_mine_with_another_user_is_invalid(mcp: Any) -> None:
    text = AsyncMock()
    fn = _tool(mcp, "search_transcripts")
    ctx = _ctx(session_text=text, sessions=_sessions_repo(), user_repo=_users())
    with _install_scope(auth=_user_auth(), ctx=ctx):
        result = await fn(query="drogo", scope="mine", user="Jordan")
    assert result["error"]["code"] == "invalid_input"
    text.search_families.assert_not_awaited()


async def test_search_transcripts_mine_check_lives_in_the_shared_owner_filter(
    mcp: Any,
) -> None:
    """The 400 from ``_owner_filter`` itself reaches the agent as invalid_input."""
    text = AsyncMock()
    fn = _tool(mcp, "search_transcripts")
    ctx = _ctx(session_text=text, sessions=_sessions_repo(), user_repo=_users())
    with _install_scope(auth=_user_auth(), ctx=ctx):
        result = await fn(query="drogo", scope="mine", user="jordan@x.ai")
    assert result["error"]["code"] == "invalid_input"
    assert "scope=mine" in result["error"]["message"]


def test_search_transcripts_schema_lists_the_tool_ids(mcp: Any) -> None:
    """The agent sees the closed set of tool ids, not a free-form string."""
    (tool,) = [t for t in mcp._tool_manager.list_tools() if t.name == "search_transcripts"]
    schema = json.dumps(tool.parameters["properties"]["tool"])
    for tool_id in ("claude", "codex", "grok", "cursor", "devin"):
        assert f'"{tool_id}"' in schema
    for value in ("skipped", "unavailable", "timed_out"):
        assert value in tool.description


async def test_search_transcripts_bare_until_date_includes_that_day(mcp: Any) -> None:
    text = AsyncMock()
    text.search_families.return_value = _family_result()
    fn = _tool(mcp, "search_transcripts")
    ctx = _ctx(session_text=text, sessions=_sessions_repo(), user_repo=_users())
    with _install_scope(auth=_user_auth(), ctx=ctx):
        result = await fn(query="drogo", since="2026-09-01", until="2026-09-30")
    assert "error" not in result, result
    f = text.search_families.await_args.kwargs["filters"]
    assert f.since == datetime(2026, 9, 1, tzinfo=UTC)
    # Exclusive bound at the NEXT midnight: matches on 2026-09-30 are kept.
    assert f.until == datetime(2026, 10, 1, tzinfo=UTC)


async def test_search_transcripts_cursor_pages_through_families(mcp: Any) -> None:
    from neura.db.repositories.telemetry_session_text_repo import FamilySearchResult

    one = _family_result()
    text = AsyncMock()
    # limit=1 asks the repo for 2: a second family means another page exists.
    text.search_families.return_value = FamilySearchResult(
        hits=[one.hits[0], _family_result(family="root2").hits[0]], total=7, scan="complete"
    )
    fn = _tool(mcp, "search_transcripts")
    ctx = _ctx(session_text=text, sessions=_sessions_repo(), user_repo=_users())
    with _install_scope(auth=_user_auth(), ctx=ctx):
        first = await fn(query="drogo", limit=1)
        assert "error" not in first, first
        assert len(first["hits"]) == 1
        assert first["total"] == 7
        assert first["next_cursor"]
        assert text.search_families.await_args.kwargs["offset"] == 0
        assert text.search_families.await_args.kwargs["limit"] == 2

        second = await fn(query="drogo", limit=1, cursor=first["next_cursor"])
    assert "error" not in second, second
    assert text.search_families.await_args.kwargs["offset"] == 1


async def test_search_transcripts_invalid_cursor_is_invalid_input(mcp: Any) -> None:
    text = AsyncMock()
    fn = _tool(mcp, "search_transcripts")
    ctx = _ctx(session_text=text, sessions=_sessions_repo(), user_repo=_users())
    with _install_scope(auth=_user_auth(), ctx=ctx):
        result = await fn(query="drogo", cursor="bm90LWpzb24")
    assert result["error"]["code"] == "invalid_input"
    text.search_families.assert_not_awaited()


async def test_search_transcripts_unknown_user_is_invalid(mcp: Any) -> None:
    text = AsyncMock()
    fn = _tool(mcp, "search_transcripts")
    ctx = _ctx(session_text=text, sessions=_sessions_repo(), user_repo=_users())
    with _install_scope(auth=_user_auth(), ctx=ctx):
        result = await fn(query="drogo", user="nobody")
    assert result["error"]["code"] == "invalid_input"


async def test_search_transcripts_bad_date_is_invalid(mcp: Any) -> None:
    fn = _tool(mcp, "search_transcripts")
    ctx = _ctx(session_text=AsyncMock(), sessions=_sessions_repo(), user_repo=_users())
    with _install_scope(auth=_user_auth(), ctx=ctx):
        result = await fn(query="drogo", since="last tuesday")
    assert result["error"]["code"] == "invalid_input"


async def test_search_transcripts_unavailable_without_session_text(mcp: Any) -> None:
    fn = _tool(mcp, "search_transcripts")
    with _install_scope(auth=_user_auth(), ctx=_ctx(events=AsyncMock())):
        result = await fn(query="drogo")
    assert result["error"]["code"] == "telemetry_unavailable"


def test_transcript_url_deep_links_seq_and_query() -> None:
    url = _transcript_url(
        "sess-1", kind="human_root", parent_external_id=None, seq=7, query="a b&c"
    )
    assert url == "https://neura.abhirupghosh.com/transcripts/sess-1?seq=7&q=a+b%26c"


async def _owner_for(mcp: Any, user: str, users: Any = None) -> Any:
    text = AsyncMock()
    text.search_families.return_value = _family_result()
    fn = _tool(mcp, "search_transcripts")
    ctx = _ctx(session_text=text, sessions=_sessions_repo(), user_repo=users or _users())
    with _install_scope(auth=_user_auth(), ctx=ctx):
        result = await fn(query="drogo", user=user)
    if "error" in result:
        return result["error"]
    return text.search_families.await_args.kwargs["filters"].user_id


async def test_search_transcripts_user_me_is_the_caller(mcp: Any) -> None:
    assert await _owner_for(mcp, "me") == "user-1"


async def test_search_transcripts_accepts_values_search_returns(mcp: Any) -> None:
    """``owner_user_id`` and ``owner`` of a hit, even for a deactivated owner."""
    uuid_id = "0b1c2d3e-4f50-4172-8394-a5b6c7d8e9f0"
    assert await _owner_for(mcp, uuid_id) == uuid_id
    assert await _owner_for(mcp, "user-9") == "user-9"
    # A user with no name is labelled by their email local-part.
    assert await _owner_for(mcp, "former") == "user-9"
    assert await _owner_for(mcp, "JORDAN") == "user-2"


async def test_search_transcripts_ambiguous_name_is_invalid(mcp: Any) -> None:
    error = await _owner_for(mcp, "Sam")
    assert error["code"] == "invalid_input"
    assert "2 do" in error["message"]


async def test_search_transcripts_name_tie_prefers_the_single_active_user(mcp: Any) -> None:
    assert await _owner_for(mcp, "Robin") == "user-6"
    # Each stays addressable by id or email.
    assert await _owner_for(mcp, "robin.old@x.ai") == "user-5"


async def test_search_transcripts_user_lookup_failure_is_external(mcp: Any) -> None:
    users = _users()
    users.list_all_profiles.side_effect = RuntimeError("main db down")
    error = await _owner_for(mcp, "Jordan", users)
    assert error["code"] == "users_unavailable"
    assert error["category"] == "external"
    assert "main db down" not in error["message"]


async def test_search_transcripts_repo_round_trips_a_hit(mcp: Any) -> None:
    """A hit's ``repo`` (``owner/name``) or ``repo_key`` fed back filters the same repo."""
    text = AsyncMock()
    text.search_families.return_value = _family_result()
    fn = _tool(mcp, "search_transcripts")
    ctx = _ctx(session_text=text, sessions=_sessions_repo(), user_repo=_users())
    with _install_scope(auth=_user_auth(), ctx=ctx):
        first = await fn(query="drogo")
        (hit,) = first["hits"]
        assert hit["repo"] == "abhirupghosh/neura"
        assert hit["repo_key"] == "neura"
        for value in (
            hit["repo"],
            hit["repo_key"],
            "https://github.com/abhirupghosh/neura.git",
        ):
            await fn(query="drogo", repo=value)
            f = text.search_families.await_args.kwargs["filters"]
            assert f.repo_name == "neura", value


# ---------------------------------------------------------------------------
# get_session_digest + digest titles in search (telemetry migration 025)
# ---------------------------------------------------------------------------

_ROOT = "11111111-2222-4333-8444-555555555555"
_CHILD = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"


def _digest_row() -> dict[str, Any]:
    t0 = datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    return {
        "family_root_session_id": _ROOT,
        "user_id": "user-2",
        "tool": "claude",
        "repo_owner": "abhirupghosh",
        "repo_name": "neura",
        "branch": "main",
        "title": "Repair the alembic head",
        "goal": "Unblock migrations",
        "outcome": "shipped",
        "summary_md": "# Repair the alembic head\n",
        "decisions": [{"what": "rebase", "why": "two heads", "alternatives_rejected": []}],
        "dead_ends": [],
        "gotchas": [{"symptom": "two heads", "cause": "parallel work", "fix": "rebase"}],
        "follow_ups": ["add a CI check"],
        "artifacts": {
            "prs": [
                {
                    "repo": "abhirupghosh/neura",
                    "number": 412,
                    "url": "https://github.com/abhirupghosh/neura/pull/412",
                }
            ]
        },
        "model": "openai/gpt-6-luna",
        "prompt_version": "1",
        "source_sessions": 2,
        "source_watermark": t0,
        "family_started_at": t0,
        "family_last_activity_at": t0,
        "generated_at": t0,
    }


async def test_get_session_digest_resolves_a_transcript_url(mcp: Any) -> None:
    digests = AsyncMock()
    digests.get_for_session.return_value = _digest_row()
    sessions = AsyncMock()
    sessions.get.return_value = {"id": _CHILD}
    fn = _tool(mcp, "get_session_digest")
    ctx = _ctx(digests=digests, sessions=sessions, user_repo=_users())
    url = f"https://neura.abhirupghosh.com/transcripts/agents/{_CHILD.upper()}?seq=4"
    with _install_scope(auth=_user_auth(), ctx=ctx):
        result = await fn(session_id=url)
    assert "error" not in result, result
    digests.get_for_session.assert_awaited_once_with(_CHILD)
    assert result["session_id"] == _CHILD
    assert result["family_root_session_id"] == _ROOT
    assert result["title"] == "Repair the alembic head"
    assert result["owner"] == "Jordan"
    assert result["repo"] == "abhirupghosh/neura"
    assert result["gotchas"][0]["fix"] == "rebase"
    assert result["artifacts"]["prs"][0]["number"] == 412
    assert result["url"] == f"https://neura.abhirupghosh.com/transcripts/{_ROOT}"
    assert result["generated_at"] == "2026-09-20T10:00:00Z"  # as the REST endpoint emits it
    # The REST endpoint's shape: nothing the panel shows is missing here.
    assert result["is_root"] is False and result["source_sessions"] == 2
    assert result["model"] == "openai/gpt-6-luna" and result["prompt_version"] == "1"


async def test_get_session_digest_matches_the_rest_projection(mcp: Any) -> None:
    from neura.server.api_telemetry import SessionDigestResponse

    digests = AsyncMock()
    digests.get_for_session.return_value = _digest_row()
    sessions = AsyncMock()
    sessions.get.return_value = {"id": _ROOT}
    fn = _tool(mcp, "get_session_digest")
    ctx = _ctx(digests=digests, sessions=sessions, user_repo=_users())
    with _install_scope(auth=_user_auth(), ctx=ctx):
        result = await fn(session_id=_ROOT.upper())
    assert result["session_id"] == _ROOT and result["is_root"] is True
    assert set(SessionDigestResponse.model_fields) <= set(result)


async def test_get_session_digest_errors(mcp: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _digests_enabled(monkeypatch, True)
    fn = _tool(mcp, "get_session_digest")
    sessions = AsyncMock()
    digests = AsyncMock()
    digests.missing_reason.return_value = "pending"
    ctx = _ctx(digests=digests, sessions=sessions)
    with _install_scope(auth=_user_auth(), ctx=ctx):
        bad = await fn(session_id="not-a-session")
        sessions.get.return_value = None
        missing = await fn(session_id=_ROOT)
        sessions.get.return_value = {"id": _ROOT}
        digests.get_for_session.return_value = None
        pending = await fn(session_id=_ROOT)
    assert bad["error"]["code"] == "invalid_input"
    assert missing["error"]["code"] == "not_found"
    assert missing["error"]["reason"] == "unknown_session"
    assert pending["error"]["code"] == "not_found"
    assert "no digest yet" in pending["error"]["message"]
    assert pending["error"]["reason"] == "pending"
    digests.missing_reason.assert_awaited_once_with(_ROOT, generation_enabled=True)
    with _install_scope(auth=_user_auth(), ctx=_ctx()):
        unconfigured = await fn(session_id=_ROOT)
    assert unconfigured["error"]["code"] == "telemetry_unavailable"


def _digests_enabled(monkeypatch: pytest.MonkeyPatch, enabled: bool) -> None:
    from neura.config import get_settings

    monkeypatch.setenv("TELEMETRY_DIGESTS_ENABLED", "true" if enabled else "false")
    get_settings.cache_clear()


@pytest.mark.parametrize(
    ("reason", "says"),
    [
        ("not_digestible", "will never get a digest"),
        ("disabled", "disabled on this deployment"),
        ("failed", "has stopped trying"),
        ("pending", "Retry later"),
    ],
)
async def test_get_session_digest_names_why_there_is_none(
    mcp: Any, monkeypatch: pytest.MonkeyPatch, reason: str, says: str
) -> None:
    _digests_enabled(monkeypatch, False)
    fn = _tool(mcp, "get_session_digest")
    sessions = AsyncMock()
    sessions.get.return_value = {"id": _ROOT}
    digests = AsyncMock()
    digests.get_for_session.return_value = None
    digests.missing_reason.return_value = reason
    with _install_scope(auth=_user_auth(), ctx=_ctx(digests=digests, sessions=sessions)):
        result = await fn(session_id=_ROOT)
    assert result["error"]["code"] == "not_found"
    assert result["error"]["reason"] == reason
    message = result["error"]["message"]
    assert says in message
    # Only actions an agent has a tool for: no "open the transcript".
    assert "open the transcript" not in message and "search_transcripts" in message
    # The API process's flag is passed along, not decisive on its own.
    digests.missing_reason.assert_awaited_once_with(_ROOT, generation_enabled=False)


def test_a_failed_digest_tells_the_agent_not_to_retry() -> None:
    from neura.workbench.workbench_mcp import _DIGEST_MISSING_MESSAGES

    message = _DIGEST_MISSING_MESSAGES["failed"]
    assert "Do not retry" in message and "--retry-failed" in message
    assert "Retry later" not in message


def test_get_session_digest_description_lists_every_reason(mcp: Any) -> None:
    (tool,) = [t for t in mcp._tool_manager.list_tools() if t.name == "get_session_digest"]
    description = tool.description
    for reason in ("unknown_session", "not_digestible", "disabled", "failed", "pending"):
        assert reason in description
    assert "open the transcript" not in description


async def test_get_session_digest_requires_a_user_bearer(mcp: Any) -> None:
    fn = _tool(mcp, "get_session_digest")
    with _install_scope(auth=None, ctx=_ctx(digests=AsyncMock(), sessions=AsyncMock())):
        result = await fn(session_id=_ROOT)
    assert "error" in result


async def test_search_transcripts_titles_families_by_their_digest(mcp: Any) -> None:
    from neura.db.repositories.telemetry_session_text_repo import FamilyDigest

    found = _family_result()
    found.hits[0].digest = FamilyDigest(
        title="Repair the alembic head",
        outcome="shipped",
        matched=True,
        snippet="Repair the alembic head",
        highlights=[(11, 7)],
    )
    text = AsyncMock()
    text.search_families.return_value = found
    fn = _tool(mcp, "search_transcripts")
    ctx = _ctx(session_text=text, sessions=_sessions_repo(), user_repo=_users())
    with _install_scope(auth=_user_auth(), ctx=ctx):
        result = await fn(query="alembic")
    (hit,) = result["hits"]
    assert hit["title"] == "Repair the alembic head"
    assert hit["outcome"] == "shipped"
    assert hit["digest"] == {
        "matched": True,
        "snippet": "Repair the alembic head",
        "highlights": [[11, 7]],
    }


async def test_search_transcripts_digest_only_link_carries_the_digests_words(mcp: Any) -> None:
    """A family matching only in its digest has no match: its link reads the digest."""
    from neura.db.repositories.telemetry_session_text_repo import FamilyDigest

    found = _family_result()
    found.hits[0].matches = []
    found.hits[0].digest = FamilyDigest(
        title="Repair the alembic head",
        outcome="shipped",
        matched=True,
        snippet="Repair the alembic head",
        highlights=[(11, 7)],
    )
    text = AsyncMock()
    text.search_families.return_value = found
    fn = _tool(mcp, "search_transcripts")
    ctx = _ctx(session_text=text, sessions=_sessions_repo(), user_repo=_users())
    with _install_scope(auth=_user_auth(), ctx=ctx):
        result = await fn(query="alembic -wip")
    assert "error" not in result, result
    (hit,) = result["hits"]
    assert hit["matches"] == []
    assert hit["url"] == "https://neura.abhirupghosh.com/transcripts/root?q=alembic"
